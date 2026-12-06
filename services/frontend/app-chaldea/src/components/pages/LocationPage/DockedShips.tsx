import { useState } from 'react';
import OwnedShipModal from './OwnedShipModal/OwnedShipModal';

interface DockedShipsProps {
  /** FEAT-217: `is_owned` — a player's ship (its card opens from the chip). */
  ships: { id: number; name: string; is_owned?: boolean }[];
  /** FEAT-214: a storm over the port's sea zone — departures are postponed. */
  seaUnrest?: boolean;
  /** FEAT-217: the character stands in this port — the card of a player's ship can be opened. */
  characterHere?: boolean;
}

/**
 * FEAT-213 — «У причала: «X»» in a port: every ship standing here, for everyone. The way aboard is the Captain
 * (among the NPCs of the location); the passage to the deck appears only for a pass holder.
 * FEAT-214 — «В море неспокойно» while a storm covers the port's sea zone.
 * FEAT-217 — a player's ship is a button (for a character in the port): its card with a ticket / the crew.
 */
const DockedShips = ({ ships, seaUnrest = false, characterHere = false }: DockedShipsProps) => {
  const [openShip, setOpenShip] = useState<{ id: number; name: string } | null>(null);
  if (ships.length === 0 && !seaUnrest) return null;
  const hasOwned = ships.some((s) => s.is_owned);
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-card bg-site-bg backdrop-blur-sm border border-white/10 px-3 sm:px-4 py-2.5 min-w-0">
      {ships.length > 0 && (
        <>
          <span className="text-white/60 text-xs sm:text-sm shrink-0 flex items-center gap-1.5">
            <span aria-hidden>⚓</span>У причала:
          </span>
          {ships.map((s) =>
            s.is_owned && characterHere ? (
              <button
                key={s.id}
                type="button"
                className="px-2.5 py-0.5 rounded-full border border-site-blue/50 bg-site-blue/[0.08] text-site-blue text-xs sm:text-sm break-words max-w-full hover:border-site-blue hover:bg-site-blue/15 transition-colors duration-200 ease-site"
                title="Корабль игрока — билеты и команда"
                onClick={() => setOpenShip({ id: s.id, name: s.name })}
              >
                <span aria-hidden>⛵ </span>«{s.name}»
              </button>
            ) : (
              <span
                key={s.id}
                className={`px-2.5 py-0.5 rounded-full border text-xs sm:text-sm break-words max-w-full ${
                  s.is_owned
                    ? 'border-site-blue/40 bg-site-blue/[0.06] text-site-blue'
                    : 'border-gold/40 bg-gold/[0.06] text-gold'
                }`}
              >
                {s.is_owned && <span aria-hidden>⛵ </span>}«{s.name}»
              </span>
            ),
          )}
          <span className="text-white/40 text-xs basis-full sm:basis-auto">
            {hasOwned
              ? 'На корабли НПС пускает капитан, на корабли игроков — их владелец: нажмите на название.'
              : 'На борт пускает капитан — поговорите с ним.'}
          </span>
        </>
      )}
      {seaUnrest && (
        <span className="basis-full text-site-blue text-xs sm:text-sm break-words">
          <span aria-hidden>⛈️ </span>В море неспокойно — над морем шторм, корабли могут задержать отплытие.
        </span>
      )}
      {openShip && <OwnedShipModal shipId={openShip.id} shipName={openShip.name} onClose={() => setOpenShip(null)} />}
    </div>
  );
};

export default DockedShips;
