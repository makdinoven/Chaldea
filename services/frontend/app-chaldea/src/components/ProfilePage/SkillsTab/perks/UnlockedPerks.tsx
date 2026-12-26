// FEAT-269: the perks the character has opened, in the «Навыки» tab's «Перки»
// view. The full chart of perks, shut ones included, is the celestial sphere
// on the skill-tree table; the profile only lists what is already won.
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { motion } from 'motion/react';
import { Link } from 'react-router-dom';
import { Orbit, Star } from 'lucide-react';
import type { CharacterPerk } from '../../../../types/perks';
import { formatServerDate } from '../../../../utils/serverDate';
import FilterChips, { type FilterChipItem } from '../../shared/FilterChips';
import EmptyState from '../../shared/EmptyState';
import GoldIconFrame from '../../shared/GoldIconFrame';
import PanelToolbar from '../../shared/PanelToolbar';
import PanelScrollArea from '../../shared/PanelScrollArea';
import { MotionProfileCard } from '../../shared/ProfileCard';
import PerkDetailModal from './PerkDetailModal';
import { CATEGORY_LABELS, RARITY_LABELS, describePerk } from './perkText';

/** Same order and dots as the sphere's constellations. */
const CATEGORY_ORDER = ['combat', 'trade', 'exploration', 'progression', 'usage'] as const;
const CATEGORY_DOT: Record<string, string> = {
  combat: 'bg-stat-hp',
  trade: 'bg-gold',
  exploration: 'bg-site-blue',
  progression: 'bg-stat-energy',
  usage: 'bg-rarity-epic',
};

const RARITY_BADGE: Record<string, string> = {
  common: 'text-white/70 bg-white/10',
  rare: 'text-rarity-epic bg-rarity-epic/15',
  legendary: 'text-gold bg-gold/15',
};

/** Newest first: what was just won is what the player comes to look at. */
const byUnlockDate = (a: CharacterPerk, b: CharacterPerk) =>
  (b.unlocked_at ?? '').localeCompare(a.unlocked_at ?? '') || a.sort_order - b.sort_order;

interface UnlockedPerksProps {
  perks: CharacterPerk[];
  /** Rendered on the left of the toolbar: the «Навыки / Перки» switch. */
  viewSwitch: ReactNode;
}

const UnlockedPerks = ({ perks, viewSwitch }: UnlockedPerksProps) => {
  const [category, setCategory] = useState('all');
  const [selected, setSelected] = useState<CharacterPerk | null>(null);

  const unlocked = useMemo(() => perks.filter((p) => p.is_unlocked).sort(byUnlockDate), [perks]);
  const filters: FilterChipItem[] = useMemo(
    () => [
      { key: 'all', label: 'Все', count: unlocked.length },
      ...CATEGORY_ORDER.map((key) => ({
        key,
        label: CATEGORY_LABELS[key],
        dot: CATEGORY_DOT[key],
        count: unlocked.filter((p) => p.category === key).length,
      })),
    ],
    [unlocked],
  );
  const shown = category === 'all' ? unlocked : unlocked.filter((p) => p.category === category);

  return (
    <>
      <PanelToolbar>
        {viewSwitch}
        <FilterChips items={filters} active={category} onChange={setCategory} className="flex-1 min-w-0" />
        <Link
          to="/skill-tree?sky=1"
          className="btn-blue flex items-center justify-center gap-2 px-[18px] py-2.5 text-xs font-medium tracking-[0.04em] w-full sm:w-auto"
        >
          <Orbit size={15} strokeWidth={1.8} className="shrink-0" />
          Небесная сфера
        </Link>
      </PanelToolbar>

      <PanelScrollArea>
        {unlocked.length === 0 ? (
          <EmptyState
            icon={<Star size={32} strokeWidth={1.5} className="text-white/20" />}
            message="Пока не открыто ни одного перка. Все перки и условия видны на небесной сфере."
            action={
              <Link to="/skill-tree?sky=1" className="btn-blue px-6 py-2.5 text-sm">
                Открыть небесную сферу
              </Link>
            }
          />
        ) : shown.length === 0 ? (
          <EmptyState
            icon={<Star size={32} strokeWidth={1.5} className="text-white/20" />}
            message="В этом созвездии пока нет открытых перков"
          />
        ) : (
          <motion.div
            key={category}
            initial="hidden"
            animate="visible"
            variants={{ hidden: {}, visible: { transition: { staggerChildren: 0.04 } } }}
            className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3.5"
          >
            {shown.map((perk) => {
              const text = describePerk(perk);
              return (
                <MotionProfileCard
                  key={perk.id}
                  variants={{ hidden: { opacity: 0, y: 10 }, visible: { opacity: 1, y: 0 } }}
                  as="button"
                  interactive
                  onClick={() => setSelected(perk)}
                  className="!flex gap-4 p-4 text-left"
                >
                  <GoldIconFrame
                    size={52}
                    shape="circle"
                    glow
                    src={perk.icon}
                    alt={perk.name}
                    fallback={<span className="text-gold/70 text-lg">★</span>}
                  />
                  <div className="flex flex-col gap-1.5 flex-1 min-w-0">
                    <span className="text-white text-[15px] font-medium leading-tight">{perk.name}</span>
                    <div className="flex items-center gap-2 flex-wrap">
                      <span
                        className={`text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded ${
                          RARITY_BADGE[perk.rarity] ?? RARITY_BADGE.common
                        }`}
                      >
                        {RARITY_LABELS[perk.rarity] ?? perk.rarity}
                      </span>
                      <span className="flex items-center gap-1.5 text-white/45 text-xs">
                        <span className={`w-1.5 h-1.5 rounded-full ${CATEGORY_DOT[perk.category] ?? 'bg-white/40'}`} />
                        {CATEGORY_LABELS[perk.category] ?? perk.category}
                      </span>
                    </div>
                    {text.bonuses.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {text.bonuses.map((bonus) => (
                          <span key={bonus} className="text-[11px] text-gold bg-gold/[0.08] rounded px-1.5 py-0.5">
                            {bonus}
                          </span>
                        ))}
                      </div>
                    )}
                    <span className="text-[11px] text-white/35">
                      {perk.is_custom ? 'Дар администрации' : 'Открыт'}
                      {perk.unlocked_at ? ` · ${formatServerDate(perk.unlocked_at)}` : ''}
                    </span>
                  </div>
                </MotionProfileCard>
              );
            })}
          </motion.div>
        )}
      </PanelScrollArea>

      <PerkDetailModal perk={selected} onClose={() => setSelected(null)} />
    </>
  );
};

export default UnlockedPerks;
