import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { ChevronLeft, ChevronRight } from 'react-feather';
import Book, { HOVER_LIFT, OPEN_DEPTH, OPEN_SECONDS, OPEN_WIDTH } from './Book';
import ClassTable, { backgroundOf } from './ClassTable';
import CharacterDossier, { DOSSIER_SIZE } from './CharacterDossier';
import CelestialSphere, { NOTE_SIZE, SPHERE, SPHERE_SCALE, noteSpot } from './CelestialSphere';
import type { CharacterPerk } from '../../../types/perks';
import type { PassportData } from '../../CommonComponents/CharacterPassport/types';
import type { QuillStroke } from './quillStroke';
import { MetalEnvContext } from './bookParts';
import { buildSpread } from './spreadLayout';
import type { NodePageAction, NodePageModel } from './nodePageModel';
import type { SkillPageAction, SkillPageModel } from './skillPageModel';
import type { CharacterTreeProgressResponse, FullClassTreeResponse } from '../types';
import { useClientPrefs } from '../../../utils/clientPrefs';
import {
  CANDLE_SPOT,
  CLASS_GENITIVE,
  DOSSIER_SPOT,
  FRONT_POSE,
  sphereSpotOf,
  TABLE_VIEW,
  readDevTableOverride,
  stackPose,
  type BookPose,
} from './tableLayout';

/*
  The skill tree as books on the player's own table: the table of their
  class, its book lying in front of them, the other classes' books in a pile
  to one side. Taking a book from the pile closes the one in front, sets it on
  the pile, and lays the chosen one down and opens it — for reading only, if
  it is another class's. The table, its light and its things stay the
  player's; the camera stays at the player's seat.
*/

export interface ShelfBook {
  classId: number;
  title: string;
  /** The player's own class: the only book whose path can be chosen. */
  own: boolean;
  tree: FullClassTreeResponse;
  progress: CharacterTreeProgressResponse | null;
  /** The subclass the player chose, bound in as a later chapter of this book. */
  chapter?: {
    title: string;
    tree: FullClassTreeResponse;
    progress: CharacterTreeProgressResponse | null;
    /** Its opening words: the subclass tree's own description. */
    intro: string[];
  } | null;
}

interface BookTableSceneProps {
  books: ShelfBook[];
  /** Book laid in front of the player on arrival: their own class's. */
  initialClassId: number;
  onNodeClick: (nodeId: number) => void;
  /** The opened node's page, for the book in front of the player. */
  nodePage: NodePageModel | null;
  onNodeAction: (action: NodePageAction) => void;
  /** The skill being upgraded, whose spread the book turns to. */
  skillPage: SkillPageModel | null;
  onSkillAction: (action: SkillPageAction) => void;
  /** The player put another book in front of them or shut this one: whatever node was open goes with it. */
  onLeaveBook: () => void;
  /** The player's book lies open at its subclass chapter. */
  atChapter: boolean;
  /** The chapter ribbon was touched: turn to the subclass chapter, or back. */
  onToggleChapter: () => void;
  /** The player's Скиталец passport, laid beside their book once it has loaded. */
  passport?: PassportData | null;
  /** In-game year, for the passport's «в строю N лет». */
  currentGameYear?: number | null;
  /** The player's perks, the stars of the celestial sphere; null until they have loaded. */
  perks?: CharacterPerk[] | null;
}

/** Every shut book lies a little askew, the way books left on a table do. */
const REST_YAW = 0.05;

/** How long a book takes to be set on the pile, and to be drawn out of it and laid in front, seconds. */
const ASIDE_SECONDS = 0.95;
const FETCH_SECONDS = 1.15;
/** Share of the draw spent sliding the book clear of the pile before it is lifted down. */
const FETCH_CLEAR = 0.6;
/** How high a book is carried over the table on its way. */
const ASIDE_ARC = 1.6;
const FETCH_ARC = 0.35;
/** How long the books above one drawn out take to settle onto the one below. */
const SETTLE_SECONDS = 0.35;

const CAMERA_FOV = 38;
/**
 * The camera has three poses, eased between:
 * - at the table, while the book lies shut: higher, further back and more
 *   tilted, taking in the whole table — the pile, the map, the class's things;
 * - the open book: down close on the spread, the rest of the table out of
 *   shot and only its light on the pages;
 * - reading a node's page: leaning in over the book.
 */
const TABLE_POLAR = 0.68;
const TABLE_FILL = 0.95;
/** Camera tilt over an open book, radians: high enough that the pages read without much foreshortening. */
const CAMERA_POLAR = 0.42;
/**
 * Tilt while a node's page is open: the camera leans in over the book to read,
 * nearly straight down, so the page lies square to the screen and its flat
 * overlay sits on it exactly (see Book's node page).
 */
const READING_POLAR = 0.06;
/** Looking down to read, the spread fills nearly the whole frame. */
const READING_FILL = 0.95;
/** Share of the frame the open spread may fill. */
const FRAME_FILL = 0.97;
/** Air around the spread taken into the framing, world units. */
const SPREAD_MARGIN = 0.05;
/** How quickly the camera settles on a new pose; higher is snappier. */
const CAMERA_DAMPING = 3.2;
/** How far the view leans after the pointer, radians. */
const PARALLAX = { theta: 0.06, phi: 0.03 } as const;

