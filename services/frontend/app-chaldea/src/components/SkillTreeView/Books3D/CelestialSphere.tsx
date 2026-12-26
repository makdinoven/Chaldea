import { useEffect, useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import type { ThreeEvent } from '@react-three/fiber';
import * as THREE from 'three';
import type { CharacterPerk } from '../../../types/perks';
import { noRaycast, useDisposable, useMetal } from './bookParts';
import { mulberry32 } from './bookTextures';
import { LABEL_LATITUDE, SKY_CATEGORIES, buildSkyChart, categoryOf, sectorLongitude } from './perkSky';
import { NOTE_PX, createPerkNoteCanvas, drawPerkNote, noteTexture } from './perkNoteInk';

/*
  The celestial sphere (FEAT-269): an armillary sphere on the table, the same
  shape on every class's table, since perks are shared by all classes, but cast
  in the class's own metal (owner, 2026-12-26): blackened iron for the warrior,
  dark bronze for the rogue, silver for the mage. Inside
  its rings turns a dark globe of the sky; every perk is a star on it, each
  category a constellation in its own fifth of the sky (see perkSky). Open
  perks burn gold and the lines between them draw the constellation in.

  Touched on the table it is taken up (the camera comes close, see
  BookTableScene); then the globe can be turned by dragging and a star touched
  to read it on the inked slip of parchment standing beside the sphere.
*/

/** Sizes before SPHERE_SCALE, world units; where it stands: sphereSpotOf. */
/** The owner found it too small at first (2026-12-26): everything below, slip included, is scaled up by this. */
export const SPHERE_SCALE = 2.5;
export const SPHERE = {
  globe: 0.4,
  /** Height of the globe's centre above the table. */
  centreY: 1.14,
  meridian: 0.55,
  horizon: { inner: 0.6, outer: 0.68, y: 1.14 },
  /** Tilt of the pole, as the sky's is. */
  tilt: 0.41,
} as const;

/** The slip beside the sphere, in sphere units (before SPHERE_SCALE). */
export const NOTE_SIZE = { width: 0.72, height: (0.72 * NOTE_PX.h) / NOTE_PX.w } as const;
/**
 * Where the slip is, relative to the sphere's foot; y is its lower edge. On a
 * wide screen it hangs on a cord from the horizon ring, clear of whatever lies
 * on the table beside the sphere (owner, 2026-12-26: on the rogue's table a
 * slip standing on the table ran into the inkwell). On a phone it lies in front.
 */
export const noteSpot = (narrow: boolean) =>
  narrow
    ? { x: 0, y: 0.01, z: 1.6, lean: -1.2, hangs: false }
    // Toward the middle of the table: every table keeps its sphere on the left.
    : { x: 1.06, y: 0.04, z: 0.2, lean: 0, hangs: true };

/** How fast the globe turns by itself, radians a second, and how far a drag turns it, radians a pixel. */
const IDLE_SPIN = 0.12;
const DRAG = { spin: 0.009, pitch: 0.006, maxPitch: 0.7 } as const;
const STAR_SURFACE = 1.012;

const FOOT_PROFILE: [number, number][] = [
  [0, 0], [0.33, 0], [0.35, 0.025], [0.3, 0.055], [0.14, 0.09], [0.09, 0.15], [0.11, 0.2], [0.07, 0.25],
  [0.05, 0.45], [0.085, 0.5], [0.06, 0.55], [0.035, 0.6], [0, 0.61],
];

/** The sky as an equirectangular picture: deep blue, star dust, the five sectors' borders, their names high up. */
const createSkyTexture = () => {
  const W = 2048;
  const H = 1024;
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas context unavailable');
  const rand = mulberry32(1969);
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, '#0b1634');
  g.addColorStop(0.5, '#101c40');
  g.addColorStop(1, '#0b1634');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
  // A faint milky band.
  for (let i = 0; i < 40; i++) {
    const x = rand() * W;
    const y = H * 0.5 + Math.sin((x / W) * Math.PI * 2) * H * 0.15 + (rand() - 0.5) * 80;
    const r = 40 + rand() * 120;
    const m = ctx.createRadialGradient(x, y, 0, x, y, r);
    m.addColorStop(0, 'rgba(120,140,200,0.07)');
    m.addColorStop(1, 'rgba(120,140,200,0)');
    ctx.fillStyle = m;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  // Dust: the sky's own small stars, not perks.
  for (let i = 0; i < 1800; i++) {
    ctx.fillStyle = `rgba(220,225,255,${0.15 + rand() * 0.4})`;
    const s = rand() < 0.95 ? 1 : 2;
    ctx.fillRect(rand() * W, rand() * H, s, s);
  }
  const u = (lon: number) => ((((lon + 90) % 360) + 360) % 360) / 360 * W;
  const v = (lat: number) => ((90 - lat) / 180) * H;
  // Parallels every 30°, and the borders between the constellations' sectors, in thin gilt.
  ctx.strokeStyle = 'rgba(214,176,96,0.28)';
  ctx.lineWidth = 2;
  for (const lat of [-60, -30, 0, 30, 60]) {
    ctx.beginPath();
    ctx.moveTo(0, v(lat));
    ctx.lineTo(W, v(lat));
    ctx.stroke();
  }
  ctx.strokeStyle = 'rgba(214,176,96,0.45)';
  for (let i = 0; i < SKY_CATEGORIES.length; i++) {
    const x = u(i * 72 + 36);
    ctx.beginPath();
    ctx.moveTo(x, v(80));
    ctx.lineTo(x, v(-80));
    ctx.stroke();
  }
  // Each constellation's name, stretched across so it reads true on the curve.
  const stretch = 1 / Math.cos(THREE.MathUtils.degToRad(LABEL_LATITUDE));
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = 'bold 22px serif';
  for (const category of SKY_CATEGORIES) {
    const { name, colour } = categoryOf(category);
    ctx.save();
    ctx.translate(u(sectorLongitude(category)), v(LABEL_LATITUDE));
    ctx.scale(stretch, 1);
    ctx.fillStyle = colour;
    ctx.globalAlpha = 0.9;
    ctx.fillText(name.toUpperCase(), 0, 0);
    ctx.restore();
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
};

/** A soft round glow for the stars. */
const createGlowTexture = () => {
  const S = 64;
  const canvas = document.createElement('canvas');
  canvas.width = S;
  canvas.height = S;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas context unavailable');
  const g = ctx.createRadialGradient(S / 2, S / 2, 0, S / 2, S / 2, S / 2);
  g.addColorStop(0, 'rgba(255,255,255,1)');
  g.addColorStop(0.25, 'rgba(255,255,255,0.45)');
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, S, S);
  return new THREE.CanvasTexture(canvas);
};

/** The constellations' figures: great-circle arcs just off the globe, lit ones and faint ones apart. */
const createLines = (chart: ReturnType<typeof buildSkyChart>, lit: boolean) => {
  const points: number[] = [];
  const a = new THREE.Vector3();
  const b = new THREE.Vector3();
  const r = SPHERE.globe * 1.004;
  for (const edge of chart.edges) {
    if (edge.lit !== lit) continue;
    const from = chart.stars[edge.a].dir;
    const to = chart.stars[edge.b].dir;
    const steps = 10;
    for (let i = 0; i < steps; i++) {
      a.copy(from).lerp(to, i / steps).normalize().multiplyScalar(r);
      b.copy(from).lerp(to, (i + 1) / steps).normalize().multiplyScalar(r);
      points.push(a.x, a.y, a.z, b.x, b.y, b.z);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
  return g;
};

interface StarProps {
  perk: CharacterPerk;
  dir: THREE.Vector3;
  colour: string;
  glow: THREE.Texture;
  selected: boolean;
  focused: boolean;
  onPick: (perk: CharacterPerk) => void;
}

const Star = ({ perk, dir, colour, glow, selected, focused, onPick }: StarProps) => {
  const ring = useRef<THREE.Mesh>(null);
  const position = useMemo(() => dir.clone().multiplyScalar(SPHERE.globe * STAR_SURFACE), [dir]);
  const facing = useMemo(() => new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), dir), [dir]);
  useFrame(({ clock }) => {
    if (ring.current) ring.current.scale.setScalar(1 + Math.sin(clock.elapsedTime * 4) * 0.15);
  });
  const open = perk.is_unlocked;
  const shutLegendary = !open && perk.rarity === 'legendary';
  const shutRare = !open && perk.rarity === 'rare';
  return (
    <group position={position} quaternion={facing}>
      {open ? (
        <>
          <mesh raycast={noRaycast}>
            <sphereGeometry args={[0.012, 10, 8]} />
            <meshBasicMaterial color="#ffe2a0" toneMapped={false} />
          </mesh>
          <sprite raycast={noRaycast} scale={0.1}>
            <spriteMaterial map={glow} color={colour} transparent opacity={0.9} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
          </sprite>
        </>
      ) : shutLegendary ? (
        // A dark knot of nebula: something is there, nothing more is told.
        <sprite raycast={noRaycast} scale={0.09}>
          <spriteMaterial map={glow} color="#5a2a78" transparent opacity={0.45} depthWrite={false} blending={THREE.AdditiveBlending} />
        </sprite>
      ) : shutRare ? (
        <>
          <mesh raycast={noRaycast}>
            <sphereGeometry args={[0.006, 8, 6]} />
            <meshBasicMaterial color="#b8a8e0" />
          </mesh>
          <sprite raycast={noRaycast} scale={0.07}>
            <spriteMaterial map={glow} color="#8a78c8" transparent opacity={0.4} depthWrite={false} blending={THREE.AdditiveBlending} />
          </sprite>
        </>
      ) : (
        <mesh raycast={noRaycast}>
          <sphereGeometry args={[0.007, 8, 6]} />
          <meshBasicMaterial color="#9aa0b8" />
        </mesh>
      )}
      {selected && (
        <mesh ref={ring} raycast={noRaycast}>
          <torusGeometry args={[0.03, 0.003, 6, 24]} />
          <meshBasicMaterial color="#ffd27a" toneMapped={false} />
        </mesh>
      )}
      {/* A larger, unseen target, so a fingertip can find a star */}
      {focused && (
        <mesh
          visible={false}
          onClick={(e: ThreeEvent<MouseEvent>) => {
            e.stopPropagation();
            if (e.delta <= 8) onPick(perk);
          }}
          onPointerOver={(e: ThreeEvent<PointerEvent>) => {
            e.stopPropagation();
            document.body.style.cursor = 'pointer';
          }}
          onPointerOut={() => {
            document.body.style.cursor = '';
          }}
        >
          <sphereGeometry args={[0.04, 8, 6]} />
        </mesh>
      )}
    </group>
  );
};

/** The parchment slip standing beside the sphere, inked anew whenever the chosen star changes. */
const PerkNote = ({ perks, selected, focused, narrow, brass }: { perks: CharacterPerk[]; selected: CharacterPerk | null; focused: boolean; narrow: boolean; brass: THREE.Material }) => {
  const canvas = useMemo(createPerkNoteCanvas, []);
  const texture = useDisposable(() => noteTexture(canvas), [canvas]);
  useEffect(() => {
    drawPerkNote(canvas, perks, selected);
    texture.needsUpdate = true;
  }, [canvas, texture, perks, selected]);
  const group = useRef<THREE.Group>(null);
  const material = useRef<THREE.MeshStandardMaterial>(null);
  const sway = useRef<THREE.Group>(null);
  const shown = useRef(0);
  useFrame((_, delta) => {
    // Hung from the ring it stays when the sphere is put down (owner, 2026-12-26); lying in front, on a phone, it is put away.
    shown.current = THREE.MathUtils.damp(shown.current, focused || noteSpot(narrow).hangs ? 1 : 0, 4, delta);
    if (group.current) group.current.visible = shown.current > 0.01;
    if (material.current) material.current.opacity = shown.current;
  });
  useFrame(({ clock }) => {
    // Hung on its cord, it turns a little in the air.
    if (sway.current) {
      sway.current.rotation.y = Math.sin(clock.elapsedTime * 0.6) * 0.06;
      sway.current.rotation.z = Math.sin(clock.elapsedTime * 0.9 + 1) * 0.015;
    }
  });
  const spot = noteSpot(narrow);
  if (spot.hangs) {
    const top = spot.y + NOTE_SIZE.height;
    const ring = SPHERE.horizon.outer - 0.02;
    const armFrom = Math.hypot(spot.x, spot.z) > 0 ? ring / Math.hypot(spot.x, spot.z) : 0;
    const arm = new THREE.Vector3(spot.x * (1 - armFrom), 0, spot.z * (1 - armFrom));
    return (
      <group ref={group}>
        {/* A little brass arm off the horizon ring, out over where the slip hangs */}
        <mesh
          position={[spot.x * (1 + armFrom) / 2, SPHERE.horizon.y, spot.z * (1 + armFrom) / 2]}
          rotation={[0, -Math.atan2(spot.z, spot.x), Math.PI / 2]}
          material={brass}
          raycast={noRaycast}
        >
          <cylinderGeometry args={[0.008, 0.008, arm.length(), 6]} />
        </mesh>
        <group position={[spot.x, SPHERE.horizon.y, spot.z]}>
          <mesh position={[0, (top - SPHERE.horizon.y) / 2, 0]} raycast={noRaycast}>
            <cylinderGeometry args={[0.002, 0.002, Math.abs(SPHERE.horizon.y - top), 4]} />
            <meshStandardMaterial color="#3a2a1a" roughness={1} />
          </mesh>
          <group ref={sway} position={[0, top - SPHERE.horizon.y, 0]}>
            <mesh position={[0, -NOTE_SIZE.height / 2, 0]} raycast={noRaycast}>
              <planeGeometry args={[NOTE_SIZE.width, NOTE_SIZE.height]} />
              <meshStandardMaterial ref={material} map={texture} emissiveMap={texture} emissive="#ffffff" emissiveIntensity={0.4} roughness={0.9} transparent alphaTest={0.02} side={THREE.DoubleSide} />
            </mesh>
          </group>
        </group>
      </group>
    );
  }
  return (
    <group ref={group} position={[spot.x, 0, spot.z]} rotation={[spot.lean, 0, 0]}>
      <mesh position={[0, NOTE_SIZE.height / 2 + 0.01, 0]} raycast={noRaycast}>
        <planeGeometry args={[NOTE_SIZE.width, NOTE_SIZE.height]} />
        <meshStandardMaterial ref={material} map={texture} emissiveMap={texture} emissive="#ffffff" emissiveIntensity={0.4} roughness={0.9} transparent alphaTest={0.02} side={THREE.DoubleSide} />
      </mesh>
    </group>
  );
};

/** Each class's metal: the rings and foot, and the darker arms and axle. */
const SPHERE_METAL: Record<number, { main: string; dark: string; roughness: number; metalness?: number }> = {
  1: { main: '#5a5a60', dark: '#2e2e33', roughness: 0.5 },
  2: { main: '#7a5430', dark: '#3e2a16', roughness: 0.42 },
  // Darkened, tarnished silver: polished it outshone everything else on the table (owner, 2026-12-26).
  3: { main: '#6c707a', dark: '#45495a', roughness: 0.5, metalness: 0.65 },
};
const BRASS: { main: string; dark: string; roughness: number; metalness?: number } = { main: '#b8913f', dark: '#7a5a22', roughness: 0.32 };

interface CelestialSphereProps {
  /** Whose table it stands on: sets its metal. */
  classId: number;
  perks: CharacterPerk[];
  position: [number, number, number];
  /** Taken up off the table: the globe answers to dragging and its stars to touch. */
  focused: boolean;
  narrow: boolean;
  selected: CharacterPerk | null;
  onSelect: (perk: CharacterPerk | null) => void;
  /** Touched while it stands on the table: take it up. */
  onTakeUp: () => void;
}

const CelestialSphere = ({ classId, perks, position, focused, narrow, selected, onSelect, onTakeUp }: CelestialSphereProps) => {
  const metal = SPHERE_METAL[classId] ?? BRASS;
  const brass = useMetal(metal.main, metal.roughness, metal.metalness);
  const darkBrass = useMetal(metal.dark, metal.roughness + 0.08, metal.metalness);
  const sky = useDisposable(createSkyTexture, []);
  const glow = useDisposable(createGlowTexture, []);
  const chart = useMemo(() => buildSkyChart(perks), [perks]);
  const litLines = useDisposable(() => createLines(chart, true), [chart]);
  const dimLines = useDisposable(() => createLines(chart, false), [chart]);
  const foot = useMemo(() => FOOT_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);

  const spin = useRef<THREE.Group>(null);
  const pitch = useRef<THREE.Group>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);
  /** Where the globe is turning toward, to bring a chosen star round to face the reader. */
  const aim = useRef<number | null>(null);
  const { gl } = useThree();

  // Bring a newly chosen star round to the front.
  useEffect(() => {
    if (!selected) return;
    const star = chart.stars.find((s) => s.perk.id === selected.id);
    if (star && spin.current) {
      const want = -Math.atan2(star.dir.x, star.dir.z);
      const now = spin.current.rotation.y;
      // The nearest way round.
      aim.current = now + THREE.MathUtils.euclideanModulo(want - now + Math.PI, Math.PI * 2) - Math.PI;
    }
  }, [selected, chart]);

  // Dragging turns the globe; the drag is followed on the window so it may leave the globe.
  useEffect(() => {
    const move = (e: PointerEvent) => {
      const d = drag.current;
      if (!d || !spin.current || !pitch.current) return;
      spin.current.rotation.y += (e.clientX - d.x) * DRAG.spin;
      pitch.current.rotation.x = THREE.MathUtils.clamp(pitch.current.rotation.x + (e.clientY - d.y) * DRAG.pitch, -DRAG.maxPitch, DRAG.maxPitch);
      drag.current = { x: e.clientX, y: e.clientY };
    };
    const up = () => {
      drag.current = null;
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
  }, []);
  useEffect(() => {
    if (!focused) drag.current = null;
  }, [focused]);

  useFrame((_, delta) => {
    const s = spin.current;
    const p = pitch.current;
    if (!s || !p) return;
    if (drag.current) aim.current = null;
    else if (aim.current !== null) {
      s.rotation.y = THREE.MathUtils.damp(s.rotation.y, aim.current, 4, delta);
      if (Math.abs(s.rotation.y - aim.current) < 1e-3) aim.current = null;
    } else if (!focused || !selected) s.rotation.y += delta * (focused ? IDLE_SPIN * 0.3 : IDLE_SPIN);
    if (!focused) p.rotation.x = THREE.MathUtils.damp(p.rotation.x, 0, 2, delta);
  });

  return (
    <group position={position} scale={SPHERE_SCALE}>
      {/* Foot and stem */}
      <mesh material={brass} castShadow receiveShadow raycast={noRaycast}>
        <latheGeometry args={[foot, 36]} />
      </mesh>
      {/* The horizon ring, held on two arms from the stem */}
      <mesh position={[0, SPHERE.horizon.y, 0]} rotation={[-Math.PI / 2, 0, 0]} material={brass} raycast={noRaycast} castShadow>
        <ringGeometry args={[SPHERE.horizon.inner, SPHERE.horizon.outer, 64]} />
      </mesh>
      {[-1, 1].map((side) => (
        <mesh
          key={side}
          position={[side * 0.335, 0.87, 0]}
          rotation={[0, 0, -side * 0.81]}
          material={darkBrass}
          raycast={noRaycast}
          castShadow
        >
          <cylinderGeometry args={[0.014, 0.014, 0.79, 8]} />
        </mesh>
      ))}
      {/* The meridian ring, upright, facing the reader */}
      <mesh position={[0, SPHERE.centreY, 0]} material={brass} raycast={noRaycast} castShadow>
        <torusGeometry args={[SPHERE.meridian, 0.018, 10, 72]} />
      </mesh>

      <group position={[0, SPHERE.centreY, 0]}>
        <group ref={pitch}>
          <group rotation={[0, 0, SPHERE.tilt]}>
            {/* The pole's axle */}
            <mesh material={darkBrass} raycast={noRaycast}>
              <cylinderGeometry args={[0.01, 0.01, SPHERE.meridian * 2, 8]} />
            </mesh>
            <group ref={spin}>
              <mesh
                onPointerDown={(e: ThreeEvent<PointerEvent>) => {
                  if (!focused) return;
                  e.stopPropagation();
                  drag.current = { x: e.clientX, y: e.clientY };
                  aim.current = null;
                  gl.domElement.style.cursor = 'grabbing';
                }}
                onPointerUp={() => {
                  gl.domElement.style.cursor = '';
                }}
              >
                <sphereGeometry args={[SPHERE.globe, 64, 32]} />
                <meshStandardMaterial map={sky} emissiveMap={sky} emissive="#ffffff" emissiveIntensity={0.55} roughness={0.45} metalness={0.1} />
              </mesh>
              {/* Thin armillary rings turning with the sky: the equator and the sun's path */}
              <mesh rotation={[Math.PI / 2, 0, 0]} material={brass} raycast={noRaycast}>
                <torusGeometry args={[SPHERE.globe * 1.12, 0.007, 6, 72]} />
              </mesh>
              <mesh rotation={[Math.PI / 2 + 0.41, 0, 0]} material={darkBrass} raycast={noRaycast}>
                <torusGeometry args={[SPHERE.globe * 1.12, 0.006, 6, 72]} />
              </mesh>
              <lineSegments geometry={dimLines} raycast={noRaycast}>
                <lineBasicMaterial color="#9aa6d0" transparent opacity={0.22} depthWrite={false} />
              </lineSegments>
              <lineSegments geometry={litLines} raycast={noRaycast}>
                <lineBasicMaterial color="#ffd27a" transparent opacity={0.95} depthWrite={false} toneMapped={false} />
              </lineSegments>
              {chart.stars.map((s) => (
                <Star
                  key={s.perk.id}
                  perk={s.perk}
                  dir={s.dir}
                  colour={s.colour}
                  glow={glow}
                  selected={selected?.id === s.perk.id}
                  focused={focused}
                  onPick={onSelect}
                />
              ))}
            </group>
          </group>
        </group>
      </group>

      {/* On the table: touched anywhere, the sphere is taken up */}
      {!focused && (
        <mesh
          position={[0, SPHERE.centreY - 0.25, 0]}
          visible={false}
          onClick={(e: ThreeEvent<MouseEvent>) => {
            e.stopPropagation();
            if (e.delta <= 8) onTakeUp();
          }}
          onPointerOver={(e: ThreeEvent<PointerEvent>) => {
            e.stopPropagation();
            document.body.style.cursor = 'pointer';
          }}
          onPointerOut={() => {
            document.body.style.cursor = '';
          }}
        >
          <cylinderGeometry args={[SPHERE.horizon.outer, 0.36, SPHERE.centreY + 0.8, 16]} />
        </mesh>
      )}

      <PerkNote perks={perks} selected={selected} focused={focused} narrow={narrow} brass={brass} />
    </group>
  );
};

export default CelestialSphere;
