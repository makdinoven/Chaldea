import { useMemo, useRef, type Ref } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { noRaycast, useDisposable, useMetal } from './bookParts';
import { mulberry32 } from './bookTextures';
import { TableWear } from './WarriorDressing';

/*
  The rogue's table, lived on (owner, 2026-12-26): its wood worn, burnt and
  wine-stained; a dagger driven into the map; a quiver of arrows; a cipher disc and a tablet of ciphers; a deck of cards with an ace
  slipped out of it; and, on a cushion beside the table, a cat asleep, its ear
  twitching now and then. All in table coordinates, none of it takes clicks.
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

const LETTERS = 'АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩЭЮЯ';

/* ---------- A dagger driven into the map ---------- */

/** Driven in at a slant, half its blade in the wood: guard, wrapped grip and a ring pommel above. */
const StuckDagger = ({ position, yaw, lean, scale = 1 }: { position: Spot; yaw: number; lean: number; scale?: number }) => {
  const steel = useMetal('#a2a6ad', 0.3);
  const iron = useMetal('#3d3e44', 0.5);
  const grip = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#2b1a10', roughness: 0.85 }), []);
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={scale}>
      <group rotation={[lean, 0, 0]}>
        {/* What shows of the blade: flat, narrowing into the wood */}
        <mesh position={[0, 0.22, 0]} castShadow>
          <cylinderGeometry args={[0.06, 0.02, 0.44, 4, 1]} />
          <primitive object={steel} attach="material" />
        </mesh>
        {/* A dark scar in the map where it went in */}
        <mesh position={[0, 0.003, 0]} rotation={[-Math.PI / 2 - lean, 0, 0]}>
          <planeGeometry args={[0.16, 0.05]} />
          <meshBasicMaterial color="#120a05" transparent opacity={0.7} depthWrite={false} />
        </mesh>
        <mesh position={[0, 0.46, 0]} rotation={[0, 0, Math.PI / 2]} material={iron} castShadow>
          <cylinderGeometry args={[0.025, 0.025, 0.36, 8]} />
        </mesh>
        {[-0.18, 0.18].map((x) => (
          <mesh key={x} position={[x, 0.46, 0]} material={iron}>
            <sphereGeometry args={[0.03, 8, 6]} />
          </mesh>
        ))}
        <mesh position={[0, 0.64, 0]} material={grip} castShadow>
          <cylinderGeometry args={[0.035, 0.04, 0.32, 10]} />
        </mesh>
        {/* The wrap's turns */}
        {[0.54, 0.6, 0.66, 0.72].map((y) => (
          <mesh key={y} position={[0, y, 0]} rotation={[Math.PI / 2, 0, 0]} material={grip}>
            <torusGeometry args={[0.04, 0.007, 5, 14]} />
          </mesh>
        ))}
        <mesh position={[0, 0.85, 0]} material={iron} castShadow>
          <torusGeometry args={[0.055, 0.016, 8, 18]} />
        </mesh>
      </group>
    </group>
  );
};

/* ---------- A quiver of arrows ---------- */

/** Fletching colours, one per arrow, a little mismatched as a working quiver is. */
const FLETCH = ['#d9d2c0', '#3a2a22', '#8a2a22', '#d9d2c0', '#2c2c2c', '#c9b48a', '#8a2a22'];

/** The quiver's outline seen flat: narrow at the base (-x), flaring to the mouth (+x), the base rounded. */
const createQuiverShape = () => {
  const s = new THREE.Shape();
  s.moveTo(-0.5, -0.09);
  s.quadraticCurveTo(-0.58, 0, -0.5, 0.09);
  s.lineTo(0.55, 0.15);
  s.lineTo(0.55, -0.15);
  s.closePath();
  return s;
};

/**
 * Owner, 2026-12-26 (in place of the throwing knives): a flat leather quiver
 * lying on the table — a flattened pouch, not a tube — narrow at the base and
 * flaring to the mouth, its edges stitched, two straps across it with iron
 * buckles, and arrows fanning out of the mouth, fletched. Local +x runs from
 * base to mouth.
 */
