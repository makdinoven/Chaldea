import { useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Sparkles } from '@react-three/drei';
import * as THREE from 'three';
import { noRaycast, useDisposable, useMetal } from './bookParts';

/*
  The light beside each book, in the manner of its class: a soldier's tallow
  candles on an iron pricket, a rogue's stub burning in the neck of a bottle,
  a mage's candles hanging in the air with cold flames. Each casts its own
  colour of light onto its book.
*/

interface FlameProps {
  flame: THREE.Texture;
  glow: THREE.Texture;
  position: [number, number, number];
  colour: string;
  core: string;
  /** Larger flames for thick candles. */
  size?: number;
  /** How restless the flame is: 1 steady, 2 guttering. */
  unrest?: number;
  seed: number;
}

/** A tongue of flame with a bright core and a soft halo, flickering. */
const Flame = ({ flame, glow, position, colour, core, size = 1, unrest = 1, seed }: FlameProps) => {
  const tongue = useRef<THREE.Sprite>(null);
  const material = useRef<THREE.SpriteMaterial>(null);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime * 9 * unrest + seed * 7;
    const flick = 1 + (Math.sin(t) * 0.08 + Math.sin(t * 2.3) * 0.05) * unrest;
    tongue.current?.scale.set(0.34 * size * (2 - flick), 0.66 * size * flick, 1);
    if (material.current) material.current.opacity = 0.85 + Math.sin(t * 1.7) * 0.1;
  });
  return (
    <group position={position}>
      <sprite ref={tongue} raycast={noRaycast} scale={[0.34 * size, 0.66 * size, 1]}>
        <spriteMaterial
          ref={material}
          map={flame}
          color={colour}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
          toneMapped={false}
        />
      </sprite>
      <sprite raycast={noRaycast} position={[0, -0.04 * size, 0.01]} scale={[0.11 * size, 0.22 * size, 1]}>
        <spriteMaterial map={flame} color={core} transparent depthWrite={false} toneMapped={false} />
      </sprite>
      <sprite raycast={noRaycast} position={[0, -0.05, 0]} scale={[0.8 * size, 0.8 * size, 1]}>
        <spriteMaterial
          map={glow}
          color={colour}
          transparent
          opacity={0.4}
          depthWrite={false}
          blending={THREE.AdditiveBlending}
          toneMapped={false}
        />
      </sprite>
    </group>
  );
};

interface CandleLightProps {
  colour: string;
  glow: THREE.Texture;
  /** Base strength of the light it throws. */
  intensity: number;
  lightPosition: [number, number, number];
  /** Side of the pool of light thrown on the table, and how far the light reaches (world units). */
  poolSize?: number;
  reach?: number;
  poolOpacity?: number;
  /** How fast the light falls off; lower carries it further across the table. */
  decay?: number;
  unrest?: number;
  seed: number;
}

/** The pool of light a candle throws on the table, and the light itself, both flickering. */
const CandleLight = ({
  colour, glow, intensity, lightPosition, unrest = 1, seed, poolSize = 3.6, reach = 11, poolOpacity = 0.38, decay = 1.5,
}: CandleLightProps) => {
  const light = useRef<THREE.PointLight>(null);
  const pool = useRef<THREE.MeshBasicMaterial>(null);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime * 7 * unrest + seed * 11;
    const flick = 0.85 + (Math.sin(t) * 0.07 + Math.sin(t * 2.3) * 0.05 + Math.sin(t * 5.1) * 0.03) * unrest;
    if (light.current) light.current.intensity = intensity * flick;
    if (pool.current) pool.current.opacity = poolOpacity * flick;
  });
  return (
    <>
      <mesh raycast={noRaycast} rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.005, 0]}>
        <planeGeometry args={[poolSize, poolSize]} />
        <meshBasicMaterial
          ref={pool}
          map={glow}
          color={colour}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
          toneMapped={false}
        />
      </mesh>
      <pointLight ref={light} position={lightPosition} color={colour} distance={reach} decay={decay} />
    </>
  );
};

interface CandleProps {
  position: [number, number, number];
  flame: THREE.Texture;
  glow: THREE.Texture;
  seed: number;
  /** Warrior only: one big candle on the pricket instead of a pair. */
  single?: boolean;
  /** The hurricane lamp only: share of its full strength, for a lamp that is not the table's only light. */
  power?: number;
}

