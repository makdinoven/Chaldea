// Perk detail dialog. FEAT-166: ModalShell (portaled), shared progress bar,
// design-system tokens.
import { useRef } from 'react';
import { Star } from 'lucide-react';
import type { CharacterPerk } from '../../../../types/perks';
import { formatServerDate } from '../../../../utils/serverDate';
import ModalShell from '../../../CommonComponents/ModalShell/ModalShell';
import ProfileCard from '../../shared/ProfileCard';
import GoldIconFrame from '../../shared/GoldIconFrame';
import ProgressBar from '../../shared/ProgressBar';
import SectionHeader from '../../shared/SectionHeader';
import {
  BONUS_KEY_LABELS,
  CATEGORY_LABELS,
  RARITY_LABELS,
  formatBonusValue,
  formatConditionText,
} from './perkText';

interface PerkDetailModalProps {
  perk: CharacterPerk | null;
  onClose: () => void;
}

const RARITY_BADGE_STYLES: Record<string, string> = {
  common: 'text-white/70 bg-white/10',
  rare: 'text-rarity-epic bg-rarity-epic/15',
  legendary: 'text-gold bg-gold/15',
};


const PerkDetailModal = ({ perk, onClose }: PerkDetailModalProps) => {
  // Keep the last perk so the content stays in place during the exit animation.
  const lastPerkRef = useRef<CharacterPerk | null>(perk);
  if (perk) lastPerkRef.current = perk;
  const shown = perk ?? lastPerkRef.current;

  if (!shown) return null;

  const isLegendaryLocked = shown.rarity === 'legendary' && !shown.is_unlocked;
  const isRareLocked = shown.rarity === 'rare' && !shown.is_unlocked;

  const rarityBadge = RARITY_BADGE_STYLES[shown.rarity] ?? RARITY_BADGE_STYLES.common;
  const rarityLabel = RARITY_LABELS[shown.rarity] ?? shown.rarity;
  const categoryLabel = CATEGORY_LABELS[shown.category] ?? shown.category;

  const flatBonuses = Object.entries(shown.bonuses?.flat ?? {}).filter(([, v]) => v !== 0);
  const percentBonuses = Object.entries(shown.bonuses?.percent ?? {}).filter(([, v]) => v !== 0);

  return (
    <ModalShell
      open={perk !== null}
      onClose={onClose}
      title={isLegendaryLocked ? '???' : shown.name}
      icon={<Star size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      size="md"
      bodyClassName="flex flex-col gap-5"
    >
      {/* Identity row */}
      <div className="flex items-center gap-3">
        <GoldIconFrame
          size={56}
          shape="circle"
          glow={shown.is_unlocked}
          src={shown.icon}
          alt={isLegendaryLocked ? '???' : shown.name}
          fallback={
            <span className="text-white/30 text-xl">{isLegendaryLocked ? '?' : '★'}</span>
          }
        />
        <div className="flex items-center gap-2 flex-wrap min-w-0">
          <span className={`text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded ${rarityBadge}`}>
            {rarityLabel}
          </span>
          <span className="text-white/40 text-xs">{categoryLabel}</span>
        </div>
      </div>

      {/* Description */}
      {!isLegendaryLocked && !isRareLocked && shown.description && (
        <p className="text-white/70 text-sm leading-relaxed">{shown.description}</p>
      )}

      {/* Legendary locked placeholder */}
      {isLegendaryLocked && (
        <div className="text-center py-4">
          <p className="text-gold/50 text-sm italic">
            Легендарный перк. Его свойства скрыты до разблокировки.
          </p>
        </div>
      )}

      {/* Conditions */}
      {!isLegendaryLocked && shown.conditions.length > 0 && (
        <div className="flex flex-col gap-2.5">
          <SectionHeader title="Условия" />
          <div className="flex flex-col gap-2">
            {shown.conditions.map((condition, idx) => {
              const statKey = condition.stat ?? condition.type;
              const progressEntry = shown.progress?.[statKey];
              const current = progressEntry?.current ?? 0;
              const required = progressEntry?.required ?? condition.value;
              const progressPct = required > 0
                ? Math.min(100, Math.round((current / required) * 100))
                : 0;
              const isMet = current >= required;

              return (
                <ProfileCard key={idx} className="px-3 py-2.5 flex flex-col gap-1.5">
                  {/* For rare locked: show progress bar but no text */}
                  {isRareLocked ? (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-white/30 text-xs italic">Скрытое условие</span>
                      <span className="text-white/40 text-xs font-mono tabular-nums">{progressPct}%</span>
                    </div>
                  ) : (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-white/70 text-sm min-w-0">
                        {formatConditionText(statKey, condition.value, {
                          ...condition,
                          label: (progressEntry as Record<string, unknown>)?.label as string | undefined,
                        })}
                      </span>
                      <span className={`text-xs font-medium font-mono tabular-nums shrink-0 ${isMet ? 'text-stat-energy' : 'text-white/40'}`}>
                        {current} / {required}
                      </span>
                    </div>
                  )}
                  <ProgressBar
                    value={current}
                    max={required}
                    size="sm"
                    variant={isMet ? 'energy' : isRareLocked ? 'epic' : 'mana'}
                  />
                </ProfileCard>
              );
            })}
          </div>
        </div>
      )}

      {/* Bonuses */}
      {!isLegendaryLocked && !isRareLocked && (flatBonuses.length > 0 || percentBonuses.length > 0) && (
        <div className="flex flex-col gap-2.5">
          <SectionHeader title="Бонусы" />
          <div className="flex flex-col gap-1.5">
            {flatBonuses.map(([key, value]) => (
              <ProfileCard key={key} className="flex items-center text-sm px-3 py-1.5">
                <span className="text-stat-energy">{formatBonusValue(key, value)}</span>
              </ProfileCard>
            ))}
            {percentBonuses.map(([key, value]) => (
              <ProfileCard key={key} className="flex items-center text-sm px-3 py-1.5">
                <span className="text-site-blue">
                  {value >= 0 ? '+' : ''}{value}% к {BONUS_KEY_LABELS[key] ?? key}
                </span>
                <span className="text-white/30 text-xs ml-2">(Фаза 2)</span>
              </ProfileCard>
            ))}
          </div>
        </div>
      )}

      {/* Unlock status */}
      <div className="border-t border-white/10 pt-3">
        {shown.is_unlocked ? (
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-stat-energy text-sm font-medium">Разблокирован</span>
            {shown.unlocked_at && (
              <span className="text-white/30 text-xs">
                {formatServerDate(shown.unlocked_at, {})}
              </span>
            )}
            {shown.is_custom && (
              <span className="text-gold/60 text-xs ml-auto">Выдан администратором</span>
            )}
          </div>
        ) : (
          <span className="text-white/30 text-sm">Заблокирован</span>
        )}
      </div>
    </ModalShell>
  );
};

export default PerkDetailModal;
