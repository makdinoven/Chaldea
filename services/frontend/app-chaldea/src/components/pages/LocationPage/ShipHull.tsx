interface ShipHullProps {
  hull: number;
  hullMax: number;
  /** Hide the «Корпус» caption (inside a labelled row). */
  compact?: boolean;
}

/** Share of the hull below which the bar turns red (danger of sinking). */
const HULL_DANGER_SHARE = 0.3;
/** Share below which the bar turns gold (worth a repair). */
const HULL_WORN_SHARE = 0.7;

/** FEAT-217 — the ship's hull as a bar with «N / M». Zero hull = the ship sinks. */
const ShipHull = ({ hull, hullMax, compact = false }: ShipHullProps) => {
  if (hullMax <= 0) return null;
  const share = Math.max(0, Math.min(1, hull / hullMax));
  const fill = share < HULL_DANGER_SHARE ? 'bg-site-red' : share < HULL_WORN_SHARE ? 'bg-gold' : 'bg-stat-energy';
  return (
    <div className="flex items-center gap-2 min-w-0 text-xs">
      {!compact && <span className="text-white/60 shrink-0">Корпус:</span>}
      <div
        className="relative h-1.5 flex-1 min-w-[60px] max-w-[180px] rounded-full bg-white/10 overflow-hidden"
        role="meter"
        aria-label="Прочность корпуса"
        aria-valuemin={0}
        aria-valuemax={hullMax}
        aria-valuenow={hull}
      >
        <div className={`absolute inset-y-0 left-0 rounded-full ${fill}`} style={{ width: `${share * 100}%` }} />
      </div>
      <span className="text-white/80 tabular-nums shrink-0">
        {hull} / {hullMax}
      </span>
    </div>
  );
};

export default ShipHull;