const Quiver = ({ position, yaw, scale = 1 }: { position: Spot; yaw: number; scale?: number }) => {
  const leather = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#4a2c18', roughness: 0.75 }), []);
  const dark = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#2a170c', roughness: 0.85 }), []);
  const shaft = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#a8804e', roughness: 0.7 }), []);
  const steel = useMetal('#8e9298', 0.35);
  const body = useDisposable(
    () => new THREE.ExtrudeGeometry(createQuiverShape(), { depth: 0.04, bevelEnabled: true, bevelThickness: 0.025, bevelSize: 0.02, bevelSegments: 4, curveSegments: 16 }),
    [],
  );
  const arrows = useMemo(() => {
    const rand = mulberry32(77);
    return FLETCH.map((colour, i) => {
      const k = i / (FLETCH.length - 1) - 0.5;
      return { colour, z: k * 0.2, yaw: -k * 0.25, out: 0.2 + rand() * 0.12, roll: rand() * Math.PI, y: 0.045 + rand() * 0.02 };
    });
  }, []);
  const ARROW = 1.3;
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={scale}>
      {/* The flat pouch, lying face up */}
      <mesh geometry={body} material={leather} position={[0, 0.07, 0]} rotation={[Math.PI / 2, 0, 0]} castShadow receiveShadow />
      {/* Stitched edges */}
      {[-1, 1].map((side) => (
        <group key={side}>
          {Array.from({ length: 14 }, (_, i) => {
            const t = i / 13;
            const x = -0.47 + t * 0.99;
            const w = 0.085 + t * 0.055;
            return (
              <mesh key={i} position={[x, 0.097, side * w]} rotation={[0, Math.atan2(0.06, 1.05) * side, 0]} material={dark}>
                <boxGeometry args={[0.035, 0.004, 0.008]} />
              </mesh>
            );
          })}
        </group>
      ))}
      {/* Two straps across, with iron buckles */}
      {[-0.2, 0.3].map((x) => (
        <group key={x} position={[x, 0, 0]}>
          <mesh position={[0, 0.1, 0]} material={dark}>
            <boxGeometry args={[0.06, 0.012, 0.31 + x * 0.06]} />
          </mesh>
          <mesh position={[0, 0.108, 0.04]}>
            <boxGeometry args={[0.07, 0.01, 0.05]} />
            <primitive object={steel} attach="material" />
          </mesh>
        </group>
      ))}
      {/* The rolled lip at the mouth */}
      <mesh position={[0.55, 0.055, 0]} rotation={[Math.PI / 2, 0, 0]} material={dark}>
        <capsuleGeometry args={[0.03, 0.3, 4, 8]} />
      </mesh>
      {/* Arrows: shafts back inside the pouch, nocks and fletching fanning out of the mouth */}
      {arrows.map((a, i) => (
        <group key={i} position={[0.55, a.y, a.z]} rotation={[0, a.yaw, 0]}>
          <mesh position={[a.out - ARROW / 2, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={shaft} castShadow>
            <cylinderGeometry args={[0.011, 0.011, ARROW, 6]} />
          </mesh>
          <group position={[a.out - 0.12, 0, 0]} rotation={[a.roll, 0, 0]}>
            {[0, (2 * Math.PI) / 3, (4 * Math.PI) / 3].map((r) => (
              <group key={r} rotation={[r, 0, 0]}>
                <mesh position={[0, 0.028, 0]}>
                  <boxGeometry args={[0.2, 0.045, 0.003]} />
                  <meshStandardMaterial color={a.colour} roughness={0.9} side={THREE.DoubleSide} />
                </mesh>
              </group>
            ))}
          </group>
          <mesh position={[a.out + 0.01, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={dark}>
            <cylinderGeometry args={[0.014, 0.012, 0.03, 6]} />
          </mesh>
        </group>
      ))}
    </group>
  );
};

/* ---------- The cipher disc and the cipher tablet ---------- */

/** One ring of letters round a disc: the outer fixed in order, the inner shuffled by the key. */
const createCipherFace = (inner: boolean) => {
  const S = 512;
  const { canvas, ctx } = makeCanvas(S, S);
  const rand = mulberry32(inner ? 9 : 8);
  const c = S / 2;
  ctx.fillStyle = inner ? '#5e4126' : '#b08a4c';
  ctx.beginPath();
  ctx.arc(c, c, c, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = inner ? 'rgba(230,200,150,0.6)' : 'rgba(60,40,15,0.8)';
  ctx.lineWidth = 3;
  for (const r of [c - 6, c * 0.72]) {
    ctx.beginPath();
    ctx.arc(c, c, r, 0, Math.PI * 2);
    ctx.stroke();
  }
  const letters = inner ? [...LETTERS].sort(() => rand() - 0.5) : [...LETTERS];
  ctx.fillStyle = inner ? '#ecd8b0' : '#2a1a08';
  ctx.font = `bold ${inner ? 30 : 34}px Georgia, serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  letters.forEach((ch, i) => {
    const a = (i / letters.length) * Math.PI * 2 - Math.PI / 2;
    const r = c * 0.86;
    ctx.save();
    ctx.translate(c + Math.cos(a) * r, c + Math.sin(a) * r);
    ctx.rotate(a + Math.PI / 2);
    ctx.fillText(ch, 0, 0);
    ctx.restore();
  });
  // Spokes between the letters.
  for (let i = 0; i < letters.length; i++) {
    const a = ((i + 0.5) / letters.length) * Math.PI * 2 - Math.PI / 2;
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(a) * c * 0.72, c + Math.sin(a) * c * 0.72);
    ctx.lineTo(c + Math.cos(a) * (c - 6), c + Math.sin(a) * (c - 6));
    ctx.stroke();
  }
  return canvasTexture(canvas);
};

/** A grid of letters scratched into wax, a key word cut at its head, a few squares marked. */
const createTabletFace = () => {
  const W = 512;
  const H = 384;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(12);
  ctx.fillStyle = '#2f2a22';
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = '#4a3f2c';
  ctx.fillRect(30, 30, W - 60, H - 60);
  ctx.strokeStyle = 'rgba(200,180,130,0.45)';
  ctx.lineWidth = 1.5;
  const cols = 8;
  const rows = 6;
  const cw = (W - 80) / cols;
  const ch = (H - 80) / rows;
  for (let i = 0; i <= cols; i++) {
    ctx.beginPath();
    ctx.moveTo(40 + i * cw, 40);
    ctx.lineTo(40 + i * cw, H - 40);
    ctx.stroke();
  }
  for (let j = 0; j <= rows; j++) {
    ctx.beginPath();
    ctx.moveTo(40, 40 + j * ch);
    ctx.lineTo(W - 40, 40 + j * ch);
    ctx.stroke();
  }
  ctx.font = 'bold 30px Georgia, serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  for (let i = 0; i < cols; i++) {
    for (let j = 0; j < rows; j++) {
      ctx.fillStyle = j === 0 ? '#e8c87a' : 'rgba(225,205,160,0.85)';
      ctx.fillText(LETTERS[Math.floor(rand() * LETTERS.length)], 40 + (i + 0.5) * cw, 40 + (j + 0.5) * ch);
      if (j > 0 && rand() < 0.1) {
        ctx.strokeStyle = 'rgba(160,30,20,0.8)';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(40 + (i + 0.5) * cw, 40 + (j + 0.5) * ch, 18, 0, Math.PI * 2);
        ctx.stroke();
        ctx.strokeStyle = 'rgba(200,180,130,0.45)';
        ctx.lineWidth = 1.5;
      }
    }
  }
  return canvasTexture(canvas);
};

const Ciphers = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const outer = useDisposable(() => createCipherFace(false), []);
  const inner = useDisposable(() => createCipherFace(true), []);
  const tablet = useDisposable(createTabletFace, []);
  const brass = useMetal('#9e8048', 0.35);
  const frame = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#3a2716', roughness: 0.7 }), []);
  const disc = useRef<THREE.Mesh>(null);
  // The inner disc is turned now and then to a new setting, as if someone were working a message.
  useFrame(({ clock }) => {
    if (disc.current) disc.current.rotation.y = Math.floor(clock.elapsedTime / 9) * 0.67;
  });
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={1.25}>
      {/* The disc: a brass ring of letters with a wooden one turning inside it */}
      <group position={[-0.55, 0, 0]}>
        <mesh position={[0, 0.02, 0]} castShadow receiveShadow>
          <cylinderGeometry args={[0.5, 0.5, 0.04, 40]} />
          <meshStandardMaterial attach="material-0" color="#7a6236" roughness={0.5} />
          <meshStandardMaterial attach="material-1" map={outer} roughness={0.5} metalness={0.4} />
          <meshStandardMaterial attach="material-2" color="#7a6236" roughness={0.5} />
        </mesh>
        <mesh ref={disc} position={[0, 0.05, 0]} castShadow>
          <cylinderGeometry args={[0.36, 0.36, 0.025, 40]} />
          <meshStandardMaterial attach="material-0" color="#4a321c" roughness={0.6} />
          <meshStandardMaterial attach="material-1" map={inner} roughness={0.6} />
          <meshStandardMaterial attach="material-2" color="#4a321c" roughness={0.6} />
        </mesh>
        <mesh position={[0, 0.075, 0]} material={brass}>
          <cylinderGeometry args={[0.04, 0.04, 0.03, 12]} />
        </mesh>
      </group>
      {/* The tablet: a wooden frame round a wax face scratched with a grid of letters */}
      <group position={[0.55, 0, 0.1]} rotation={[0, 0.25, 0]}>
        <mesh position={[0, 0.03, 0]} material={frame} castShadow receiveShadow>
          <boxGeometry args={[0.8, 0.06, 0.6]} />
        </mesh>
        <mesh position={[0, 0.061, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <planeGeometry args={[0.74, 0.55]} />
          <meshStandardMaterial map={tablet} roughness={0.7} />
        </mesh>
        {/* The stylus laid across it */}
        <mesh position={[0.05, 0.08, 0.2]} rotation={[0, 0.3, Math.PI / 2]}>
          <cylinderGeometry args={[0.012, 0.006, 0.5, 6]} />
          <primitive object={brass} attach="material" />
        </mesh>
      </group>
    </group>
  );
};

/* ---------- A deck of cards ---------- */

const CARD = { width: 0.36, depth: 0.52, thickness: 0.003 } as const;

/** A card's back: dark red with a lattice and a border. */
const createCardBack = () => {
  const W = 128;
  const H = 184;
  const { canvas, ctx } = makeCanvas(W, H);
  ctx.fillStyle = '#ece4d2';
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = '#6a1a18';
  ctx.fillRect(8, 8, W - 16, H - 16);
  ctx.strokeStyle = 'rgba(230,190,120,0.6)';
  ctx.lineWidth = 1.5;
  for (let k = -H; k < W + H; k += 12) {
    ctx.beginPath();
    ctx.moveTo(k, 8);
    ctx.lineTo(k + H, H - 8);
    ctx.moveTo(k + H, 8);
    ctx.lineTo(k, H - 8);
    ctx.stroke();
  }
  ctx.strokeStyle = '#d8b46a';
  ctx.lineWidth = 3;
  ctx.strokeRect(14, 14, W - 28, H - 28);
  return canvasTexture(canvas);
};

/** A card's face: its rank in the corners and a big pip in the middle, red or black. */
const createCardFace = (rank: string, suit: '♠' | '♥' | '♦' | '♣') => {
  const W = 128;
  const H = 184;
  const { canvas, ctx } = makeCanvas(W, H);
  ctx.fillStyle = '#efe7d4';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(80,60,30,0.4)';
  ctx.lineWidth = 2;
  ctx.strokeRect(4, 4, W - 8, H - 8);
  ctx.fillStyle = suit === '♥' || suit === '♦' ? '#a3201a' : '#151515';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = 'bold 26px Georgia, serif';
  ctx.fillText(rank, 18, 22);
  ctx.fillText(suit, 18, 46);
  ctx.save();
  ctx.translate(W - 18, H - 22);
  ctx.rotate(Math.PI);
  ctx.fillText(rank, 0, 0);
  ctx.fillText(suit, 0, -24);
  ctx.restore();
  ctx.font = `bold ${rank === 'Т' ? 84 : 64}px Georgia, serif`;
  ctx.fillText(suit, W / 2, H / 2 + 4);
  return canvasTexture(canvas);
};

/** Face-up cards spread from the deck: [x, z, yaw, rank, suit]; the ace of spades slipped half under the deck. */
const SPREAD: [number, number, number, string, '♠' | '♥' | '♦' | '♣'][] = [
  [0.45, 0.05, -0.35, '7', '♥'],
  [0.62, 0.1, -0.15, 'В', '♣'],
  [0.8, 0.14, 0.05, 'Д', '♦'],
  [-0.22, 0.28, 0.9, 'Т', '♠'],
];

const Card = ({ face, back }: { face: THREE.Texture | null; back: THREE.Texture }) => (
  <mesh rotation={[-Math.PI / 2, 0, 0]} castShadow receiveShadow>
    <boxGeometry args={[CARD.width, CARD.depth, CARD.thickness]} />
    <meshStandardMaterial attach="material-0" color="#e8e0cc" />
    <meshStandardMaterial attach="material-1" color="#e8e0cc" />
    <meshStandardMaterial attach="material-2" color="#e8e0cc" />
    <meshStandardMaterial attach="material-3" color="#e8e0cc" />
    <meshStandardMaterial attach="material-4" map={face ?? back} roughness={0.6} />
    <meshStandardMaterial attach="material-5" map={back} roughness={0.6} />
  </mesh>
);

const FaceCard = ({ rank, suit, back }: { rank: string; suit: '♠' | '♥' | '♦' | '♣'; back: THREE.Texture }) => {
  const face = useDisposable(() => createCardFace(rank, suit), [rank, suit]);
  return <Card face={face} back={back} />;
};

const CardDeck = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const back = useDisposable(createCardBack, []);
  const deck = useMemo(() => {
    const rand = mulberry32(36);
    return Array.from({ length: 18 }, () => ({ dx: (rand() - 0.5) * 0.015, dz: (rand() - 0.5) * 0.015, yaw: (rand() - 0.5) * 0.06 }));
  }, []);
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={1.35}>
      {/* The ace first, lowest, its corner showing from under the deck */}
      {SPREAD.map(([x, z, ry, rank, suit], i) => (
        <group key={i} position={[x, 0.002 + (i === 3 ? 0 : 0.004 + i * 0.004), z]} rotation={[0, ry, 0]}>
          <FaceCard rank={rank} suit={suit} back={back} />
        </group>
      ))}
      {deck.map((c, i) => (
        <group key={i} position={[c.dx, 0.006 + i * CARD.thickness, c.dz]} rotation={[0, c.yaw, 0]}>
          <Card face={null} back={back} />
        </group>
      ))}
      {/* One card face down, apart: the one being kept back */}
      <group position={[0.2, 0.004, -0.55]} rotation={[0, 0.5, 0]}>
        <Card face={null} back={back} />
      </group>
    </group>
  );
};

/* ---------- A cat asleep on a cushion beside the table ---------- */

/*
  Owner, 2026-12-26: a ginger tabby dozing on a cushion, made to read as a
  real cat (pose: see SleepingCat). It breathes, its head nods, and an ear
  flicks now and then. Cat units are metres-ish; the cat
  is scaled up to the table's scale where it is placed.
*/

/** Ginger tabby: rings of darker stripes across the body, the fur grained along it. */
const createTabbyTexture = () => {
  const W = 1024;
  const H = 256;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(99);
  ctx.fillStyle = '#94592a';
  ctx.fillRect(0, 0, W, H);
  // Fur grain: fine short strokes, lighter and darker.
  for (let i = 0; i < 9000; i++) {
    ctx.fillStyle = `rgba(${rand() < 0.5 ? '90,45,15' : '235,190,130'},${0.07 + rand() * 0.1})`;
    ctx.fillRect(rand() * W, rand() * H, 4 + rand() * 6, 1);
  }
  // Stripes round the body (across u), broken and wavering, fading toward the belly (v edges).
  let x = 10;
  while (x < W) {
    const w = 10 + rand() * 12;
    for (let y = 0; y < H; y += 4) {
      const belly = Math.abs(y / H - 0.5) * 2; // 0 on the back, 1 under the belly
      if (rand() < belly * 0.9) continue;
      ctx.fillStyle = `rgba(95,48,18,${(0.55 - belly * 0.4) * (0.7 + rand() * 0.3)})`;
      ctx.fillRect(x + Math.sin(y * 0.06 + x) * 6, y, w * (1 - belly * 0.5), 4);
    }
    x += w + 18 + rand() * 22;
  }
  // The belly paler.
  for (const [y0, y1] of [[0, H * 0.18], [H * 0.82, H]]) {
    const g = ctx.createLinearGradient(0, y0, 0, y1);
    g.addColorStop(y0 === 0 ? 0 : 1, 'rgba(225,195,150,0.55)');
    g.addColorStop(y0 === 0 ? 1 : 0, 'rgba(240,215,170,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, y0, W, y1 - y0);
  }
  return canvasTexture(canvas);
};

/** A soft square cushion, plumped in the middle and dented where the cat lies. */
const createCushionGeometry = () => {
  const g = new THREE.BoxGeometry(1.5, 0.3, 1.5, 12, 3, 12);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    const puff = (1 - (x / 0.75) ** 2) * (1 - (z / 0.75) ** 2);
    const sink = Math.max(0, 1 - Math.hypot(x, z) / 0.55) * 0.08;
    pos.setXYZ(i, x * (1 - 0.06 * Math.abs(y) * 3), y * (0.35 + puff * 0.9) - (y > 0 ? sink : 0), z * (1 - 0.06 * Math.abs(y) * 3));
  }
  g.computeVertexNormals();
  return g;
};

/** A tail lying along the cat's side, from the rump round to the front paws, tapering. */
const createCatTailGeometry = () => {
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.2, 0.06, 0.02),
    new THREE.Vector3(-0.19, 0.04, 0.11),
    new THREE.Vector3(-0.08, 0.03, 0.155),
    new THREE.Vector3(0.06, 0.03, 0.16),
    new THREE.Vector3(0.18, 0.03, 0.11),
  ]);
  const segments = 30;
  const radial = 10;
  const g = new THREE.TubeGeometry(curve, segments, 1, radial, false);
  const pos = g.attributes.position;
  for (let s = 0; s <= segments; s++) {
    const t = s / segments;
    const centre = curve.getPointAt(t);
    const r = 0.032 * (1 - t * 0.4);
    for (let k = 0; k <= radial; k++) {
      const i = s * (radial + 1) + k;
      const v = new THREE.Vector3().fromBufferAttribute(pos, i).sub(centre).multiplyScalar(r);
      pos.setXYZ(i, centre.x + v.x, Math.max(0.004, centre.y + v.y), centre.z + v.z);
    }
  }
  g.computeVertexNormals();
  return g;
};

/** A cat's ear: a thin three-sided pyramid, flat across the face (the cat looks along +x), pink inside. */
const Ear = ({ position, rotation, fur, inner, earRef }: {
  position: Spot;
  rotation: [number, number, number];
  fur: THREE.Material;
  inner: THREE.Material;
  earRef?: Ref<THREE.Group>;
}) => (
  <group ref={earRef} position={position} rotation={rotation}>
    <mesh position={[0, 0.03, 0]} scale={[0.45, 1, 1]} material={fur} castShadow>
      <coneGeometry args={[0.034, 0.065, 3]} />
    </mesh>
    <mesh position={[0.007, 0.027, 0]} scale={[0.25, 0.75, 0.7]} material={inner}>
      <coneGeometry args={[0.034, 0.065, 3]} />
    </mesh>
  </group>
);

const CAT_SCALE = 3.0;

/**
 * Owner, 2026-12-26: the curled pose did not read as a cat, so it lies as a
 * "loaf" instead — the pose a cat dozes in most: paws folded under, body a
 * rounded oval, head up and nodding forward, eyes shut, tail laid along its
 * side. It looks along its local +x.
 */
const SleepingCat = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const furTex = useDisposable(createTabbyTexture, []);
  const fur = useDisposable(() => new THREE.MeshStandardMaterial({ map: furTex, roughness: 1 }), [furTex]);
  const headFur = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#8e5528', roughness: 1 }), []);
  const cream = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#cdb08a', roughness: 1 }), []);
  const pink = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#c98c7c', roughness: 0.9 }), []);
  const nose = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#a8645e', roughness: 0.5 }), []);
  const dark = useDisposable(() => new THREE.MeshBasicMaterial({ color: '#24140a' }), []);
  const tail = useDisposable(createCatTailGeometry, []);
  const cushionGeo = useDisposable(createCushionGeometry, []);
  const cushion = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#4a1b1e', roughness: 0.9 }), []);
  const tassel = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#b08a3e', roughness: 0.8 }), []);
  const breath = useRef<THREE.Group>(null);
  const head = useRef<THREE.Group>(null);
  const ear = useRef<THREE.Group>(null);

  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    if (breath.current) breath.current.scale.set(1, 1 + Math.sin(t * 1.5) * 0.035, 1 + Math.sin(t * 1.5) * 0.02);
    // Dozing: the head sinks slowly and lifts again.
    if (head.current) head.current.rotation.z = -0.28 + Math.sin(t * 0.25) * 0.06;
    const k = t % 7.3;
    const twitch = k < 0.4 ? Math.sin((k / 0.4) * Math.PI * 2) * 0.5 : 0;
    if (ear.current) ear.current.rotation.x = 0.3 + twitch;
  });

  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <mesh geometry={cushionGeo} material={cushion} castShadow receiveShadow />
      {[[-0.72, -0.72], [0.72, -0.72], [-0.72, 0.72], [0.72, 0.72]].map(([x, z]) => (
        <mesh key={`${x}${z}`} position={[x * 1.02, 0, z * 1.02]} material={tassel}>
          <coneGeometry args={[0.04, 0.14, 6]} />
        </mesh>
      ))}
      <group position={[0, 0.1, 0]} scale={CAT_SCALE}>
        <group ref={breath}>
          {/* The loaf: one long oval, a rounder chest at the front, haunches swelling at the back */}
          <mesh position={[0, 0.095, 0]} scale={[0.2, 0.1, 0.125]} material={fur} castShadow receiveShadow>
            <sphereGeometry args={[1, 28, 18]} />
          </mesh>
          <mesh position={[0.12, 0.105, 0]} scale={[0.1, 0.1, 0.11]} material={fur} castShadow>
            <sphereGeometry args={[1, 20, 14]} />
          </mesh>
          {[-1, 1].map((s) => (
            <mesh key={s} position={[-0.11, 0.095, s * 0.06]} scale={[0.1, 0.09, 0.075]} material={fur} castShadow>
              <sphereGeometry args={[1, 16, 12]} />
            </mesh>
          ))}
          {/* Pale bib under the chin */}
          <mesh position={[0.19, 0.08, 0]} scale={[0.05, 0.07, 0.075]} material={cream}>
            <sphereGeometry args={[1, 14, 10]} />
          </mesh>
        </group>
        {/* Front paws just peeping out from under the chest */}
        {[-1, 1].map((s) => (
          <mesh key={s} position={[0.2, 0.018, s * 0.035]} scale={[0.04, 0.02, 0.026]} material={cream} castShadow>
            <sphereGeometry args={[1, 10, 8]} />
          </mesh>
        ))}
        <mesh geometry={tail} material={fur} castShadow />
        {/* The head, up on the shoulders and nodding forward */}
        <group ref={head} position={[0.2, 0.19, 0]}>
          <mesh scale={[0.08, 0.072, 0.085]} material={headFur} castShadow>
            <sphereGeometry args={[1, 22, 16]} />
          </mesh>
          {/* Cheeks, wider than the skull, and a short muzzle */}
          <mesh position={[0.025, -0.022, 0]} scale={[0.055, 0.045, 0.085]} material={headFur}>
            <sphereGeometry args={[1, 16, 12]} />
          </mesh>
          <mesh position={[0.065, -0.025, 0]} scale={[0.03, 0.028, 0.045]} material={cream}>
            <sphereGeometry args={[1, 14, 10]} />
          </mesh>
          <mesh position={[0.092, -0.012, 0]} scale={[0.008, 0.008, 0.012]} material={nose}>
            <sphereGeometry args={[1, 8, 6]} />
          </mesh>
          {/* Shut eyes: two dark slits slanting down toward the nose */}
          {[-1, 1].map((s) => (
            <mesh key={s} position={[0.074, 0.012, s * 0.034]} rotation={[s * 0.35, 0, 0]} material={dark}>
              <boxGeometry args={[0.004, 0.004, 0.028]} />
            </mesh>
          ))}
          {/* Forehead stripes */}
          {[-0.014, 0, 0.014].map((z) => (
            <mesh key={z} position={[0.04, 0.058, z]} rotation={[0, 0, -0.9]} scale={[0.022, 0.003, 0.004]} material={dark}>
              <sphereGeometry args={[1, 6, 4]} />
            </mesh>
          ))}
          <Ear position={[-0.005, 0.05, -0.045]} rotation={[-0.3, 0, 0.15]} fur={headFur} inner={pink} />
          <Ear earRef={ear} position={[-0.005, 0.05, 0.045]} rotation={[0.3, 0, 0.15]} fur={headFur} inner={pink} />
        </group>
      </group>
    </group>
  );
};

/* ---------- Two more flasks beside the poison ---------- */

/*
  Owner, 2026-12-26: two more flasks by the green poison, other sizes and
  shapes, in other acid colours. Each glass is turned from a profile; the
  liquid is the same profile drawn in a little and cut off at its fill line.
*/

interface VialKind {
  profile: [number, number][];
  /** How full, as a share of the glass's height. */
  fill: number;
  liquid: string;
  glow: string;
  stopper: string;
  scale: number;
}

const VIALS: Record<'yellow' | 'red', VialKind> = {
  // Tall and slender, a long neck: a sharp yellow.
  yellow: {
    profile: [[0, 0], [0.08, 0.005], [0.1, 0.04], [0.1, 0.42], [0.085, 0.5], [0.04, 0.56], [0.035, 0.78], [0.05, 0.8]],
    fill: 0.62,
    liquid: '#a89a0a',
    glow: '#f2e21a',
    stopper: '#3a2a1a',
    scale: 1.3,
  },
  // Squat and wide, a short neck sealed with wax: a deep acid red.
  red: {
    profile: [[0, 0], [0.18, 0.005], [0.27, 0.05], [0.29, 0.12], [0.25, 0.2], [0.12, 0.25], [0.07, 0.28], [0.07, 0.36], [0.085, 0.38]],
    fill: 0.6,
    liquid: '#7a0a10',
    glow: '#ff2a2a',
    stopper: '#5c0d0d',
    scale: 1.15,
  },
};

const AcidVial = ({ kind, position }: { kind: 'yellow' | 'red'; position: Spot }) => {
  const v = VIALS[kind];
  const height = v.profile[v.profile.length - 1][1];
  const glass = useMemo(() => v.profile.map(([r, h]) => new THREE.Vector2(r, h)), [v]);
  const inside = useMemo(() => {
    const line = height * v.fill;
    const pts = v.profile
      .filter(([, h]) => h <= line)
      .map(([r, h]) => new THREE.Vector2(Math.max(0, r * 0.88), Math.max(0.006, h)));
    // Close the surface at the fill line.
    const last = pts[pts.length - 1];
    pts.push(new THREE.Vector2(last.x, line), new THREE.Vector2(0, line));
    return pts;
  }, [v, height]);
  const liquid = useRef<THREE.MeshStandardMaterial>(null);
  useFrame(({ clock }) => {
    if (liquid.current) liquid.current.emissiveIntensity = 0.75 + Math.sin(clock.elapsedTime * (kind === 'red' ? 1.1 : 2.3)) * 0.2;
  });
  return (
    <group position={position} scale={v.scale}>
      <mesh castShadow>
        <latheGeometry args={[glass, 24]} />
        <meshStandardMaterial color="#f0f0e8" roughness={0.06} metalness={0.1} transparent opacity={0.28} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      <mesh>
        <latheGeometry args={[inside, 24]} />
        <meshStandardMaterial ref={liquid} color={v.liquid} emissive={v.glow} emissiveIntensity={0.75} roughness={0.2} transparent opacity={0.88} />
      </mesh>
      <mesh position={[0, height + 0.03, 0]}>
        <cylinderGeometry args={[v.profile[v.profile.length - 1][0] * 0.9, v.profile[v.profile.length - 1][0] * 0.8, 0.08, 12]} />
        <meshStandardMaterial color={v.stopper} roughness={0.8} />
      </mesh>
      <pointLight position={[0, height * 0.3, 0]} color={v.glow} intensity={0.9} distance={1.8} decay={2} />
    </group>
  );
};

/* ---------- All together ---------- */

const RogueDressing = () => (
  <>
    <TableWear kind="rogue" />
    <AcidVial kind="yellow" position={[2.75, 0, -7.55]} />
    <AcidVial kind="red" position={[3.85, 0, -6.8]} />
    <StuckDagger position={[-1.6, 0, -6.1]} yaw={0.5} lean={0.3} scale={2.3} />
    {/* Along the table's left edge, true to size beside the book (about 70 cm), mouth to the back */}
    <Quiver position={[-8.85, 0, -0.6]} yaw={1.57} scale={5.0} />
    <Ciphers position={[5.9, 0, 3.75]} yaw={-0.2} />
    <CardDeck position={[-7.3, 0, 3.4]} yaw={0.4} />
    {/* On a cushion on an old crate past the table's far left corner */}
    <mesh position={[-11.3, -2.45, -8.0]} rotation={[0, 0.6, 0]} castShadow receiveShadow>
      <boxGeometry args={[2.2, 1.5, 2.2]} />
      <meshStandardMaterial color="#3a2a1c" roughness={0.9} />
    </mesh>
    {/* Turned so its tucked-in face is toward the reader */}
    <SleepingCat position={[-11.3, -1.55, -8.0]} yaw={-0.55} />
  </>
);

export default RogueDressing;
