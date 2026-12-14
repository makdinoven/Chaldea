import { Link } from 'react-router-dom';
import type { AdminSection } from './adminSections';
import type { AdminView } from './adminPrefs';
import type { CounterState } from './useAdminCounters';

/**
 * The one dark surface of a section, shared by the tile and the list row so both views look the same
 * (the pre-FEAT-232 tile classes), with a visible hover and keyboard-focus state on top of it.
 */
const CARD_SURFACE = 'bg-black/50 backdrop-blur-md hover:bg-white/10 focus-visible:bg-white/10 '
  + 'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-gold/60 transition-colors duration-200 ease-site';

interface CounterBadgeProps {
  counter?: CounterState;
}

/** A red number when something waits; a small «!» with a tooltip when the counter failed to load. */
export const CounterBadge = ({ counter }: CounterBadgeProps) => {
  if (!counter) return null;
  if (counter.error) {
    return (
      <span
        className="inline-flex items-center justify-center w-5 h-5 shrink-0 rounded-full border border-site-red/60 text-site-red text-xs font-bold cursor-help"
        title={counter.error}
        aria-label={counter.error}
      >
        !
      </span>
    );
  }
  if (!counter.value) return null;
  return (
    <span
      className="bg-site-red text-white text-xs font-medium px-1.5 py-0.5 rounded-full min-w-[20px] text-center shrink-0"
      title={counter.hint}
    >
      {counter.value}
    </span>
  );
};

interface FavoriteButtonProps {
  label: string;
  isFavorite: boolean;
  onToggle: () => void;
  className: string;
}

const FavoriteButton = ({ label, isFavorite, onToggle, className }: FavoriteButtonProps) => (
  <button
    type="button"
    onClick={onToggle}
    aria-pressed={isFavorite}
    aria-label={isFavorite ? `Убрать «${label}» из избранного` : `Добавить «${label}» в избранное`}
    title={isFavorite ? 'Убрать из избранного' : 'В избранное'}
    className={`${className} w-9 h-9 flex items-center justify-center rounded-full text-lg leading-none transition-colors duration-200 ease-site hover:bg-white/10 ${
      isFavorite ? 'text-gold' : 'text-white/30 hover:text-gold'
    }`}
  >
    {isFavorite ? '★' : '☆'}
  </button>
);

interface AdminSectionCardProps {
  section: AdminSection;
  view: AdminView;
  counter?: CounterState;
  isFavorite: boolean;
  onToggleFavorite: (id: string) => void;
  /** Highlighted by the search's arrow keys */
  active?: boolean;
  domId?: string;
}

const AdminSectionCard = ({
  section, view, counter, isFavorite, onToggleFavorite, active = false, domId,
}: AdminSectionCardProps) => {
  const activeClass = active ? 'bg-white/10 ring-1 ring-gold/60' : '';
  const toggle = () => onToggleFavorite(section.id);

  if (view === 'list') {
    return (
      <div className="relative" id={domId}>
        <Link
          to={section.route}
          title={section.description}
          className={`flex items-center gap-3 min-h-[44px] rounded-card pl-3 pr-12 py-2 ${CARD_SURFACE} ${activeClass}`}
        >
          <span className="text-lg leading-none shrink-0" aria-hidden="true">{section.icon}</span>
          <span className="text-white text-sm font-medium uppercase tracking-[0.06em] truncate">{section.label}</span>
          <CounterBadge counter={counter} />
          <span className="hidden md:block flex-1 min-w-0 truncate text-white/40 text-xs">{section.description}</span>
        </Link>
        <FavoriteButton
          label={section.label}
          isFavorite={isFavorite}
          onToggle={toggle}
          className="absolute right-1 top-1/2 -translate-y-1/2"
        />
      </div>
    );
  }

  return (
    <div className="relative h-full" id={domId}>
      <Link
        to={section.route}
        className={`block h-full rounded-card p-4 pr-12 sm:p-6 sm:pr-14 ${CARD_SURFACE} ${activeClass}`}
      >
        <div className="flex items-center gap-2 mb-2 min-w-0">
          <span className="text-xl leading-none shrink-0" aria-hidden="true">{section.icon}</span>
          <h3 className="text-white text-base sm:text-lg font-semibold uppercase tracking-[0.06em] break-words min-w-0">
            {section.label}
          </h3>
          <CounterBadge counter={counter} />
        </div>
        <p className="text-white/60 text-sm">{section.description}</p>
      </Link>
      <FavoriteButton
        label={section.label}
        isFavorite={isFavorite}
        onToggle={toggle}
        className="absolute top-2 right-2 sm:top-3 sm:right-3"
      />
    </div>
  );
};

export default AdminSectionCard;