/* ===================== Warrior: tallow on an iron pricket ===================== */

const TALLOW = '#cdb98a';

/** Overall size of the pricket and its candles. */
const PRICKET_SCALE = 1.25;

/** Thick tallow candles impaled on the spikes of an iron pricket, heavy with drips. */
const WarriorCandle = ({ position, flame, glow, seed, single = false }: CandleProps) => {
  const iron = useMetal('#4d4e52', 0.55);
  const tallow = useDisposable(() => new THREE.MeshStandardMaterial({ color: TALLOW, roughness: 0.8 }), []);
  const candles: { x: number; z: number; h: number; r: number }[] = single
    ? [{ x: 0.15, z: 0.06, h: 0.82, r: 0.26 }]
    : [
        { x: 0, z: 0, h: 0.62, r: 0.2 },
        { x: 0.42, z: 0.18, h: 0.36, r: 0.17 },
      ];
  return (
    <group position={position} scale={PRICKET_SCALE}>
      {/* Owner, 2026-12-25: brighter than before (16, reach 11) — tallow candles should light the table. */}
      <CandleLight colour="#ffae52" glow={glow} intensity={34} reach={15} poolSize={4.8} poolOpacity={0.5} lightPosition={[0.8, 0.9, 0.8]} seed={seed} />
      {/* Three-legged iron dish */}
      <mesh position={[0.15, 0.11, 0.06]} material={iron} castShadow>
        <cylinderGeometry args={[0.6, 0.5, 0.06, 24]} />
      </mesh>
      {[0, 1, 2].map((i) => {
        const a = (i / 3) * Math.PI * 2;
        return (
          <mesh key={i} position={[0.15 + Math.cos(a) * 0.42, 0.04, 0.06 + Math.sin(a) * 0.42]} material={iron}>
            <boxGeometry args={[0.06, 0.08, 0.06]} />
          </mesh>
        );
      })}
      {candles.map((c, i) => (
        <group key={i} position={[c.x, 0.14, c.z]}>
          <mesh position={[0, c.h / 2, 0]} material={tallow} castShadow>
            <cylinderGeometry args={[c.r * 0.95, c.r * 1.08, c.h, 18]} />
          </mesh>
          {/* Melted rim and long drips down the side */}
          <mesh position={[0, c.h, 0]} rotation={[Math.PI / 2, 0, 0]} material={tallow}>
            <torusGeometry args={[c.r * 0.8, c.r * 0.2, 8, 18]} />
          </mesh>
          {[0.3, 2.1, 4.2].map((a, j) => (
            <mesh key={j} position={[Math.cos(a) * c.r, c.h * (0.55 + j * 0.1), Math.sin(a) * c.r]} scale={[0.5, 2.4, 0.5]} material={tallow}>
              <sphereGeometry args={[c.r * 0.22, 8, 8]} />
            </mesh>
          ))}
          <Flame flame={flame} glow={glow} position={[0, c.h + 0.32, 0]} colour="#ffb04a" core="#fff1c8" size={single ? 1.45 : 1.15} seed={seed * 3 + i} />
        </group>
      ))}
      {/* Sparks spat from the wicks */}
      <Sparkles raycast={noRaycast} count={8} scale={[0.8, 1.2, 0.8]} position={[0.15, 1.3, 0.1]} size={2} speed={0.8} color="#ffa04a" />
    </group>
  );
};

/* ===================== Rogue: a hurricane lamp ===================== */

/*
  Owner, 2026-12-26: the stub in a bottle gave the rogue's table too little
  light. In its place one big kerosene hurricane lamp stands in the table's far
  left corner and lights the whole table, warm and nearly steady, as a lamp
  burns. Lamp units: base on y = 0.
*/

/** The fuel tank, base to the burner collar. */
const TANK_PROFILE: [number, number][] = [
  [0, 0], [0.3, 0], [0.33, 0.03], [0.34, 0.1], [0.3, 0.17], [0.18, 0.21], [0.12, 0.23], [0.12, 0.27],
];
/** The glass globe, bulging, from the collar up to its narrow top. */
const GLOBE_PROFILE: [number, number][] = [
  [0.12, 0.27], [0.2, 0.36], [0.25, 0.5], [0.255, 0.62], [0.22, 0.74], [0.14, 0.84], [0.11, 0.88],
];
/** The vented cap over the globe. */
const CAP_PROFILE: [number, number][] = [
  [0.1, 0.88], [0.2, 0.9], [0.22, 0.93], [0.15, 0.99], [0.06, 1.02], [0.05, 1.06], [0, 1.06],
];
/** Overall size of the lamp. */
const LANTERN_SCALE = 1.9;