/** A swipe must cover this many pixels, within this many milliseconds. */
const SWIPE_PX = 60;
const SWIPE_MS = 700;

/** Room kept in shot beyond the head of an open book, for the chapter ribbon trailing from it. */
const RIBBON_ROOM = 1.2;
/** Reading the passport: looking nearly straight down, the sheet filling most of the frame. */
const PAPER_POLAR = 0.05;
const PAPER_FILL = 0.9;
/** Room kept clear under the sheet for the buttons over the bottom of the canvas, world units. */
const PAPER_HUD_ROOM = 0.55;
const PAPER_POINTS = [
  [-1, -1],
  [1, -1],
  [-1, 1],
  [1, 1],
].map(
  ([sx, sz]) =>
    new THREE.Vector3((sx * DOSSIER_SIZE.width) / 2, 0, (sz * DOSSIER_SIZE.depth) / 2 + (sz > 0 ? PAPER_HUD_ROOM : 0)),
);
/** Taking up the celestial sphere: looking at it from a little above, its inked slip in shot beside it. */
const SKY_POLAR = 1.08;
/** On a phone the slip lies in front of the sphere, so the view comes from higher up to read it. */
const SKY_POLAR_NARROW = 0.78;
const SKY_FILL = 0.92;
/** What the sphere view keeps in shot, relative to the middle of it all, and where that middle is from the sphere's foot. */
const skyFocus = (narrow: boolean) => {
  const note = noteSpot(narrow);
  const halfW = NOTE_SIZE.width / 2;
  const topY = note.y + Math.cos(note.lean) * NOTE_SIZE.height;
  const topZ = note.z + Math.sin(note.lean) * NOTE_SIZE.height;
  const r = SPHERE.horizon.outer;
  const top = SPHERE.centreY + SPHERE.meridian + 0.05;
  const points = [
    [-r, 0, -r], [r, 0, -r], [-r, 0, r], [r, 0, r], [-r, top, 0], [r, top, 0],
    [note.x - halfW, note.y, note.z], [note.x + halfW, note.y, note.z], [note.x - halfW, topY, topZ], [note.x + halfW, topY, topZ],
    // Room under it all for the button over the foot of the canvas.
    [note.x, 0, note.z + 0.2],
  ].map(([x, y, z]) => new THREE.Vector3(x, y, z).multiplyScalar(SPHERE_SCALE));
  const centre = new THREE.Box3().setFromPoints(points).getCenter(new THREE.Vector3());
  return { centre, points: points.map((p) => p.sub(centre)) };
};
/** Height the tallest flame reaches, for framing the table view. */
const CANDLE_TOP = 1.9;

/** What the open view has to keep in shot, around the book's spine. */
const SPREAD_POINTS = (() => {
  const halfW = OPEN_WIDTH / 2 + SPREAD_MARGIN;
  const halfD = OPEN_DEPTH / 2 + SPREAD_MARGIN;
  return [
    [-halfW, 0, -halfD - RIBBON_ROOM],
    [halfW, 0, -halfD - RIBBON_ROOM],
    [-halfW, 0, halfD],
    [halfW, 0, halfD],
  ].map(([x, y, z]) => new THREE.Vector3(x, y, z));
})();
/**
 * Below this canvas width-to-height — a phone held upright — the open book is
 * read a page at a time, and the table is framed close round the shut book.
 */
const NARROW_ASPECT = 0.9;
/**
 * One page of the open spread, centred on itself: what a narrow screen frames
 * instead of the spread. A little of the chapter ribbon is kept in at the head,
 * and room at the foot for the one button left over the page.
 */
const PAGE_POINTS = (() => {
  const halfW = OPEN_WIDTH / 4 + SPREAD_MARGIN;
  const halfD = OPEN_DEPTH / 2 + SPREAD_MARGIN;
  const ribbon = 0.45;
  const button = 0.5;
  return [
    [-halfW, 0, -halfD - ribbon],
    [halfW, 0, -halfD - ribbon],
    [-halfW, 0, halfD + button],
    [halfW, 0, halfD + button],
  ].map(([x, y, z]) => new THREE.Vector3(x, y, z));
})();
/** How far the middle of either page lies from the spine. */
const PAGE_CENTRE_X = OPEN_WIDTH / 4;
/** The table round a shut book on a narrow screen: the book and what lies nearest it, the rest let go. */
const TABLE_POINTS_NARROW = [
  [-2.4, 0, -3.4],
  [2.4, 0, -3.4],
  [-2.4, 0, 2.6],
  [2.4, 0, 2.6],
].map(([x, y, z]) => new THREE.Vector3(x, y, z));
/**
 * What reading a page frames: the spread alone — the chapter ribbon at its
 * head is not wanted while a page is read — with room at its foot for the one
 * button left over the book. Every pixel counts here: on a smaller screen the
 * writing on the pages is only just large enough to read.
 */
