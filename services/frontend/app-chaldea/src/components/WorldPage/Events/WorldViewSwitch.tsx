import { Globe, ScrollText, type LucideIcon } from 'lucide-react';

export type WorldView = 'map' | 'events';

/** The `?tab=` value of the events view: /world?tab=events */
export const WORLD_EVENTS_TAB = 'events';

const VIEWS: readonly { key: WorldView; label: string; icon: LucideIcon }[] = [
  { key: 'map', label: 'Карта мира', icon: Globe },
  { key: 'events', label: 'События мира', icon: ScrollText },
];

interface WorldViewSwitchProps {
  value: WorldView;
  onChange: (next: WorldView) => void;
}

/** FEAT-262: «Карта мира» / «События мира» — the same chip-outline segmented switch as the home hero */
const WorldViewSwitch = ({ value, onChange }: WorldViewSwitchProps) => (
  <div role="tablist" aria-label="Игровой мир" className="flex w-fit max-w-full gap-1 overflow-x-auto rounded-full border border-gold/15 bg-black/30 p-1">
    {VIEWS.map(({ key, label, icon: Icon }) => (
      <button
        key={key}
        type="button"
        role="tab"
        aria-selected={value === key}
        onClick={() => onChange(key)}
        className={`chip-outline flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1.5 text-[10px] font-medium uppercase tracking-[0.08em] min-[400px]:text-[11px] sm:px-4 sm:tracking-[0.1em] ${
          value === key ? 'chip-outline-active' : '!border-transparent !bg-transparent'
        }`}
      >
        <Icon size={13} strokeWidth={1.7} className="hidden min-[400px]:block" />
        {label}
      </button>
    ))}
  </div>
);

export default WorldViewSwitch;
