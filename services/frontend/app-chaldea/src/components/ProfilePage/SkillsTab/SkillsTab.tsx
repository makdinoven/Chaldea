// ProfilePage SkillsTab — redesigned per Claude Design mock (FEAT-151),
// perk system from FEAT-125. FEAT-166: one PanelShell with toolbar + scroll
// grid, shared card/frame/state primitives, detail dialog via ModalShell.
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { motion } from 'motion/react';
import { Link, useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import axios from 'axios';
import {
  Network,
  Zap,
  Droplet,
  Clock,
  Swords,
  Shield,
  Sparkles,
} from 'lucide-react';
import type {
  CharacterSkillState,
  ResolvedSkill,
  SkillWithPerks,
} from '../../SkillTreeView/types';
import PanelShell, { PANEL_DESKTOP_HEIGHT_CLASS } from '../PanelShell';
import FilterChips, { type FilterChipItem } from '../shared/FilterChips';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import PanelCounter from '../shared/PanelCounter';
import PanelToolbar from '../shared/PanelToolbar';
import PanelScrollArea from '../shared/PanelScrollArea';
import GoldIconFrame from '../shared/GoldIconFrame';
import { MotionProfileCard } from '../shared/ProfileCard';
import ResolvedSkillCard from './ResolvedSkillCard';
import { useAppSelector } from '../../../redux/store';
import { selectEquipmentRules } from '../../../redux/slices/profileSlice';
import useCharacterDamage from '../../SkillTreeView/useCharacterDamage';
import useSubclassRegistry from '../../../hooks/useSubclassRegistry';
import { effectiveManaCost } from '../../../utils/passiveCosts';
import type { CharacterPerk, PerksResponse } from '../../../types/perks';
import UnlockedPerks from './perks/UnlockedPerks';
import ViewSwitch from '../shared/ViewSwitch';

interface SkillsTabProps {
  characterId: number;
}

const MAX_SKILL_LEVEL = 4;

const SKILL_TYPE_LABELS: Record<string, string> = {
  attack: 'Атака',
  defense: 'Защита',
  support: 'Поддержка',
};

const SKILL_TYPE_BADGE: Record<string, string> = {
  attack: 'text-stat-hp bg-stat-hp/10',
  defense: 'text-site-blue bg-site-blue/10',
  support: 'text-stat-energy bg-stat-energy/10',
};

const SKILL_TYPE_FALLBACK_ICON: Record<string, typeof Swords> = {
  attack: Swords,
  defense: Shield,
  support: Sparkles,
};

const TYPE_FILTERS: FilterChipItem[] = [
  { key: 'all', label: 'Все' },
  { key: 'attack', label: 'Атака', dot: 'bg-stat-hp' },
  { key: 'defense', label: 'Защита', dot: 'bg-site-blue' },
  { key: 'support', label: 'Поддержка', dot: 'bg-stat-energy' },
];

/** API returns capitalized skill_type ('Attack'/'Defense'/'Support') — normalize to lowercase map keys */
const normalizeSkillType = (t: string | null | undefined): string => (t ?? '').toLowerCase();

const PANEL_TITLE = 'Навыки';

/** FEAT-269: the tab shows either the skills or the perks already opened (the old «Перки» tab). */
type SkillsView = 'skills' | 'perks';
const VIEW_LABELS: Record<SkillsView, string> = { skills: 'Навыки', perks: 'Перки' };

const VIEW_ITEMS = (Object.keys(VIEW_LABELS) as SkillsView[]).map((key) => ({ key, label: VIEW_LABELS[key] }));

const SkillsViewSwitch = ({ view, onChange }: { view: SkillsView; onChange: (view: SkillsView) => void }) => (
  <ViewSwitch items={VIEW_ITEMS} active={view} onChange={onChange} label="Навыки или перки" />
);
const PANEL_ICON = <Sparkles size={18} strokeWidth={1.8} className="text-gold shrink-0" />;

/** Russian pluralization for the perk-points chip */
const perkPointsText = (n: number): string => {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} очко перка`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} очка перков`;
  return `${n} очков перков`;
};