const READING_POINTS = (() => {
  const halfW = OPEN_WIDTH / 2 + SPREAD_MARGIN;
  const halfD = OPEN_DEPTH / 2 + SPREAD_MARGIN;
  const button = 0.4;
  return [
    [-halfW, 0, -halfD],
    [halfW, 0, -halfD],
    [-halfW, 0, halfD + button],
    [halfW, 0, halfD + button],
  ].map(([x, y, z]) => new THREE.Vector3(x, y, z));
})();
/** The table view: the whole table the player sits at, mirrored so the book stays centred, and the candle's flame. */
const TABLE_POINTS = (() => {
  const { halfWidth: w, back, front } = TABLE_VIEW;
  return [
    [-w, 0, back],
    [w, 0, back],
    [-w, 0, front],
    [w, 0, front],
    [CANDLE_SPOT[0], CANDLE_TOP, CANDLE_SPOT[1]],
    [-CANDLE_SPOT[0], CANDLE_TOP, CANDLE_SPOT[1]],
  ].map(([x, y, z]) => new THREE.Vector3(x, y, z));
})();

/**
 * Camera distance and aim that fit a set of points into the canvas. Found by
 * projecting them: under a tilt what is near looms larger than what is far, so
 * the aim is slid along the table until they sit as centred as they can, then
 * the camera pulled in as close as that allows.
 */
const fitView = (aspect: number, polar: number, points: THREE.Vector3[], fill: number) => {
  const depth = Math.max(...points.map((p) => Math.abs(p.z)));
  const probe = new THREE.PerspectiveCamera(CAMERA_FOV, aspect, 0.1, 500);
  const point = new THREE.Vector3();
  const target = new THREE.Vector3();
  /** How far the points reach from the frame centre, and how lopsided they sit, in NDC. */
  const measure = (distance: number, aimZ: number) => {
    target.set(0, 0, aimZ);
    probe.position.setFromSpherical(new THREE.Spherical(distance, polar, 0)).add(target);
    probe.lookAt(target);
    probe.updateMatrixWorld();
    let worst = 0;
    let top = -Infinity;
    let bottom = Infinity;
    for (const p of points) {
      point.copy(p).project(probe);
      if (point.z < -1 || point.z > 1) return { reach: Infinity, offset: 0 };
      worst = Math.max(worst, Math.abs(point.x), Math.abs(point.y));
      top = Math.max(top, point.y);
      bottom = Math.min(bottom, point.y);
    }
    return { reach: worst, offset: Math.abs(top + bottom) };
  };
  let best = { distance: Infinity, aimZ: 0, offset: Infinity };
  for (let i = -16; i <= 16; i++) {
    const aimZ = (i / 16) * depth * 0.5;
    let distance = 1;
    while (measure(distance, aimZ).reach > fill && distance < 200) distance *= 1.01;
    const { offset } = measure(distance, aimZ);
    if (offset < best.offset) best = { distance, aimZ, offset };
  }
  return best;
};

/** The camera at the player's seat, leaning a little after the pointer. */
interface CameraRigProps {
  /** The book in front lies open: come down close on the spread, and stop leaning after the pointer. */
  open: boolean;
  /** A node's page is open: lean in over the book to read it. */
  reading: boolean;
  /** Where the passport lies, if there is one on the table. */
  paper: { x: number; z: number } | null;
  /** The passport has been taken up to read: look down onto it. */
  readingPaper: boolean;
  /** Where the celestial sphere stands, if it is on the table. */
  sky: { x: number; z: number } | null;
  /** The sphere has been taken up: look at it and its slip. */
  readingSky: boolean;
  /** On a narrow screen, the one page of the open book in view; null frames the whole spread. */
  page: 'left' | 'right' | null;
  narrow: boolean;
  /** The colour the room fades into. */
  background: string;
  /** prefers-reduced-motion: the view holds still instead of leaning after the pointer. */
  still: boolean;
}

