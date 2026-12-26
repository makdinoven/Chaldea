import * as THREE from 'three';
import type { CharacterPerk } from '../../../types/perks';

/*
  Where the perks lie on the celestial sphere (FEAT-269). Each category is a
  constellation in its own fifth of the sky, 72° of longitude round the pole;
  its perks are spread through that sector on a sunflower spiral, in their
  sort order, so they sit evenly and never on top of one another. Each
  constellation's figure is the shortest tree joining its stars: a line is
  drawn faint between any two, and in gold where both are open — the figure
  fills in as the player opens its perks.
*/

export const SKY_CATEGORIES = ['combat', 'trade', 'exploration', 'progression', 'usage'] as const;

/** Each constellation's colour and its name as engraved on the globe. */
export const SKY_CATEGORY: Record<string, { name: string; colour: string }> = {
  combat: { name: 'Бой', colour: '#e8705c' },
  trade: { name: 'Торговля', colour: '#ecc860' },
  exploration: { name: 'Исследование', colour: '#78b8d8' },
  progression: { name: 'Прогрессия', colour: '#98c858' },
  usage: { name: 'Использование', colour: '#c888d8' },
};
const OTHER = { name: 'Прочее', colour: '#c8c0b0' };
export const categoryOf = (category: string) => SKY_CATEGORY[category] ?? OTHER;

/** How far from the sector's middle, and from the equator, a constellation spreads, degrees. */
const SPREAD = { lon: 28, lat: 50 } as const;
/** The labels ride high in each sector, above the stars. */
export const LABEL_LATITUDE = 57;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

/** Longitude of a category's middle, degrees; unknown categories share a sixth place after the five. */
export const sectorLongitude = (category: string) => {
  const i = SKY_CATEGORIES.indexOf(category as (typeof SKY_CATEGORIES)[number]);
  return (i < 0 ? SKY_CATEGORIES.length : i) * 72;
};

/** A point on the unit sphere from longitude and latitude in degrees; +y is the pole. */
export const skyDirection = (lonDeg: number, latDeg: number) => {
  const lon = THREE.MathUtils.degToRad(lonDeg);
  const lat = THREE.MathUtils.degToRad(latDeg);
  return new THREE.Vector3(Math.cos(lat) * Math.sin(lon), Math.sin(lat), Math.cos(lat) * Math.cos(lon));
};

export interface SkyStar {
  perk: CharacterPerk;
  /** Unit vector from the globe's centre. */
  dir: THREE.Vector3;
  colour: string;
}

export interface SkyEdge {
  a: number;
  b: number;
  /** Both ends open: drawn in gold. */
  lit: boolean;
}

export interface SkyChart {
  stars: SkyStar[];
  edges: SkyEdge[];
}

/** The shortest tree joining a constellation's stars (Prim's, there are a few dozen at most). */
const spanningTree = (indices: number[], stars: SkyStar[]): [number, number][] => {
  if (indices.length < 2) return [];
  const inTree = new Set([indices[0]]);
  const edges: [number, number][] = [];
  while (inTree.size < indices.length) {
    let best: [number, number] | null = null;
    let bestAngle = Infinity;
    for (const a of inTree) {
      for (const b of indices) {
        if (inTree.has(b)) continue;
        const angle = stars[a].dir.angleTo(stars[b].dir);
        if (angle < bestAngle) {
          bestAngle = angle;
          best = [a, b];
        }
      }
    }
    if (!best) break;
    inTree.add(best[1]);
    edges.push(best);
  }
  return edges;
};

export const buildSkyChart = (perks: CharacterPerk[]): SkyChart => {
  const byCategory = new Map<string, CharacterPerk[]>();
  for (const perk of perks) {
    const list = byCategory.get(perk.category) ?? [];
    list.push(perk);
    byCategory.set(perk.category, list);
  }
  const stars: SkyStar[] = [];
  const edges: SkyEdge[] = [];
  for (const [category, list] of byCategory) {
    const sorted = [...list].sort((p, q) => p.sort_order - q.sort_order || p.id - q.id);
    const centre = sectorLongitude(category);
    const first = stars.length;
    sorted.forEach((perk, k) => {
      // Sunflower: even spacing within an ellipse round the sector's middle.
      const r = Math.sqrt((k + 0.5) / sorted.length);
      const a = k * GOLDEN_ANGLE;
      stars.push({
        perk,
        dir: skyDirection(centre + r * Math.cos(a) * SPREAD.lon, r * Math.sin(a) * SPREAD.lat),
        colour: categoryOf(category).colour,
      });
    });
    const indices = sorted.map((_, k) => first + k);
    for (const [a, b] of spanningTree(indices, stars)) {
      edges.push({ a, b, lit: stars[a].perk.is_unlocked && stars[b].perk.is_unlocked });
    }
  }
  return { stars, edges };
};