const RogueCandle = ({ position, flame, glow, seed, power = 1 }: CandleProps) => {
  const tank = useMemo(() => TANK_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const globe = useMemo(() => GLOBE_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const cap = useMemo(() => CAP_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  // Old tin, painted once in dark green, the paint worn through to the metal.
  const tin = useMetal('#3b4a3a', 0.45, 0.6);
  const brass = useMetal('#a8864a', 0.35);
  const wire = useMetal('#2a2a2a', 0.5);
  const glass = useDisposable(
    () =>
      new THREE.MeshPhysicalMaterial({
        color: '#fff2d8',
        roughness: 0.08,
        transparent: true,
        opacity: 0.28,
        emissive: '#ffb45a',
        emissiveIntensity: 0.35,
        side: THREE.DoubleSide,
        depthWrite: false,
      }),
    [],
  );
  return (
    <group position={position}>
      {/* Lights the whole table from its corner: strong, far-reaching, barely flickering */}
      <CandleLight
        colour="#ffc47a"
        glow={glow}
        intensity={60 * power}
        lightPosition={[0, 1.15, 0]}
        reach={34}
        decay={0.9}
        poolSize={7}
        poolOpacity={0.45}
        unrest={0.35}
        seed={seed}
      />
      <group scale={LANTERN_SCALE}>
        <mesh material={tin} castShadow receiveShadow>
          <latheGeometry args={[tank, 32]} />
        </mesh>
        {/* The burner collar and the wick key on its side */}
        <mesh position={[0, 0.27, 0]} material={brass}>
          <cylinderGeometry args={[0.13, 0.13, 0.03, 20]} />
        </mesh>
        <mesh position={[0.15, 0.25, 0]} rotation={[0, 0, Math.PI / 2]} material={brass}>
          <cylinderGeometry args={[0.012, 0.012, 0.08, 8]} />
        </mesh>
        <mesh position={[0.2, 0.25, 0]} rotation={[0, 0, Math.PI / 2]} material={brass}>
          <cylinderGeometry args={[0.03, 0.03, 0.012, 12]} />
        </mesh>
        <mesh material={glass}>
          <latheGeometry args={[globe, 32]} />
        </mesh>
        {/* The wire guard round the globe: uprights and two hoops */}
        {Array.from({ length: 6 }, (_, k) => {
          const a = (k / 6) * Math.PI * 2;
          return (
            <mesh key={k} position={[Math.cos(a) * 0.27, 0.58, Math.sin(a) * 0.27]} material={wire}>
              <cylinderGeometry args={[0.006, 0.006, 0.6, 5]} />
            </mesh>
          );
        })}
        {[0.42, 0.74].map((y) => (
          <mesh key={y} position={[0, y, 0]} rotation={[Math.PI / 2, 0, 0]} material={wire}>
            <torusGeometry args={[y < 0.5 ? 0.255 : 0.235, 0.007, 6, 28]} />
          </mesh>
        ))}
        <mesh material={tin} castShadow>
          <latheGeometry args={[cap, 28]} />
        </mesh>
        {/* The bail handle, lying back against the cap */}
        <mesh position={[0, 1.02, 0]} rotation={[0.9, 0, 0]} material={wire}>
          <torusGeometry args={[0.24, 0.009, 6, 24, Math.PI]} />
        </mesh>
        {/* The flame on its flat wick, steady behind the glass */}
        <Flame flame={flame} glow={glow} position={[0, 0.42, 0]} colour="#ffb24a" core="#fff4c8" size={0.55} unrest={0.4} seed={seed * 5} />
        <sprite raycast={noRaycast} position={[0, 0.5, 0]} scale={[0.9, 0.9, 1]}>
          <spriteMaterial map={glow} color="#ffb860" transparent opacity={0.55} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
        </sprite>
      </group>
    </group>
  );
};

/* ===================== Mage: candles hanging in the air ===================== */

const MAGE_CANDLES = [
  { x: 0, z: 0, h: 0.42, lift: 0.45, phase: 0 },
  { x: 0.45, z: 0.2, h: 0.32, lift: 0.3, phase: 2.1 },
  { x: -0.3, z: 0.25, h: 0.5, lift: 0.6, phase: 4.2 },
];

/** Overall size of the floating candles and how high they hang. */
const MAGE_SCALE = 1.5;

/** Slender white candles floating over the table, slowly rising and falling, burning cold. */
const MageCandle = ({ position, flame, glow, seed }: CandleProps) => {
  const wax = useDisposable(
    () => new THREE.MeshStandardMaterial({ color: '#f4f2ff', roughness: 0.4, emissive: '#9cc4ff', emissiveIntensity: 0.15 }),
    [],
  );
  const candles = useRef<(THREE.Group | null)[]>([]);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    candles.current.forEach((g, i) => {
      if (!g) return;
      const c = MAGE_CANDLES[i];
      g.position.y = c.lift + Math.sin(t * 0.8 + c.phase) * 0.12;
      g.rotation.z = Math.sin(t * 0.6 + c.phase) * 0.06;
    });
  });
  return (
    <group position={position} scale={MAGE_SCALE}>
      <CandleLight colour="#8fb8ff" glow={glow} intensity={13} lightPosition={[0.6, 1.8, 0.6]} unrest={0.6} seed={seed} />
      {MAGE_CANDLES.map((c, i) => (
        <group
          key={i}
          ref={(g) => {
            candles.current[i] = g;
          }}
          position={[c.x, c.lift, c.z]}
        >
          <mesh position={[0, c.h / 2, 0]} material={wax} castShadow>
            <cylinderGeometry args={[0.065, 0.07, c.h, 14]} />
          </mesh>
          <Flame flame={flame} glow={glow} position={[0, c.h + 0.22, 0]} colour="#a8d0ff" core="#ffffff" size={0.75} unrest={0.6} seed={seed * 7 + i} />
        </group>
      ))}
    </group>
  );
};

/* DB class ids: 1=Warrior, 2=Rogue, 3=Mage */
const CANDLES: Record<number, (props: CandleProps) => JSX.Element> = {
  1: WarriorCandle,
  2: RogueCandle,
  3: MageCandle,
};

const ClassCandle = ({ classId, ...props }: CandleProps & { classId: number }) => {
  const Candle = CANDLES[classId] ?? WarriorCandle;
  return <Candle {...props} />;
};

export default ClassCandle;

/** The hurricane lamp on its own, for a table that has another light besides (the warrior's map, owner 2026-12-26). */
export const HurricaneLamp = RogueCandle;

/* ===================== Mage: a wisp of light over the map ===================== */

/**
 * Owner, 2026-12-26: the mage's map wanted light in its middle. A wisp, a small
 * ball of cold light, hangs in the air over the map, drifting a little and
 * pulsing; it throws a pale blue pool onto the map below.
 */
export const MageWisp = ({ position, glow, seed }: { position: [number, number, number]; glow: THREE.Texture; seed: number }) => {
  const orb = useRef<THREE.Group>(null);
  const halo = useRef<THREE.SpriteMaterial>(null);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime + seed;
    if (orb.current) orb.current.position.set(Math.sin(t * 0.37) * 0.35, 1.45 + Math.sin(t * 0.8) * 0.14, Math.cos(t * 0.29) * 0.25);
    if (halo.current) halo.current.opacity = 0.75 + Math.sin(t * 2.1) * 0.15;
  });
  return (
    <group position={position}>
      <CandleLight colour="#b4ccff" glow={glow} intensity={48} lightPosition={[0, 1.45, 0]} reach={20} decay={1.1} poolSize={7} poolOpacity={0.4} unrest={0.25} seed={seed} />
      <group ref={orb}>
        <mesh raycast={noRaycast}>
          <sphereGeometry args={[0.13, 20, 14]} />
          <meshBasicMaterial color="#eaf2ff" toneMapped={false} />
        </mesh>
        <sprite raycast={noRaycast} scale={1.3}>
          <spriteMaterial ref={halo} map={glow} color="#9cbcff" transparent depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
        </sprite>
        <Sparkles raycast={noRaycast} count={14} scale={[0.9, 0.9, 0.9]} size={2.5} speed={0.4} color="#cfe0ff" />
      </group>
    </group>
  );
};