const CameraRig = ({ open, reading, paper, readingPaper, sky, readingSky, page, narrow, background, still }: CameraRigProps) => {
  const { camera, size, pointer, scene } = useThree();
  const aspect = size.width / Math.max(1, size.height);
  const tableFit = useMemo(
    () => fitView(aspect, TABLE_POLAR, narrow ? TABLE_POINTS_NARROW : TABLE_POINTS, TABLE_FILL),
    [aspect, narrow],
  );
  const openFit = useMemo(
    () => fitView(aspect, CAMERA_POLAR, narrow ? PAGE_POINTS : SPREAD_POINTS, FRAME_FILL),
    [aspect, narrow],
  );
  const readingFit = useMemo(
    () => fitView(aspect, READING_POLAR, narrow ? PAGE_POINTS : READING_POINTS, READING_FILL),
    [aspect, narrow],
  );
  /** How far the view has slid off the spine toward the page in view, eased. */
  const pageShift = useRef(0);
  const paperFit = useMemo(() => fitView(aspect, PAPER_POLAR, PAPER_POINTS, PAPER_FILL), [aspect]);
  // Kept after the passport is put down, so the camera has somewhere to come back from.
  const lastPaper = useRef(paper);
  if (paper) lastPaper.current = paper;
  const skyFit = useMemo(() => {
    const focus = skyFocus(narrow);
    return { ...fitView(aspect, narrow ? SKY_POLAR_NARROW : SKY_POLAR, focus.points, SKY_FILL), centre: focus.centre, polar: narrow ? SKY_POLAR_NARROW : SKY_POLAR };
  }, [aspect, narrow]);
  const lastSky = useRef(sky);
  if (sky) lastSky.current = sky;
  const lean = useRef({ theta: 0, phi: 0 });
  /** 0 at the table, 1 over the open book; and 0 over the open book, 1 leaning in to read. */
  const pose = useRef({ open: 0, read: 0, paper: 0, sky: 0 });

  useEffect(() => {
    scene.fog = new THREE.Fog(background, tableFit.distance * 1.4, tableFit.distance * 3.2);
  }, [scene, tableFit.distance, background]);

  useFrame((_, delta) => {
    pose.current.open = THREE.MathUtils.damp(pose.current.open, open ? 1 : 0, CAMERA_DAMPING, delta);
    pose.current.read = THREE.MathUtils.damp(pose.current.read, reading ? 1 : 0, CAMERA_DAMPING, delta);
    pose.current.paper = THREE.MathUtils.damp(pose.current.paper, readingPaper && paper ? 1 : 0, CAMERA_DAMPING, delta);
    pose.current.sky = THREE.MathUtils.damp(pose.current.sky, readingSky && sky ? 1 : 0, CAMERA_DAMPING, delta);
    const { open: o, read: r } = pose.current;
    const blend = (table: number, opened: number, read: number) =>
      THREE.MathUtils.lerp(THREE.MathUtils.lerp(table, opened, o), read, r);

    const poseZ = blend(tableFit.aimZ, openFit.aimZ, readingFit.aimZ);
    // A page at a time: slide across to it, more as the book comes open.
    const pageTarget = page === 'left' ? -PAGE_CENTRE_X : page === 'right' ? PAGE_CENTRE_X : 0;
    pageShift.current = THREE.MathUtils.damp(pageShift.current, pageTarget, CAMERA_DAMPING, delta);
    const lookAt = new THREE.Vector3(pageShift.current * o, 0, poseZ);
    // An open book holds still: its pages carry real controls, and a view that
    // leans after the pointer slides them out from under it on the way there.
    const leanTheta = open || readingSky || still ? 0 : pointer.x * PARALLAX.theta;
    const leanPhi = open || readingSky || still ? 0 : -pointer.y * PARALLAX.phi;
    lean.current.theta = THREE.MathUtils.damp(lean.current.theta, leanTheta, 2, delta);
    lean.current.phi = THREE.MathUtils.damp(lean.current.phi, leanPhi, 2, delta);
    camera.position
      .setFromSpherical(
        new THREE.Spherical(
          blend(tableFit.distance, openFit.distance, readingFit.distance),
          blend(TABLE_POLAR, CAMERA_POLAR, READING_POLAR) + lean.current.phi,
          lean.current.theta,
        ),
      )
      .add(lookAt);
    // Over the passport: the same easing, toward a view straight down onto it.
    const p = pose.current.paper;
    const sheet = lastPaper.current;
    if (p > 1e-4 && sheet) {
      const paperLook = new THREE.Vector3(sheet.x, 0, sheet.z).add(
        new THREE.Vector3(0, 0, paperFit.aimZ).applyAxisAngle(THREE.Object3D.DEFAULT_UP, DOSSIER_SPOT.yaw),
      );
      const paperEye = new THREE.Vector3()
        // Turned with the sheet, so its lines run level across the screen.
        .setFromSpherical(new THREE.Spherical(paperFit.distance, PAPER_POLAR, DOSSIER_SPOT.yaw))
        .add(paperLook);
      camera.position.lerp(paperEye, p);
      lookAt.lerp(paperLook, p);
    }
    // Over the celestial sphere: the same easing, toward a view of it and its slip.
    const k = pose.current.sky;
    const spot = lastSky.current;
    if (k > 1e-4 && spot) {
      const skyLook = new THREE.Vector3(spot.x, 0, spot.z).add(skyFit.centre).add(new THREE.Vector3(0, 0, skyFit.aimZ));
      const skyEye = new THREE.Vector3().setFromSpherical(new THREE.Spherical(skyFit.distance, skyFit.polar, 0)).add(skyLook);
      camera.position.lerp(skyEye, k);
      lookAt.lerp(skyLook, k);
    }
    camera.lookAt(lookAt);
  });

  return null;
};

/**
 * Something for metal to reflect, built locally rather than fetched: without it
 * iron, gold and silver render near black in a scene lit only by candles. Only
 * metal gets it (see MetalEnvContext); everything else stays candlelit.
 */
const MetalEnvironment = ({ children }: { children: ReactNode }) => {
  const { gl } = useThree();
  const [env, setEnv] = useState<THREE.Texture | null>(null);
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const texture = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    setEnv(texture);
    return () => {
      texture.dispose();
      pmrem.dispose();
    };
  }, [gl]);
  return <MetalEnvContext.Provider value={env}>{children}</MetalEnvContext.Provider>;
};

/* ===================== Moving books between the pile and the reader ===================== */

type MoveKind = 'aside' | 'fetch' | 'settle';

