// FEAT-269 — shared profile-tab primitive: a two-or-more-way pill switch
// between views of one tab («Навыки / Перки», «Крафт / Сбор»).

export interface ViewSwitchItem<K extends string> {
  key: K;
  label: string;
}

interface ViewSwitchProps<K extends string> {
  items: readonly ViewSwitchItem<K>[];
  active: K;
  onChange: (key: K) => void;
  /** Read out by screen readers: what the switch chooses between. */
  label: string;
  className?: string;
}

const ViewSwitch = <K extends string>({ items, active, onChange, label, className = '' }: ViewSwitchProps<K>) => (
  <div role="tablist" aria-label={label} className={`flex shrink-0 w-fit rounded-full border border-gold/25 p-0.5 ${className}`}>
    {items.map((item) => (
      <button
        key={item.key}
        type="button"
        role="tab"
        aria-selected={active === item.key}
        onClick={() => onChange(item.key)}
        className={`rounded-full px-4 py-1.5 text-xs font-medium transition-colors duration-200 ${
          active === item.key ? 'bg-gold/15 text-gold' : 'text-white/50 hover:text-white'
        }`}
      >
        {item.label}
      </button>
    ))}
  </div>
);

export default ViewSwitch;