const SkillsTab = ({ characterId }: SkillsTabProps) => {
  const [skills, setSkills] = useState<CharacterSkillState[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState('all');
  const [selectedSkill, setSelectedSkill] = useState<CharacterSkillState | null>(null);
  const [resolved, setResolved] = useState<ResolvedSkill | null>(null);
  const [skillWithPerks, setSkillWithPerks] = useState<SkillWithPerks | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  // Old links to the profile's «Перки» tab (`?tab=perks`) land here, on the perks.
  const [searchParams] = useSearchParams();
  const [view, setView] = useState<SkillsView>(() => (searchParams.get('tab') === 'perks' ? 'perks' : 'skills'));
  const [perks, setPerks] = useState<CharacterPerk[] | null>(null);
  const [perksError, setPerksError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setPerks(null);
    setPerksError(null);
    axios
      .get<PerksResponse>(`/attributes/${characterId}/perks`)
      .then((res) => {
        if (!cancelled) setPerks(res.data.perks);
      })
      .catch(() => {
        if (cancelled) return;
        setPerksError('Не удалось загрузить перки');
        toast.error('Не удалось загрузить перки');
      });
    return () => {
      cancelled = true;
    };
  }, [characterId]);
  const unlockedPerkCount = perks?.filter((p) => p.is_unlocked).length ?? 0;

  // FEAT-189: the character's subclass passive (equipment rules the profile
  // already loads + the public subclass registry) — a Caster sees mana costs
  // with the «Чистая энергия» discount. Unknown passive — raw costs.
  const equipmentRules = useAppSelector(selectEquipmentRules);
  const subclassKey = equipmentRules?.subclass_key ?? null;
  const { passives, error: subclassError } = useSubclassRegistry(!!subclassKey, equipmentRules?.class_id ?? null);
  const passiveKey = subclassKey ? passives[subclassKey]?.key ?? null : null;
  // FEAT-270: a skill's hit reads as the character's damage now (the profile already loads attributes and gear).
  const userClassId = useAppSelector((s) => (s.user.character as Record<string, unknown> | null)?.id_class) as number | undefined;
  const profileClassId = equipmentRules?.class_id ?? userClassId ?? null;
  const characterDamage = useCharacterDamage(characterId, profileClassId, false);

  useEffect(() => {
    if (subclassError) toast.error(subclassError);
  }, [subclassError]);

  useEffect(() => {
    const fetchSkills = async () => {
      setLoading(true);
      try {
        const res = await axios.get<CharacterSkillState[]>(
          `/skills/characters/${characterId}/skills`
        );
        setSkills(res.data);
      } catch {
        setError('Не удалось загрузить навыки');
        toast.error('Не удалось загрузить навыки');
      } finally {
        setLoading(false);
      }
    };
    fetchSkills();
  }, [characterId]);

  useEffect(() => {
    if (!selectedSkill) {
      setResolved(null);
      setSkillWithPerks(null);
      return;
    }
    setDetailLoading(true);
    Promise.all([
      axios.get<ResolvedSkill>(`/skills/${selectedSkill.skill_id}/resolved`, {
        params: { character_id: characterId },
      }),
      axios.get<SkillWithPerks>(`/skills/${selectedSkill.skill_id}`),
    ])
      .then(([resolvedRes, skillRes]) => {
        setResolved(resolvedRes.data);
        setSkillWithPerks(skillRes.data);
      })
      .catch(() => {
        toast.error('Не удалось загрузить характеристики навыка');
        setError('Не удалось загрузить характеристики навыка');
      })
      .finally(() => setDetailLoading(false));
  }, [selectedSkill, characterId]);

  const totalPerkPoints = useMemo(
    () => skills.reduce((sum, cs) => sum + cs.free_perk_points, 0),
    [skills]
  );

  const filteredSkills = useMemo(
    () =>
      typeFilter === 'all'
        ? skills
        : skills.filter((cs) => normalizeSkillType(cs.skill?.skill_type) === typeFilter),
    [skills, typeFilter]
  );

  // Loading / fatal error render inside the same panel, so the layout doesn't jump.
  if (loading || (error && skills.length === 0)) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: 'easeOut' }}
      >
        <PanelShell title={PANEL_TITLE} icon={PANEL_ICON} className={PANEL_DESKTOP_HEIGHT_CLASS}>
          {loading ? <LoadingState /> : <ErrorState message={error ?? ''} />}
        </PanelShell>
      </motion.div>
    );
  }

  const perkPointsChip: ReactNode =
    totalPerkPoints > 0 ? (
      <span className="flex items-center gap-2 px-3 py-1 rounded-full border border-gold/30 bg-gold/[0.08] whitespace-nowrap">
        <span className="w-2 h-2 rounded-full bg-gold shadow-[0_0_8px_rgb(var(--gold)/0.8)]" />
        <span className="text-xs font-medium text-gold">{perkPointsText(totalPerkPoints)}</span>
      </span>
    ) : null;

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
    >
      <PanelShell
        title={VIEW_LABELS[view]}
        icon={PANEL_ICON}
        headerExtra={
          view === 'perks' ? (
            perks && (
              <PanelCounter>
                {unlockedPerkCount}/{perks.length}
              </PanelCounter>
            )
          ) : (
            <div className="flex items-center gap-3">
              {perkPointsChip && <div className="hidden sm:flex">{perkPointsChip}</div>}
              <PanelCounter>
                {filteredSkills.length}/{skills.length}
              </PanelCounter>
            </div>
          )
        }
        className={PANEL_DESKTOP_HEIGHT_CLASS}
        bodyClassName="flex-1 min-h-0 flex flex-col"
      >
        {view === 'perks' ? (
          perks ? (
            <UnlockedPerks perks={perks} viewSwitch={<SkillsViewSwitch view={view} onChange={setView} />} />
          ) : (
            <>
              <PanelToolbar>
                <SkillsViewSwitch view={view} onChange={setView} />
              </PanelToolbar>
              {perksError ? <ErrorState message={perksError} /> : <LoadingState />}
            </>
          )
        ) : (
        <>
        <PanelToolbar>
          <SkillsViewSwitch view={view} onChange={setView} />
          {perkPointsChip && <div className="flex sm:hidden w-full">{perkPointsChip}</div>}
          <FilterChips
            items={TYPE_FILTERS}
            active={typeFilter}
            onChange={setTypeFilter}
            className="flex-1 min-w-0"
          />
          <Link
            to="/skill-tree"
            className="btn-blue flex items-center justify-center gap-2 px-[18px] py-2.5 text-xs font-medium tracking-[0.04em] w-full sm:w-auto"
          >
            <Network size={15} strokeWidth={1.8} className="shrink-0" />
            Дерево навыков
          </Link>
        </PanelToolbar>

        <PanelScrollArea>
          {/* Cards grid */}
          {skills.length === 0 ? (
            <EmptyState
              icon={<Sparkles size={32} strokeWidth={1.5} className="text-white/20" />}
              message="Нет изученных навыков"
              action={
                <Link to="/skill-tree" className="btn-blue px-6 py-2.5 text-sm">
                  Открыть дерево навыков
                </Link>
              }
            />
          ) : filteredSkills.length === 0 ? (
            <EmptyState
              icon={<Sparkles size={32} strokeWidth={1.5} className="text-white/20" />}
              message="Нет навыков выбранного типа"
            />
          ) : (
            <motion.div
              initial="hidden"
              animate="visible"
              variants={{
                hidden: {},
                visible: { transition: { staggerChildren: 0.05 } },
              }}
              className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3.5"
            >
              {filteredSkills.map((cs) => {
                const skillImage = cs.skill?.skill_image ?? null;
                const skillName = cs.skill?.name ?? `Навык #${cs.skill_id}`;
                const skillType = normalizeSkillType(cs.skill?.skill_type);
                const typeBadge = SKILL_TYPE_BADGE[skillType] ?? 'text-white/70 bg-white/10';
                const typeLabel = SKILL_TYPE_LABELS[skillType] ?? '';
                const FallbackIcon = SKILL_TYPE_FALLBACK_ICON[skillType] ?? Swords;
                const hasPerk = cs.selected_perk_ids.length > 0;
                const costEnergy = cs.skill?.cost_energy ?? 0;
                const costMana = effectiveManaCost(cs.skill?.cost_mana ?? 0, passiveKey);
                const cooldown = cs.skill?.cooldown ?? 0;
                return (
                  <MotionProfileCard
                    key={cs.character_skill_id}
                    variants={{
                      hidden: { opacity: 0, y: 10 },
                      visible: { opacity: 1, y: 0 },
                    }}
                    as="button"
                    interactive
                    onClick={() => setSelectedSkill(cs)}
                    className="!flex gap-4 p-4"
                  >
                    {/* 62px icon in gold-gradient frame */}
                    <GoldIconFrame
                      size={62}
                      src={skillImage}
                      alt={skillName}
                      fallback={<FallbackIcon size={26} strokeWidth={1.6} className="text-gold/70" />}
                    />

                    <div className="flex flex-col gap-2 flex-1 min-w-0">
                      <div className="flex flex-col gap-1">
                        <span
                          className={`text-white text-[15px] font-medium leading-tight truncate ${hasPerk ? 'pr-14' : ''}`}
                        >
                          {skillName}
                        </span>
                        {typeLabel && (
                          <span
                            className={`w-fit text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded ${typeBadge}`}
                          >
                            {typeLabel}
                          </span>
                        )}
                      </div>

                      {/* Level pips /4 */}
                      <div className="flex items-center gap-2">
                        <div className="flex gap-1">
                          {Array.from({ length: MAX_SKILL_LEVEL }, (_, i) => (
                            <span
                              key={i}
                              className={`w-5 h-1 rounded-full ${i < cs.level ? 'bg-gold' : 'bg-white/15'}`}
                            />
                          ))}
                        </div>
                        <span className="font-mono tabular-nums text-[11px] text-white/50">
                          {cs.level}/{MAX_SKILL_LEVEL}
                        </span>
                      </div>

                      {/* Cost chips: energy / mana / cooldown (always shown, incl. 0) */}
                      <div className="flex items-center gap-3">
                        <span className="flex items-center gap-1.5 text-xs text-white/65">
                          <Zap size={13} strokeWidth={1.8} className="text-stat-energy shrink-0" />
                          <span className="font-mono tabular-nums">{costEnergy}</span>
                        </span>
                        <span className="flex items-center gap-1.5 text-xs text-white/65">
                          <Droplet size={13} strokeWidth={1.8} className="text-site-blue shrink-0" />
                          <span className="font-mono tabular-nums">{costMana}</span>
                        </span>
                        <span className="flex items-center gap-1.5 text-xs text-white/65">
                          <Clock size={13} strokeWidth={1.8} className="text-white/50 shrink-0" />
                          <span className="font-mono tabular-nums">{cooldown}</span>
                        </span>
                      </div>
                    </div>

                    {/* «перк» badge */}
                    {hasPerk && (
                      <span className="absolute top-3 right-3 flex items-center gap-1.5 px-2 py-0.5 rounded-full border border-gold/[0.35] bg-gold/[0.12]">
                        <span className="w-1.5 h-1.5 rounded-full bg-gold shadow-[0_0_6px_rgb(var(--gold)/0.9)]" />
                        <span className="text-[9.5px] font-medium uppercase tracking-[0.04em] text-gold">
                          перк
                        </span>
                      </span>
                    )}
                  </MotionProfileCard>
                );
              })}
            </motion.div>
          )}
        </PanelScrollArea>
        </>
        )}
      </PanelShell>

      {/* Detail dialog — existing resolved-skill wiring; the name lives inside the card */}
      <ModalShell
        open={selectedSkill !== null}
        onClose={() => setSelectedSkill(null)}
        size="md"
        bodyClassName="px-4 pb-4 pt-12 sm:px-6 sm:pb-6"
      >
        {detailLoading && !resolved && <LoadingState size="sm" />}

        {!detailLoading && !resolved && error && <ErrorState message={error} className="py-6" />}

        {resolved && <ResolvedSkillCard resolved={resolved} skill={skillWithPerks} passiveKey={passiveKey} damage={characterDamage} />}

        {selectedSkill && (
          <div className="text-white/40 text-xs mt-3 text-center">
            Уровень {selectedSkill.level}/{MAX_SKILL_LEVEL}
          </div>
        )}
      </ModalShell>
    </motion.div>
  );
};

export default SkillsTab;
