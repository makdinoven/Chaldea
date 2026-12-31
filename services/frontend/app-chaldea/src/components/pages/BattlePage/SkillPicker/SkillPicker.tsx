// Battle skill / item picker (FEAT-143). Opened from a center slot: lists only
// the viewer's own skills of one type (or consumable items), shows cost +
// cooldown, lets you open the full skill card (reused from the profile), and
// sets the chosen entry into the turn slot. Replaces the old drag-from-inventory
// flow.
import { useEffect, useMemo, useState } from "react";
import axios from "axios";
import toast from "react-hot-toast";
import { Zap, Droplet, Clock, TrendingUp, Info, Ban, Heart } from "lucide-react";
import ResolvedSkillCard from "../../../ProfilePage/SkillsTab/ResolvedSkillCard";
import ModalShell from "../../../CommonComponents/ModalShell/ModalShell";
import type {
  ResolvedSkill,
  SkillWithPerks,
} from "../../../SkillTreeView/types";
import {
  COATING_BLOCKED_MESSAGE,
  describeActiveCoating,
  describeItemBattleLines,
  isCoatingBlocked,
  type ItemBattleConfig,
  type WeaponCoating,
} from "../../../../utils/itemEffects";
import {
  selfRestore,
  skillPayment,
  turnSlotCost,
  type PayerBars,
} from "../../../../utils/passiveCosts";
import type { DamageContext } from "../../../../utils/skillDamage";
import useCharacterDamage, { useViewerClassId } from "../../../SkillTreeView/useCharacterDamage";

// --- Battle data shapes (flat snapshot rows) ---
export interface BattleSkill {
  id?: number;
  skill_id?: number;
  skill_name?: string;
  skill_image?: string;
  skill_type?: string;
  level?: number;
  skill?: { id?: number; name?: string; skill_image?: string; skill_type?: string };
  [key: string]: unknown;
}

/**
 * A fast slot as snapshotted into the battle state. Every FEAT-168 field is
 * optional: a battle started before this feature carries slots without them.
 */
export interface BattleItem extends ItemBattleConfig {
  item_id: number;
  name?: string;
  image?: string;
  quantity?: number;
  health_recovery?: number;
  mana_recovery?: number;
  energy_recovery?: number;
  stamina_recovery?: number;
  slot_type?: string;
  [key: string]: unknown;
}

const TYPE_TITLES: Record<string, string> = {
  attack: "Навыки атаки",
  defense: "Навыки защиты",
  support: "Навыки поддержки",
  item: "Предметы",
};

export const skillId = (s: BattleSkill): number =>
  Number(s.skill_id ?? s.id ?? s.skill?.id ?? 0);
export const skillName = (s: BattleSkill): string =>
  s.skill_name ?? s.skill?.name ?? `Навык #${skillId(s)}`;
export const skillImage = (s: BattleSkill): string | null =>
  s.skill_image ?? s.skill?.skill_image ?? null;

/** FEAT-190 — the viewer's live bars: what a skill card can be paid with. */
export type PayerResources = PayerBars;

export interface SkillPickerProps {
  type: "attack" | "defense" | "support" | "item";
  skills: BattleSkill[];
  items: BattleItem[];
  cooldowns: Record<string, number>;
  characterId: number;
  /** FEAT-273 — the viewer's attributes from the battle snapshot: a skill's hit reads as what they deal now. */
  attributes?: Record<string, number> | null;
  /** Poison currently on the viewer's weapon — blocks a second coating (FEAT-168) */
  weaponCoating?: WeaponCoating | null;
  /** FEAT-189 — the viewer's subclass passive key (the Caster's skills cost less mana). */
  passiveKey?: string | null;
  /** FEAT-190 — the viewer's live bars (the Necromancer may top up mana with HP). */
  resources?: PayerResources;
  selectedId: number | null;
  onSelectSkill: (skill: BattleSkill) => void;
  onSelectItem: (item: BattleItem) => void;
  onClear: () => void;
  onClose: () => void;
}

