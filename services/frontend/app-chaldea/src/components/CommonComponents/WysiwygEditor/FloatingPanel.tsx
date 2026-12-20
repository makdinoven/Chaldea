import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import useMediaQuery from '../../../hooks/useMediaQuery';

/*
  A toolbar popover that can never leave the screen (FEAT-254).

  Rendered in a portal on <body> with `position: fixed`, so neither the editor
  box nor a scrolling modal can clip it. It opens under its anchor, flips above
  when there is more room there, is shifted sideways to stay 8px from the
  edges and gets a max-height (with its own scroll) when the screen is short.
  It follows the anchor on scroll/resize.

  `sheetOnMobile`: below 640px the panel becomes a full-width bottom sheet.
*/

const EDGE_PX = 8;
const GAP_PX = 6;

interface Rect {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

interface FloatingPanelProps {
  /** Element the panel hangs from. */
  anchorRef?: RefObject<HTMLElement | null>;
  /** Or a fixed screen rect (e.g. a bubble-menu button that is about to hide). */
  anchorRect?: Rect | null;
  onClose: () => void;
  children: ReactNode;
  /** Tailwind width classes for the desktop panel. */
  widthClass?: string;
  sheetOnMobile?: boolean;
  /** Accessible name of the dialog. */
  label: string;
}

interface Position {
  top: number;
  left: number;
  maxHeight: number;
  maxWidth: number;
}

const FloatingPanel = ({
  anchorRef,
  anchorRect,
  onClose,
  children,
  widthClass = 'w-[min(280px,calc(100vw-16px))]',
  sheetOnMobile = false,
  label,
}: FloatingPanelProps) => {
  const isNarrow = useMediaQuery('(max-width: 639px)');
  const asSheet = sheetOnMobile && isNarrow;
  const panelRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<Position | null>(null);

  // Keep the latest onClose without re-subscribing listeners on every render.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useLayoutEffect(() => {
    if (asSheet) return;
    const place = () => {
      const panel = panelRef.current;
      const rect: Rect | null | undefined = anchorRef?.current?.getBoundingClientRect() ?? anchorRect;
      if (!panel || !rect) return;
      // clientWidth/Height exclude a classic (non-overlay) scrollbar.
      const vw = document.documentElement.clientWidth || window.innerWidth;
      const vh = document.documentElement.clientHeight || window.innerHeight;
      const width = Math.min(panel.offsetWidth, vw - 2 * EDGE_PX);
      const naturalHeight = panel.scrollHeight;

      const below = vh - rect.bottom - GAP_PX - EDGE_PX;
      const above = rect.top - GAP_PX - EDGE_PX;
      const openUp = naturalHeight > below && above > below;
      const maxHeight = Math.max(120, openUp ? above : below);
      const height = Math.min(naturalHeight, maxHeight);

      let top = openUp ? rect.top - GAP_PX - height : rect.bottom + GAP_PX;
      top = Math.max(EDGE_PX, Math.min(top, vh - EDGE_PX - height));
      const left = Math.max(EDGE_PX, Math.min(rect.left, vw - EDGE_PX - width));
      const maxWidth = vw - 2 * EDGE_PX;
      setPos((prev) =>
        prev &&
        prev.top === top &&
        prev.left === left &&
        prev.maxHeight === maxHeight &&
        prev.maxWidth === maxWidth
          ? prev
          : { top, left, maxHeight, maxWidth },
      );
    };
    place();
    // Content can grow (search results) — re-place when the panel resizes.
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(place) : null;
    if (observer && panelRef.current) observer.observe(panelRef.current);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [asSheet, anchorRef, anchorRect]);

  useEffect(() => {
    const away = (e: PointerEvent) => {
      const target = e.target as Node;
      if (panelRef.current?.contains(target)) return;
      // The anchor's own click toggles the panel; do not close-then-reopen.
      if (anchorRef?.current?.contains(target)) return;
      onCloseRef.current();
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [anchorRef]);

  if (asSheet) {
    return createPortal(
      <div className="fixed inset-0 z-[1000] flex items-end bg-black/50" role="presentation">
        <div
          ref={panelRef}
          role="dialog"
          aria-label={label}
          className="w-full max-h-[85dvh] overflow-y-auto gold-scrollbar rounded-t-card border-t border-white/10 bg-[rgba(14,15,21,0.98)] px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-dropdown"
        >
          <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-white/20" aria-hidden="true" />
          {children}
        </div>
      </div>,
      document.body,
    );
  }

  return createPortal(
    <div
      ref={panelRef}
      role="dialog"
      aria-label={label}
      className={`dropdown-menu fixed z-[1000] !p-3 border border-white/10 overflow-y-auto gold-scrollbar ${widthClass}`}
      style={{
        top: pos?.top ?? -9999,
        left: pos?.left ?? -9999,
        maxHeight: pos?.maxHeight,
        maxWidth: pos?.maxWidth,
        visibility: pos ? 'visible' : 'hidden',
      }}
    >
      {children}
    </div>,
    document.body,
  );
};

export default FloatingPanel;
