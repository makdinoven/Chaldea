import { Link } from 'react-router-dom';
import { Banknote, User } from 'lucide-react';
import { useAppSelector } from '../../../redux/store';
import useCurrency from '../../../hooks/useCurrency';
import RunicRing from './RunicRing';
import LocationCard from './LocationCard';
import { raceClassLine } from './currentPlace';

/** FEAT-262 (B, left): the wanderer's portrait in a gold runic ring, their marks, and the «Ты сейчас в» card */
const WandererPortrait = () => {
  const character = useAppSelector((state) => state.user.character);
  const { format } = useCurrency();

  if (!character) return null;

  const subtitle = raceClassLine(character);
  const balance = typeof character.currency_balance === 'number' ? character.currency_balance : null;

  return (
    <div className="flex flex-col items-center text-center">
      <div className="relative h-[220px] w-[220px] sm:h-[264px] sm:w-[264px]">
        <RunicRing />
        {/* soft halo behind the portrait */}
        <span className="absolute inset-[14%] rounded-full bg-gold/10 blur-xl" aria-hidden />
        <div className="gold-outline absolute inset-[15%] rounded-full shadow-[0_0_24px_rgb(var(--gold)/0.18)]">
          <div className="h-full w-full overflow-hidden rounded-full bg-black/50">
            {character.avatar ? (
              <img src={character.avatar} alt={character.name} className="h-full w-full object-cover" />
            ) : (
              <div className="flex h-full w-full items-center justify-center text-white/25">
                <User size={48} strokeWidth={1} />
              </div>
            )}
          </div>
        </div>
        {typeof character.level === 'number' && (
          <span className="absolute bottom-[6%] left-1/2 z-10 -translate-x-1/2 whitespace-nowrap rounded-full border border-gold/50 bg-[rgba(14,15,21,0.92)] px-3 py-0.5 text-[11px] font-medium uppercase tracking-[0.12em] text-gold-light">
            {character.level} ур.
          </span>
        )}
      </div>

      <h2 className="gold-text mt-3 max-w-full break-words text-2xl font-medium uppercase leading-tight tracking-[0.04em] sm:text-[26px]">
        {character.name}
      </h2>
      {subtitle && <p className="mt-0.5 text-xs text-white/50">{subtitle}</p>}

      {balance !== null && (
        <span className="mt-2 flex items-center gap-1.5 rounded-full border border-gold/20 bg-black/30 px-3 py-1 text-xs text-white/85">
          <Banknote size={13} className="shrink-0 text-gold" strokeWidth={1.6} />
          {format(balance)}
        </span>
      )}

      <div className="mt-4 flex w-full flex-col items-center gap-2">
        <LocationCard />
        <Link to="/selectCharacter?return=/home" className="text-[11px] text-white/40 transition-colors duration-200 ease-site hover:text-site-blue">
          Сменить персонажа
        </Link>
      </div>
    </div>
  );
};

export default WandererPortrait;
