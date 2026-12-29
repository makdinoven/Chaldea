/** The class/subclass lock marking shared by the inventory, the shop and the item cards. */

export const FORBIDDEN_SHORT_TEXT = 'Не для вашего класса/подкласса';
export const FORBIDDEN_CARD_TEXT = 'Ваш класс/подкласс не может это надеть';

/** Grayscale + fade for the icon cell of an item the character cannot wear */
export const FORBIDDEN_CELL_CLASSES = 'opacity-40 grayscale';

/** Lock badge in the bottom-left corner of an item cell (the cell must be `relative`) */
export const ForbiddenLockBadge = () => (
  <span
    className="absolute -bottom-1 -left-1 z-10 w-[20px] h-[20px] flex items-center justify-center bg-site-bg rounded-full border border-white/30 pointer-events-none"
    aria-label="Недоступно для вашего класса/подкласса"
  >
    <svg
      className="w-3 h-3 text-white/70"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <rect x="5" y="11" width="14" height="10" rx="2" />
      <path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </svg>
  </span>
);

/** The clear line on an item card */
export const ForbiddenCardNote = () => (
  <p role="note" className="mb-4 px-3 py-2 rounded-card border border-site-red/30 bg-site-red/10 text-site-red text-sm text-center">
    {FORBIDDEN_CARD_TEXT}
  </p>
);
