/* FEAT-231: small building blocks shared by the «Квесты краёв» page */

export const CHIP_BTN = 'chip-outline rounded-full px-3 sm:px-4 py-1.5 sm:py-2 text-xs font-medium';
export const LABEL = 'text-white/50 text-[11px] font-medium uppercase tracking-[0.06em]';

export const Spinner = () => (
  <div className="flex items-center justify-center py-8">
    <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
  </div>
);

export const ErrorLine = ({ message, onRetry }: { message: string; onRetry: () => void }) => (
  <div className="flex flex-col items-center gap-2 py-6 text-center">
    <span className="text-site-red text-sm">{message}</span>
    <button type="button" onClick={onRetry} className="text-site-blue hover:text-white text-sm transition-colors">
      Повторить
    </button>
  </div>
);

/** A small rounded counter (red = needs a look) */
export const CountPill = ({ value, title }: { value: number; title?: string }) =>
  value > 0 ? (
    <span
      title={title}
      className="bg-site-red text-white text-[10px] font-medium px-1.5 py-0.5 rounded-full min-w-[18px] text-center leading-none"
    >
      {value}
    </span>
  ) : null;