const SkillPicker = ({
  type,
  skills,
  items,
  cooldowns,
  characterId,
  attributes = null,
  weaponCoating = null,
  passiveKey = null,
  resources,
  selectedId,
  onSelectSkill,
  onSelectItem,
  onClear,
  onClose,
}: SkillPickerProps) => {
  const isItems = type === "item";
  // skill_id -> resolved (cost / level_requirement / damage / effects)
  const { resolvedById, loading } = useResolvedSkills(skills, characterId, !isItems);
  // FEAT-273: the viewer's damage, so the skill card reads «34 режущего».
  const damage = useBattleSkillDamage(characterId, attributes, !isItems);
  // Skill whose full card is open (nested), plus its perks payload.
  const { cardSkill, cardPerks, cardLoading, openCard, closeCard } = useSkillCard();

  // Sort skills by level requirement (1-5-10-…-50), then name.
  const sortedSkills = useMemo(() => {
    return [...skills].sort((a, b) => {
      const la = resolvedById[skillId(a)]?.level_requirement ?? 999;
      const lb = resolvedById[skillId(b)]?.level_requirement ?? 999;
      if (la !== lb) return la - lb;
      return skillName(a).localeCompare(skillName(b));
    });
  }, [skills, resolvedById]);

  const recoveryText = (it: BattleItem): string => {
    const parts: string[] = [];
    if (it.health_recovery) parts.push(`+${it.health_recovery} HP`);
    if (it.mana_recovery) parts.push(`+${it.mana_recovery} маны`);
    if (it.energy_recovery) parts.push(`+${it.energy_recovery} энергии`);
    if (it.stamina_recovery) parts.push(`+${it.stamina_recovery} выносл.`);
    return parts.join(", ");
  };

  const activeCoatingText = describeActiveCoating(weaponCoating);

  return (
    <>
      <ModalShell
        open
        onClose={onClose}
        title={TYPE_TITLES[type]}
        size="md"
        // The nested skill card handles Escape / backdrop itself while it is open.
        dismissible={!cardSkill}
      >
        {selectedId != null && (
          <button
            type="button"
            onClick={() => {
              onClear();
              onClose();
            }}
            className="mb-3 flex items-center gap-1.5 text-sm text-white/60 hover:text-site-red transition-colors"
          >
            <Ban size={15} /> Убрать из слота
          </button>
        )}

        {/* Body */}
        <div>
          {loading ? (
            <div className="flex justify-center py-10">
              <div className="w-7 h-7 border-2 border-gold border-t-transparent rounded-full animate-spin" />
            </div>
          ) : isItems ? (
            items.length === 0 ? (
              <p className="text-white/40 text-center py-8">Нет предметов</p>
            ) : (
              <>
                {activeCoatingText && (
                  <p className="mb-2 px-2.5 py-1.5 rounded-card border border-gold/30 bg-gold/[0.06] text-gold text-xs">
                    {activeCoatingText}
                  </p>
                )}
                <ul className="flex flex-col gap-2">
                  {items.map((it) => {
                    const selected = selectedId === it.item_id;
                    const rec = recoveryText(it);
                    const effectLines = describeItemBattleLines(it);
                    // A second poison cannot be applied while one is active —
                    // the server refuses it, so do not let the player waste the turn's item.
                    const blocked = isCoatingBlocked(it, weaponCoating);
                    return (
                      <li key={it.item_id}>
                        <button
                          type="button"
                          disabled={blocked}
                          title={blocked ? COATING_BLOCKED_MESSAGE : undefined}
                          onClick={() => {
                            onSelectItem(it);
                            onClose();
                          }}
                          className={`w-full flex items-center gap-3 p-2.5 rounded-card border text-left transition-all duration-200 ease-site ${
                            blocked
                              ? "border-white/10 bg-white/[0.02] opacity-50 cursor-not-allowed"
                              : selected
                                ? "border-gold/60 bg-gold/10"
                                : "border-white/10 bg-white/[0.03] hover:border-white/25"
                          }`}
                        >
                          <ItemIcon image={it.image} />
                          <div className="min-w-0 flex-1">
                            <p className="text-white text-sm font-medium truncate">
                              {it.name ?? `Предмет #${it.item_id}`}
                            </p>
                            {rec && (
                              <p className="text-emerald-300/80 text-xs mt-0.5 break-words">
                                {rec}
                              </p>
                            )}
                            {effectLines.map((line, i) => (
                              <p key={i} className="text-site-blue text-xs mt-0.5 break-words">
                                {line}
                              </p>
                            ))}
                            {blocked && (
                              <p className="text-site-red text-xs mt-0.5 break-words">
                                {COATING_BLOCKED_MESSAGE}
                              </p>
                            )}
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </>
            )
          ) : sortedSkills.length === 0 ? (
            <p className="text-white/40 text-center py-8">
              Нет навыков этого типа
            </p>
          ) : (
            <ul className="flex flex-col gap-2">
              {sortedSkills.map((s) => {
                const id = skillId(s);
                const resolved = resolvedById[id];
                const cd = cooldowns?.[String(id)] ?? 0;
                const onCd = cd > 0;
                const selected = selectedId === id;
                // FEAT-189 Caster discount + FEAT-190 Necromancer HP top-up; an
                // unpayable skill is blocked like on the 3D hand.
                const pay = resolved
                  ? skillPayment(
                      resolved.cost_mana,
                      resolved.cost_energy,
                      resources,
                      passiveKey,
                      selfRestore(resolved.effects),
                    )
                  : null;
                const blocked = onCd || !!pay?.short;
                return (
                  <li key={id} className="flex items-stretch gap-1.5">
                    <button
                      type="button"
                      disabled={blocked}
                      onClick={() => {
                        // Flag whether this skill buffs/heals a chosen ally, so
                        // the battle screen knows to offer an ally target (FEAT-143).
                        const targetsAlly = !!resolved?.effects?.some(
                          (e) => e.target_side === "ally",
                        );
                        // FEAT-189: carry the resolved (level-adjusted) mana cost so
                        // the slot tooltip shows the same price as this card; plus
                        // energy and self restores, so the other slots' cards can
                        // budget the whole turn.
                        onSelectSkill({
                          ...s,
                          targets_ally: targetsAlly,
                          ...turnSlotCost(resolved),
                          cost_mana: resolved?.cost_mana,
                        });
                        onClose();
                      }}
                      className={`flex-1 flex items-center gap-3 p-2.5 rounded-card border text-left transition-all duration-200 ease-site ${
                        blocked
                          ? "border-white/10 bg-white/[0.02] opacity-50 cursor-not-allowed"
                          : selected
                            ? "border-gold/60 bg-gold/10"
                            : "border-white/10 bg-white/[0.03] hover:border-white/25"
                      }`}
                    >
                      <SkillIcon image={skillImage(s)} />
                      <div className="min-w-0 flex-1">
                        <p className="text-white text-sm font-medium truncate">
                          {skillName(s)}
                        </p>
                        <div className="flex items-center gap-2 mt-1 flex-wrap text-xs">
                          {resolved && (
                            <span className="flex items-center gap-0.5 text-emerald-300/80">
                              <TrendingUp size={11} /> ур. {resolved.level_requirement}
                            </span>
                          )}
                          {resolved && (
                            <span className="flex items-center gap-0.5 text-amber-300/80">
                              <Zap size={11} /> {resolved.cost_energy}
                            </span>
                          )}
                          {resolved && (
                            <span className="flex items-center gap-0.5 text-sky-300/80">
                              <Droplet size={11} /> {pay?.mana ?? resolved.cost_mana}
                            </span>
                          )}
                          {pay && pay.hpCost > 0 && (
                            <span
                              className="flex items-center gap-0.5 text-stat-hp"
                              title="Плата кровью: нехватка маны доплачивается здоровьем"
                            >
                              <Heart size={11} /> +{pay.hpCost} HP
                            </span>
                          )}
                          {pay?.short && (
                            <span className="text-site-red">{pay.shortText}</span>
                          )}
                          {onCd && (
                            <span className="flex items-center gap-0.5 text-site-red">
                              <Clock size={11} /> КД: {cd}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => openCard(s)}
                      title="Карточка навыка"
                      className="shrink-0 w-10 flex items-center justify-center rounded-card border border-white/10 bg-white/[0.03] text-white/50 hover:text-gold hover:border-gold/40 transition-colors"
                    >
                      <Info size={16} />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </ModalShell>

      {/* Nested skill card modal */}
      {cardSkill && (
        <SkillCardModal
          resolved={resolvedById[skillId(cardSkill)] ?? null}
          perks={cardPerks}
          loading={cardLoading}
          passiveKey={passiveKey}
          resources={resources}
          damage={damage}
          onClose={closeCard}
        />
      )}
    </>
  );
};

/**
 * FEAT-273: the viewer's damage in battle — the battle snapshot's attributes (what the
 * engine hits with) and the weapons of the profile equipment, fetched once when the
 * chooser opens. Without the snapshot: the profile attributes. Null until loaded.
 */
export const useBattleSkillDamage = (
  characterId: number,
  attributes: Record<string, number> | null | undefined,
  enabled: boolean,
): DamageContext | null => {
  const classId = useViewerClassId();
  return useCharacterDamage(enabled && characterId > 0 ? characterId : null, classId, enabled, attributes ?? null);
};

/** Resolved stats (cost, level, damage, effects) for each of the viewer's skills. */
export const useResolvedSkills = (skills: BattleSkill[], characterId: number, enabled: boolean) => {
  const [resolvedById, setResolvedById] = useState<Record<number, ResolvedSkill>>({});
  const [loading, setLoading] = useState(enabled);

  useEffect(() => {
    if (!enabled || skills.length === 0) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    Promise.all(
      skills.map((s) =>
        axios
          .get<ResolvedSkill>(`/skills/${skillId(s)}/resolved`, {
            params: { character_id: characterId },
          })
          .then((r) => r.data)
          .catch(() => null),
      ),
    )
      .then((results) => {
        if (cancelled) return;
        const map: Record<number, ResolvedSkill> = {};
        results.forEach((r) => {
          if (r) map[r.skill_id] = r;
        });
        if (results.some((r) => r === null)) {
          toast.error("Не удалось загрузить часть навыков");
        }
        setResolvedById(map);
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [skills, characterId, enabled]);

  return { resolvedById, loading };
};

/** The full skill card (the one from the profile), over everything else. */
export const SkillCardModal = ({
  resolved,
  perks,
  loading,
  passiveKey = null,
  resources,
  damage = null,
  onClose,
}: {
  resolved: ResolvedSkill | null;
  perks: SkillWithPerks | null;
  loading: boolean;
  /** FEAT-189: the viewer's passive — a Caster's card shows the discounted mana. */
  passiveKey?: string | null;
  /** FEAT-190: the viewer's live bars — a Necromancer's card shows the HP top-up. */
  resources?: PayerResources;
  /** FEAT-273: the viewer's damage — the card's hits read as what they deal now. */
  damage?: DamageContext | null;
  onClose: () => void;
}) => (
  <ModalShell open onClose={onClose} title="Карточка навыка" size="sm">
      {loading && !resolved ? (
        <div className="flex justify-center py-6">
          <div className="w-6 h-6 border-2 border-gold border-t-transparent rounded-full animate-spin" />
        </div>
      ) : resolved ? (
        <ResolvedSkillCard resolved={resolved} skill={perks} passiveKey={passiveKey} resources={resources} damage={damage} />
      ) : (
        <p className="text-white/50 text-center py-4">Характеристики навыка недоступны</p>
      )}
  </ModalShell>
);

/** Loads a skill's perks for the full card. */
export const useSkillCard = () => {
  const [cardSkill, setCardSkill] = useState<BattleSkill | null>(null);
  const [cardPerks, setCardPerks] = useState<SkillWithPerks | null>(null);
  const [cardLoading, setCardLoading] = useState(false);
  const openCard = (s: BattleSkill) => {
    setCardSkill(s);
    setCardPerks(null);
    setCardLoading(true);
    axios
      .get<SkillWithPerks>(`/skills/${skillId(s)}`)
      .then((r) => setCardPerks(r.data))
      .catch(() => toast.error("Не удалось загрузить карточку навыка"))
      .finally(() => setCardLoading(false));
  };
  return { cardSkill, cardPerks, cardLoading, openCard, closeCard: () => setCardSkill(null) };
};

const SkillIcon = ({ image }: { image: string | null }) =>
  image ? (
    <img
      src={image}
      alt=""
      className="w-11 h-11 rounded-lg object-cover border border-white/10 shrink-0"
    />
  ) : (
    <div className="w-11 h-11 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center shrink-0 text-white/25">
      <Zap size={18} />
    </div>
  );

const ItemIcon = ({ image }: { image?: string }) =>
  image ? (
    <img
      src={image}
      alt=""
      className="w-11 h-11 rounded-lg object-cover border border-white/10 shrink-0"
    />
  ) : (
    <div className="w-11 h-11 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center shrink-0 text-white/25">
      🧪
    </div>
  );

export default SkillPicker;
