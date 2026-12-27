import { useEffect, useRef, useState } from 'react';

/*
  A page of a book, drawn on a canvas and shown flat (FEAT-270, the 2D skill
  tree): the same ink pages the 3D books lay on their paper — a node's page, a
  skill's card, its perks — with their controls working by the same regions.
  The canvas keeps the book's own pixel size and is scaled by CSS to its box.
*/

export interface InkRegionLike<A> {
  action: A;
  x: number;
  y: number;
  w: number;
  h: number;
}

interface InkCanvasProps<A> {
  width: number;
  height: number;
  /** Lays the paper and writes the page; returns where each control ended up. */
  draw: (ctx: CanvasRenderingContext2D, hovered: string | null) => InkRegionLike<A>[];
  /** Stable key of an action, as the page's own drawing uses for hover. */
  actionKey: (action: A) => string;
  onAction: (action: A) => void;
  /** Bumped to ask for a redraw when something outside `draw` changed (a picture loaded). */
  version?: number;
  className?: string;
  label: string;
}

const InkCanvas = <A,>({ width, height, draw, actionKey, onAction, version = 0, className = '', label }: InkCanvasProps<A>) => {
  const canvas = useRef<HTMLCanvasElement>(null);
  const regions = useRef<InkRegionLike<A>[]>([]);
  const [hovered, setHovered] = useState<string | null>(null);

  useEffect(() => {
    const ctx = canvas.current?.getContext('2d');
    if (!ctx) return;
    ctx.clearRect(0, 0, width, height);
    regions.current = draw(ctx, hovered);
  }, [draw, hovered, version, width, height]);

  /** The control under a pointer event, in the page's own pixels. */
  const regionOf = (e: React.PointerEvent<HTMLCanvasElement> | React.MouseEvent<HTMLCanvasElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * width;
    const y = ((e.clientY - box.top) / box.height) * height;
    return regions.current.find((r) => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h) ?? null;
  };

  return (
    <canvas
      ref={canvas}
      width={width}
      height={height}
      role="img"
      aria-label={label}
      className={`block w-full h-auto select-none ${hovered ? 'cursor-pointer' : ''} ${className}`}
      onPointerMove={(e) => {
        if (e.pointerType !== 'mouse') return;
        const hit = regionOf(e);
        const key = hit ? actionKey(hit.action) : null;
        setHovered((prev) => (prev === key ? prev : key));
      }}
      onPointerLeave={() => setHovered(null)}
      onClick={(e) => {
        const hit = regionOf(e);
        if (hit) onAction(hit.action);
      }}
    />
  );
};

export default InkCanvas;