const easeInOut = (t: number) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
const near = (a: number, b: number) => Math.abs(a - b) < 1e-4;
const samePose = (a: BookPose, b: BookPose) => near(a.x, b.x) && near(a.y, b.y) && near(a.z, b.z) && near(a.yaw, b.yaw);
const isFront = (p: BookPose) => Math.hypot(p.x - FRONT_POSE.x, p.z - FRONT_POSE.z) < 0.5;

/** What kind of journey takes a book from one place to another; null where it should simply be there. */
const moveKind = (from: BookPose, to: BookPose): MoveKind | null => {
  if (isFront(to) && !isFront(from)) return 'fetch';
  if (isFront(from) && !isFront(to)) return 'aside';
  if (!isFront(from) && !isFront(to) && Math.hypot(from.x - to.x, from.z - to.z) < 1.5) return 'settle';
  return null;
};

/** Where a book is at time `k` (0..1) of a journey of the given kind. */
const poseAlong = (kind: MoveKind, from: BookPose, to: BookPose, k: number): BookPose => {
  const e = easeInOut(k);
  const lerp = THREE.MathUtils.lerp;
  if (kind === 'settle') {
    // Falling onto the book below once the one between is gone: gathering speed.
    return { x: lerp(from.x, to.x, k), y: lerp(from.y, to.y, k * k), z: lerp(from.z, to.z, k), yaw: lerp(from.yaw, to.yaw, k) };
  }
  if (kind === 'aside') {
    // Lifted, carried over the table and set down on top of the pile.
    return {
      x: lerp(from.x, to.x, e),
      y: lerp(from.y, to.y, e) + ASIDE_ARC * Math.sin(Math.PI * k),
      z: lerp(from.z, to.z, e),
      yaw: lerp(from.yaw, to.yaw, e),
    };
  }
  // Drawn out of the pile at its own height first — there may be books on it —
  // and only once clear of the pile lifted down in front of the reader.
  const s = THREE.MathUtils.clamp((k - FETCH_CLEAR) / (1 - FETCH_CLEAR), 0, 1);
  return {
    x: lerp(from.x, to.x, e),
    y: lerp(from.y, to.y, easeInOut(s)) + FETCH_ARC * Math.sin(Math.PI * s),
    z: lerp(from.z, to.z, e),
    yaw: lerp(from.yaw, to.yaw, e),
  };
};

const MOVE_TIMING: Record<MoveKind, { delay: number; duration: number }> = {
  aside: { delay: 0, duration: ASIDE_SECONDS },
  fetch: { delay: 0, duration: FETCH_SECONDS },
  // The books above the one drawn out wait until it is clear of them.
  settle: { delay: FETCH_SECONDS * FETCH_CLEAR * 0.85, duration: SETTLE_SECONDS },
};

/** Carries a book to wherever it now belongs on the table: onto the pile, out of it, or down it. */
const MovingBook = ({ pose, instant, children }: { pose: BookPose; instant: boolean; children: ReactNode }) => {
  const group = useRef<THREE.Group>(null);
  const current = useRef<BookPose>({ ...pose });
  const journey = useRef<{ kind: MoveKind; from: BookPose; to: BookPose; t: number } | null>(null);
  const place = (p: BookPose) => {
    const g = group.current;
    if (!g) return;
    g.position.set(p.x, p.y, p.z);
    g.rotation.set(0, p.yaw, 0);
  };
  const { x, y, z, yaw } = pose;
  useLayoutEffect(() => {
    const to = { x, y, z, yaw };
    const from = current.current;
    if (samePose(from, to) && !journey.current) {
      place(to);
      return;
    }
    const kind = instant ? null : moveKind(from, to);
    if (!kind) {
      journey.current = null;
      current.current = to;
      place(to);
      return;
    }
    journey.current = { kind, from: { ...from }, to, t: 0 };
  }, [x, y, z, yaw, instant]);

  useFrame((_, delta) => {
    const j = journey.current;
    if (!j) return;
    j.t += delta;
    const { delay, duration } = MOVE_TIMING[j.kind];
    const k = THREE.MathUtils.clamp((j.t - delay) / duration, 0, 1);
    current.current = poseAlong(j.kind, j.from, j.to, k);
    place(current.current);
    if (k >= 1) journey.current = null;
  });

  return <group ref={group}>{children}</group>;
};

