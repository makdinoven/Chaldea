import { useEffect, useState, type ReactNode } from 'react';

/** Width at which the map markers and labels are designed to look right. */
const MAP_DESIGN_WIDTH = 760;
const MD_QUERY = '(min-width: 768px)';

interface ScaledMapProps {
  children: ReactNode;
  /** md+: also shrink the map so it fits the box height (the box must have a definite height). */
  fitHeight?: boolean;
}

/**
 * Scales an interactive map as one picture.
 *
 * The region map is width-driven: its <img> stretches to 100% while markers and labels keep a fixed
 * pixel size, so on a narrow box the markers swallow the whole map. Here the map is laid out at least
 * MAP_DESIGN_WIDTH wide and the whole thing (picture + markers) is shrunk with a CSS transform to the
 * available width. Wider boxes render 1:1 at their own width, exactly as before.
 */
const ScaledMap = ({ children, fitHeight = false }: ScaledMapProps) => {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [inner, setInner] = useState<HTMLDivElement | null>(null);
  const [layout, setLayout] = useState<{ width: number; scale: number; height: number } | null>(null);

  useEffect(() => {
    if (!box || !inner) return;
    const measure = () => {
      const avail = box.clientWidth;
      if (avail <= 0) return;
      const width = Math.max(avail, MAP_DESIGN_WIDTH);
      // the inner block is laid out at `width`; its untransformed height is what we scale
      inner.style.width = `${width}px`;
      const naturalHeight = inner.offsetHeight;
      let scale = avail / width;
      if (fitHeight && window.matchMedia(MD_QUERY).matches && box.clientHeight > 0 && naturalHeight > 0) {
        scale = Math.min(scale, box.clientHeight / naturalHeight);
      }
      setLayout((prev) =>
        prev && prev.width === width && Math.abs(prev.scale - scale) < 0.001 && prev.height === naturalHeight
          ? prev
          : { width, scale, height: naturalHeight },
      );
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(box);
    ro.observe(inner);
    window.addEventListener('resize', measure);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [box, inner, fitHeight]);

  const scale = layout?.scale ?? 1;
  return (
    <div ref={setBox} className={`w-full ${fitHeight ? 'md:h-full md:min-h-0 md:overflow-hidden' : ''}`}>
      <div
        className="relative mx-auto"
        style={layout ? { width: layout.width * scale, height: layout.height * scale } : undefined}
      >
        <div
          ref={setInner}
          className={layout ? 'absolute left-0 top-0' : ''}
          style={{ transform: scale !== 1 ? `scale(${scale})` : undefined, transformOrigin: 'top left' }}
        >
          {children}
        </div>
      </div>
    </div>
  );
};

export default ScaledMap;
