import { useEffect, useRef, useState } from 'react';

/**
 * FEAT-265 — live countdown to the next Kyiv midnight reset.
 * `seconds` comes from the server (no reliance on the client clock's time zone);
 * `onReset` fires once when it reaches zero (e.g. to reload the status).
 */
export const useResetCountdown = (seconds: number | null | undefined, onReset?: () => void) => {
  const [left, setLeft] = useState<number>(seconds ?? 0);
  const onResetRef = useRef(onReset);
  onResetRef.current = onReset;

  useEffect(() => {
    if (seconds == null) return undefined;
    const deadline = Date.now() + seconds * 1000;
    let fired = false;
    const tick = () => {
      const rest = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      setLeft(rest);
      if (rest === 0 && !fired) {
        fired = true;
        // a small delay so the server is surely past midnight
        window.setTimeout(() => onResetRef.current?.(), 1500);
      }
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [seconds]);

  return left;
};

export const formatCountdown = (total: number): string => {
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(h)}:${pad(m)}:${pad(s)}`;
};