/** prefers-reduced-motion, kept up to date. */
const useReducedMotion = () => {
  const query = '(prefers-reduced-motion: reduce)';
  const [reduced, setReduced] = useState(() => window.matchMedia?.(query).matches ?? false);
  useEffect(() => {
    const media = window.matchMedia?.(query);
    if (!media) return;
    const update = () => setReduced(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  return reduced;
};

/** Which book lies in front of the reader, and the pile beside them, bottom first. */
interface TableLayout {
  /** Null for the moment between setting one book down and taking up the next. */
  front: number | null;
  pile: number[];
}

const BookTableScene = ({
  books,
  initialClassId,
  onNodeClick,
  nodePage,
  onNodeAction,
  skillPage,
  onSkillAction,
  onLeaveBook,
  atChapter,
  onToggleChapter,
  passport = null,
  currentGameYear = null,
  perks = null,
}: BookTableSceneProps) => {
  const spreads = useMemo(() => books.map((b) => buildSpread(b.tree, b.progress, !b.own)), [books]);
  // Each book's subclass chapter, if it has one; kept stable so its pages aren't redrawn needlessly.
  const chapters = useMemo(
    () =>
      books.map((b) =>
        b.chapter
          ? { spread: buildSpread(b.chapter.tree, b.chapter.progress, false), title: b.chapter.title, intro: b.chapter.intro }
          : null,
      ),
    [books],
  );

  // The table is the player's own class's — or, in development, whichever `?table=` asks for.
  const ownClassId = books.find((b) => b.own)?.classId ?? initialClassId;
  const tableClassId = useMemo(() => readDevTableOverride() ?? ownClassId, [ownClassId]);
  const background = backgroundOf(tableClassId);

  const [layout, setLayout] = useState<TableLayout>(() => ({
    front: initialClassId,
    pile: books.map((b) => b.classId).filter((id) => id !== initialClassId),
  }));
  // Books that arrive after the table was laid go onto the pile; any that went away leave it.
  useEffect(() => {
    setLayout((l) => {
      const ids = books.map((b) => b.classId);
      // Null only between two steps of an exchange; a book that vanished from in front is replaced by the player's own.
      const front =
        l.front === null || ids.includes(l.front) ? l.front : ids.includes(initialClassId) ? initialClassId : ids[0] ?? null;
      const pile = l.pile.filter((id) => ids.includes(id) && id !== front);
      for (const id of ids) if (id !== front && !pile.includes(id)) pile.push(id);
      const unchanged = front === l.front && pile.length === l.pile.length && pile.every((id, i) => id === l.pile[i]);
      return unchanged ? l : { front, pile };
    });
  }, [books, initialClassId]);

  // The book in front waits shut until the player opens it.
  const [opened, setOpened] = useState(false);
  // The passport, taken up off the table to be read.
  const [readingPaper, setReadingPaper] = useState(false);
  // The celestial sphere, taken up off the table, and the star chosen on it.
  const [readingSky, setReadingSky] = useState(false);
  const [chosenPerk, setChosenPerk] = useState<CharacterPerk | null>(null);
  // A book is being set aside and another taken up: the table takes no other orders meanwhile.
  const [swapping, setSwapping] = useState(false);
  const reducedMotion = useReducedMotion();

  // A phone held upright: the open book is read a page at a time.
  const frame = useRef<HTMLDivElement>(null);
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setNarrow(width / Math.max(1, height) < NARROW_ASPECT);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  /**
   * Which page is in view on a narrow screen. By default it follows what is
   * written: a node's or a skill's page on the left, the tree on the right.
   * The player can turn to the other page; whatever is opened next takes
   * them back to where it is written.
   */
  const [pageChoice, setPageChoice] = useState<'left' | 'right' | null>(null);
  // The quill writing a node just taken in the open book.
  const [writing, setWriting] = useState<QuillStroke | null>(null);

  const pageContext = !opened
    ? 'shut'
    : skillPage
      ? `skill-${skillPage.skillId}`
      : nodePage
        ? `node-${nodePage.nodeId}`
        : atChapter
          ? 'chapter'
          : 'tree';
  useEffect(() => setPageChoice(null), [pageContext]);
  const page: 'left' | 'right' | null =
    narrow && opened ? pageChoice ?? (skillPage || nodePage ? 'left' : 'right') : null;
  /** A node's or a skill's page is open and the camera leans in to read it. */
  const reading = opened && (nodePage !== null || skillPage !== null);
  /** The HUD gives up its room to the pages: only the close button stays, low down. */
  const compactHud = page !== null || reading || readingSky;

  // The swap is a short sequence of timed steps; none may outlive the table.
  const timers = useRef<number[]>([]);
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), []);
  const later = useCallback((seconds: number, step: () => void) => {
    timers.current.push(window.setTimeout(step, seconds * 1000));
  }, []);

  /**
   * Takes a book off the pile: the one in front is shut and set on top of the
   * pile, then the chosen one is drawn out, laid in front and opened.
   */
  const takeBook = useCallback(
    (classId: number) => {
      const old = layout.front;
      if (swapping || old === null || old === classId || !layout.pile.includes(classId)) return;
      setSwapping(true);
      setReadingPaper(false);
      setReadingSky(false);
      setWriting(null);
      const wasOpen = opened;
      if (wasOpen) {
        setOpened(false);
        onLeaveBook();
      }
      // Under reduced motion the books are simply where they belong, but a book
      // still shuts before it goes: its cover would otherwise leave it half open.
      const instant = reducedMotion;
      later(wasOpen ? OPEN_SECONDS + 0.05 : 0, () => {
        setLayout((l) => ({ front: null, pile: [...l.pile.filter((id) => id !== old), old] }));
        later(instant ? 0 : ASIDE_SECONDS + 0.05, () => {
          setLayout((l) => ({ front: classId, pile: l.pile.filter((id) => id !== classId) }));
          later(instant ? 0 : FETCH_SECONDS + 0.1, () => {
            setSwapping(false);
            setOpened(true);
          });
        });
      });
    },
    [layout, swapping, opened, onLeaveBook, reducedMotion, later],
  );

  const openFront = useCallback(() => {
    if (swapping || layout.front === null) return;
    setReadingPaper(false);
    setReadingSky(false);
    setOpened(true);
  }, [swapping, layout.front]);

  // The passport lies by the player's seat, whichever book is in front of them.
  const paperSpot = passport ? { x: DOSSIER_SPOT.x, z: DOSSIER_SPOT.z } : null;
  const toggleReadingPaper = useCallback(() => {
    if (readingPaper) {
      setReadingPaper(false);
      return;
    }
    if (swapping) return;
    // Taken up off the table: the book in front is shut first.
    if (opened) {
      setOpened(false);
      onLeaveBook();
    }
    setReadingPaper(true);
    setReadingSky(false);
  }, [readingPaper, swapping, opened, onLeaveBook]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setReadingPaper(false);
        setReadingSky(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // The sphere has its own place on each class's table.
  const skySpot = perks ? { x: sphereSpotOf(tableClassId)[0], z: sphereSpotOf(tableClassId)[1] } : null;
  // Come from the profile's «Небесная сфера» link (`?sky=1`): the sphere is taken up once it stands on the table.
  const wantsSky = useRef(new URLSearchParams(window.location.search).get('sky') === '1');
  useEffect(() => {
    if (!skySpot || !wantsSky.current) return;
    wantsSky.current = false;
    setReadingSky(true);
  }, [skySpot]);
  const takeUpSky = useCallback(() => {
    if (swapping) return;
    if (opened) {
      setOpened(false);
      onLeaveBook();
    }
    setReadingPaper(false);
    setReadingSky(true);
  }, [swapping, opened, onLeaveBook]);
  // Put down, it forgets the star: taken up again, it opens on the tally.
  useEffect(() => {
    if (!readingSky) setChosenPerk(null);
  }, [readingSky]);

  // Reading a page at a time, a swipe turns to the other page.
  const swipe = useRef<{ x: number; at: number } | null>(null);
  const handlePointerDown = (e: ReactPointerEvent) => {
    swipe.current = { x: e.clientX, at: performance.now() };
  };
  const handlePointerUp = (e: ReactPointerEvent) => {
    const start = swipe.current;
    swipe.current = null;
    if (!page || !start || performance.now() - start.at > SWIPE_MS) return;
    const dx = e.clientX - start.x;
    if (Math.abs(dx) < SWIPE_PX) return;
    setPageChoice(dx < 0 ? 'right' : 'left');
  };

  useEffect(() => () => {
    document.body.style.cursor = '';
  }, []);

  const current = books.find((b) => b.classId === layout.front) ?? null;
  // «Облегчённая графика» in the settings: plain resolution, no smoothing, no drifting dust.
  const lowGraphics = useClientPrefs().graphics === 'low';

  /** Where each book belongs now: in front, or at its level of the pile. */
  const poseOf = (classId: number): BookPose => {
    if (classId === layout.front) return FRONT_POSE;
    const level = Math.max(0, layout.pile.indexOf(classId));
    return stackPose(level, layout.pile.slice(0, level));
  };
  const pileTop = layout.pile[layout.pile.length - 1] ?? null;

  return (
    <div ref={frame} className="relative w-full h-full touch-pan-y" onPointerDown={handlePointerDown} onPointerUp={handlePointerUp}>
      <Canvas dpr={lowGraphics ? 1 : [1, 1.75]} gl={{ antialias: !lowGraphics, powerPreference: 'high-performance' }} camera={{ fov: CAMERA_FOV, near: 0.1, far: 300 }}>
        <color attach="background" args={[background]} />
        <MetalEnvironment>
          <ClassTable classId={tableClassId} stroke={writing} lowGraphics={lowGraphics} />
          {books.map((book, i) => {
            const inFront = book.classId === layout.front;
            const settled = inFront && !swapping;
            return (
              <MovingBook key={book.classId} pose={poseOf(book.classId)} instant={reducedMotion}>
                <Book
                  classId={book.classId}
                  title={book.title}
                  position={[0, 0, 0]}
                  restYaw={REST_YAW}
                  open={opened && inFront}
                  onSelect={() => (inFront ? openFront() : takeBook(book.classId))}
                  spread={spreads[i]}
                  onNodeClick={onNodeClick}
                  nodePage={opened && inFront ? nodePage : null}
                  onNodeAction={onNodeAction}
                  skillPage={opened && inFront ? skillPage : null}
                  onSkillAction={onSkillAction}
                  chapter={chapters[i]}
                  atChapter={atChapter && inFront}
                  onToggleChapter={onToggleChapter}
                  onInk={(stroke) => {
                    setWriting(stroke);
                    // The quill writes on the tree: turn there to watch it.
                    setPageChoice('right');
                  }}
                  hoverLift={!swapping && (inFront || book.classId === pileTop) ? HOVER_LIFT : 0}
                  stacked={!settled}
                  covered={!inFront && book.classId !== pileTop}
                />
              </MovingBook>
            );
          })}
          {perks && skySpot && (
            <CelestialSphere
              classId={tableClassId}
              perks={perks}
              position={[skySpot.x, 0, skySpot.z]}
              focused={readingSky}
              narrow={narrow}
              selected={chosenPerk}
              onSelect={setChosenPerk}
              onTakeUp={takeUpSky}
            />
          )}
          {passport && paperSpot && (
            <CharacterDossier
              data={passport}
              currentGameYear={currentGameYear}
              position={[paperSpot.x, 0, paperSpot.z]}
              yaw={DOSSIER_SPOT.yaw}
              onToggle={toggleReadingPaper}
            />
          )}
        </MetalEnvironment>
        <CameraRig
          open={opened}
          reading={reading}
          paper={paperSpot}
          readingPaper={readingPaper}
          sky={skySpot}
          readingSky={readingSky}
          page={page}
          narrow={narrow}
          background={background}
          still={reducedMotion}
        />
      </Canvas>

      {/* A page at a time: across to the other page */}
      {page && (
        <button
          onClick={() => setPageChoice(page === 'right' ? 'left' : 'right')}
          aria-label={page === 'right' ? 'Левая страница' : 'Правая страница'}
          className={`absolute top-1/2 -translate-y-1/2 ${
            page === 'right' ? 'left-1.5' : 'right-1.5'
          } z-10 rounded-full bg-black/50 backdrop-blur-sm p-2.5 text-white/70 hover:text-white transition-colors duration-200`}
        >
          {page === 'right' ? <ChevronLeft size={20} /> : <ChevronRight size={20} />}
        </button>
      )}

      {/* Open / close the book in front of the player, and beside it, take up the celestial sphere */}
      <div
        className={`absolute ${
          // Reading, they take the switcher's place, above the view toggle.
          compactHud ? 'bottom-14' : 'bottom-[6.75rem]'
        } left-1/2 -translate-x-1/2 z-10 flex items-center gap-2`}
      >
      <button
        onClick={() => {
          if (readingPaper) {
            setReadingPaper(false);
            return;
          }
          if (readingSky) {
            setReadingSky(false);
            return;
          }
          if (opened) {
            onLeaveBook();
            setOpened(false);
          } else openFront();
        }}
        disabled={swapping && !readingPaper && !readingSky}
        className={`whitespace-nowrap rounded-lg bg-black/50 backdrop-blur-sm px-4 py-2 text-xs uppercase tracking-wide transition-colors duration-200 disabled:opacity-40 ${
          opened || readingPaper || readingSky || swapping ? 'text-white/50 hover:text-white' : 'text-gold hover:text-white animate-pulse'
        }`}
      >
        {readingSky ? 'Вернуть сферу на стол' : readingPaper ? 'Отложить паспорт' : opened ? 'Закрыть книгу' : swapping ? 'Меняем книгу…' : 'Открыть книгу'}
      </button>
      {skySpot && !readingSky && !readingPaper && (
        <button
          onClick={takeUpSky}
          disabled={swapping}
          className="whitespace-nowrap rounded-lg bg-black/50 backdrop-blur-sm px-4 py-2 text-xs uppercase tracking-wide text-gold hover:text-white transition-colors duration-200 disabled:opacity-40"
        >
          Открыть перки
        </button>
      )}
      </div>

      {/*
        The books on the table, for whoever can't or won't reach into the pile:
        choosing one plays the same exchange as touching it there. Put away
        while a page is read, which needs the room.
      */}
      <div
        role="group"
        aria-label="Книги на столе"
        className={`absolute bottom-14 left-1/2 -translate-x-1/2 z-10 items-center gap-1 rounded-lg bg-black/50 backdrop-blur-sm p-1 ${
          compactHud ? 'hidden' : 'flex'
        }`}
      >
        {books.map((book) => {
          const inFront = book.classId === layout.front;
          return (
            <button
              key={book.classId}
              onClick={() => takeBook(book.classId)}
              disabled={swapping || inFront}
              aria-pressed={inFront}
              aria-label={`Книга ${CLASS_GENITIVE[book.classId] ?? book.title}${book.own ? ' — ваш класс' : ''}${
                inFront ? ', лежит перед вами' : ''
              }`}
              className={`rounded-md px-2 sm:px-3 py-1.5 text-[11px] sm:text-xs uppercase tracking-wide whitespace-nowrap transition-colors duration-200 disabled:cursor-default ${
                inFront ? 'bg-white/10 text-gold' : 'text-white/50 hover:text-white disabled:opacity-40 disabled:hover:text-white/50'
              }`}
            >
              Книга {CLASS_GENITIVE[book.classId] ?? book.title}
              {book.own && <span className="block text-[9px] normal-case text-gold/70 leading-none">ваш класс</span>}
            </button>
          );
        })}
      </div>

      {current && !current.own && (
        <div className="absolute top-16 sm:top-3 left-1/2 -translate-x-1/2 z-10 rounded-lg bg-black/50 backdrop-blur-sm px-3 py-1 text-[11px] text-white/60 whitespace-nowrap">
          Чужая книга — только для чтения
        </div>
      )}
    </div>
  );
};

export default BookTableScene;
