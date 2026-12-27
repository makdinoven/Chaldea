import { useCallback, useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import axios from 'axios';
import { parseServerDate } from '../../utils/serverDate';
import { compactEffectLines, perkDamageBonusText, ruDamageType, ruTargetSide, skillPropertyLines, type ValueChange } from './skillLabels';
import { entryDamageNow, type DamageContext } from '../../utils/skillDamage';
import { toSameOriginMedia } from '../pages/BattlePage/Arena3D/sameOriginMedia';
import type { SkillPageAction, SkillPageModel, SkillPagePerk, SkillValue } from './Books3D/skillPageModel';
import type { CharacterSkillState, EffectEntry, ResolvedSkill, SkillPerkRead, SkillWithPerks } from './types';

/*
  Everything a skill's spread in a book needs from the game: what to write on
  its two pages, and what each control there does: for the 3D books and the
  flat 2D book alike (FEAT-270).
*/

const MAX_LEVEL = 4;
/** Below this many perks the pool is short of what the design calls for; the page says so. */
const MIN_PERKS = 4;

const extractError = (err: unknown, fallback: string): string => {
  const e = err as { response?: { data?: { detail?: string } }; message?: string };
  return e.response?.data?.detail || e.message || fallback;
};

// `reset_available_at` comes from skills-service as naive UTC, so it is read in
// the server's frame — the same instant the server uses to allow a reset.
const countdown = (target: string | null, now: number): string | null => {
  const at = parseServerDate(target);
  if (!at) return null;
  const ms = at.getTime() - now;
  if (ms <= 0) return null;
  return `${Math.floor(ms / 3_600_000)} ч ${Math.floor((ms % 3_600_000) / 60_000)} мин`;
};

const signed = (value: number) => (value > 0 ? `+${value}` : `−${Math.abs(value)}`);

/** A perk's changes as short lines of text. */
const perkChanges = (perk: SkillPerkRead, skillHasDamage: boolean): string[] => {
  const lines: string[] = [];
  const delta = (value: number | null, label: string) => {
    if (value != null && value !== 0) lines.push(`${label}: ${signed(value)}`);
  };
  delta(perk.delta_cost_energy, 'Энергия');
  delta(perk.delta_cost_mana, 'Мана');
  delta(perk.delta_cooldown, 'Откат');
  delta(perk.delta_level_requirement, 'Треб. уровень');
  const bonus = perkDamageBonusText(perk.damage_entries, skillHasDamage);
  if (bonus) lines.push(bonus);
  lines.push(...compactEffectLines(perk.effects).map((l) => l.text));
  return lines;
};

/** Effects match across base and resolved by the key skills-service merges them on. */
const effectKey = (e: EffectEntry) => `${e.effect_name}|${e.target_side ?? ''}|${e.attribute_key ?? ''}`;

/**
 * Every value of the skill as it stands with its level and perks, each marked
 * as written on the skill, changed by a perk, or added by one. A hit reads as
 * the damage the character would deal now (see utils/skillDamage).
 */
const skillValues = (
  skill: SkillWithPerks,
  resolved: ResolvedSkill | null,
  damage: DamageContext | null,
): { header: SkillValue[]; values: SkillValue[] } => {
  const header: SkillValue[] = [];
  const values: SkillValue[] = [];
  const stat = (label: string, base: number, total: number | undefined) => {
    const now = total ?? base;
    header.push({ label, value: String(now), change: now !== base ? 'changed' : 'base' });
  };
  stat('Энергия', skill.base.cost_energy, resolved?.cost_energy);
  stat('Мана', skill.base.cost_mana, resolved?.cost_mana);
  stat('Откат', skill.base.cooldown, resolved?.cooldown);

  // Perks add their damage to the base rows in place (FEAT-256), so rows line up by position.
  const baseHits = skill.base.damage_entries;
  const hits = resolved?.damage_entries ?? baseHits;
  if (hits.length > 0) {
    const parts = hits.map((hit) => {
      const now = damage ? entryDamageNow(hit, damage) : null;
      const side =
        hit.target_side && hit.target_side !== 'enemy' ? ` (${ruTargetSide(hit.target_side).toLowerCase()})` : '';
      return now ? `${now.amount} ${ruDamageType(now.type).toLowerCase()}${side}` : '…';
    });
    const changed = hits.some((hit, i) => !baseHits[i] || Number(baseHits[i].amount) !== Number(hit.amount));
    // The hit goes last in the row, where its number and type have room.
    header.push({ label: 'Урон', value: parts.join(' + '), change: changed ? 'changed' : 'base' });
  }

  const level = resolved?.level_requirement ?? skill.base.level_requirement;
  // The first level is everyone's: only a higher requirement is worth a line.
  if (level > 1)
    values.push({
      label: 'Требуемый уровень',
      value: String(level),
      change: level !== skill.base.level_requirement ? 'changed' : 'base',
    });

  const baseEffects = new Map(skill.base.effects.map((e) => [effectKey(e), e]));
  const changeOf = (e: EffectEntry): ValueChange => {
    const b = baseEffects.get(effectKey(e));
    if (!b) return 'added';
    return b.magnitude !== e.magnitude || b.duration !== e.duration ? 'changed' : 'base';
  };
  values.push(...skillPropertyLines(resolved?.effects ?? skill.base.effects, changeOf));
  return { header, values };
};

interface UseSkillPageArgs {
  /** The skill whose spread is open, or null. */
  skillId: number | null;
  characterId: number | null;
  /** Set to only glance at the skill (picture, name, description), with a line saying why, if any. */
  glance?: { note: string | null } | null;
  /** The character's damage, so a hit reads as what they would deal now; null until it is known. */
  damage?: DamageContext | null;
  onBack: () => void;
  onRefresh: () => void;
}

const useSkillPage = ({ skillId, characterId, glance = null, damage = null, onBack, onRefresh }: UseSkillPageArgs) => {
  const [skill, setSkill] = useState<SkillWithPerks | null>(null);
  const [resolved, setResolved] = useState<ResolvedSkill | null>(null);
  const [charState, setCharState] = useState<CharacterSkillState | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmingReset, setConfirmingReset] = useState(false);
  const [perkPage, setPerkPage] = useState(0);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  const glancing = glance !== null;
  const glanceNote = glance?.note ?? null;

  const loadAll = useCallback(async () => {
    if (skillId === null || characterId === null) return;
    setLoading(true);
    setError(null);
    try {
      if (glancing) {
        // Just reading: the skill as written, nothing of the character's in it.
        const skillRes = await axios.get<SkillWithPerks>(`/skills/${skillId}`);
        setSkill(skillRes.data);
        setResolved(null);
        setCharState(null);
        return;
      }
      const [skillRes, resolvedRes, charSkillsRes] = await Promise.all([
        axios.get<SkillWithPerks>(`/skills/${skillId}`),
        axios.get<ResolvedSkill>(`/skills/${skillId}/resolved`, { params: { character_id: characterId } }),
        axios.get<CharacterSkillState[]>(`/skills/characters/${characterId}/skills`),
      ]);
      setSkill(skillRes.data);
      setResolved(resolvedRes.data);
      setCharState(charSkillsRes.data.find((s) => s.skill_id === skillId) ?? null);
    } catch (err) {
      const msg = extractError(err, 'Ошибка загрузки навыка');
      setError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [skillId, characterId, glancing]);

  // A different skill starts clean: no stale card from the last one.
  useEffect(() => {
    setSkill(null);
    setResolved(null);
    setCharState(null);
    setConfirmingReset(false);
    setPerkPage(0);
    void loadAll();
  }, [loadAll]);

  const level = charState?.level ?? 0;
  const freePoints = charState?.free_perk_points ?? 0;

  const model: SkillPageModel | null = useMemo(() => {
    if (skillId === null) return null;
    if (!skill) {
      return {
        skillId,
        loading,
        error,
        title: '',
        image: null,
        description: null,
        level: 0,
        maxLevel: MAX_LEVEL,
        freePerkPoints: 0,
        header: [],
        values: [],
        upgrade: { label: '', enabled: false, busy: false },
        reset: { label: '', enabled: false },
        confirmingReset: false,
        perks: [],
        perkNote: null,
        perkPage: 0,
        glance: glancing,
        note: glanceNote,
      };
    }
    const selected = new Set(charState?.selected_perk_ids ?? []);
    const atMax = level >= MAX_LEVEL;
    const resetAt = charState?.reset_available_at ? parseServerDate(charState.reset_available_at)?.getTime() ?? NaN : null;
    const resetReady = !!charState && charState.level > 0 && (resetAt === null || resetAt <= now);
    const wait = countdown(charState?.reset_available_at ?? null, now);

    const perks: SkillPagePerk[] = (glancing ? [] : skill.perks).map((p) => ({
      id: p.id,
      name: p.name,
      description: p.description,
      changes: perkChanges(p, skill.base.damage_entries.length > 0),
      state: selected.has(p.id) ? 'selected' : !glancing && freePoints >= 1 ? 'available' : 'locked',
    }));

    return {
      skillId,
      loading,
      error,
      title: skill.name,
      image: toSameOriginMedia(skill.skill_image),
      description: skill.description,
      level,
      maxLevel: MAX_LEVEL,
      freePerkPoints: freePoints,
      ...(glancing ? { header: [], values: [] } : skillValues(skill, resolved, damage)),
      upgrade: {
        label: atMax
          ? 'Наивысший уровень'
          : freePoints > 0
            ? 'Сначала выберите перк'
            : busy
              ? 'Улучшаю…'
              : `Улучшить — ${Math.floor(skill.purchase_cost / 2)} опыта`,
        enabled: !glancing && !!charState && !atMax && freePoints === 0 && !busy,
        busy,
      },
      reset: {
        label: wait ? `Сброс через ${wait}` : charState && charState.level === 0 ? 'Сбрасывать нечего' : 'Сбросить навык',
        enabled: !glancing && resetReady && !busy,
      },
      confirmingReset,
      perks,
      perkNote: glancing
        ? glanceNote
          ? 'Перки и цифры навыка видны тому, кто его изучил.'
          : 'Цифры и перки навыка — на странице «Улучшить».'
        : freePoints > 0
          ? `Можно выбрать перк: ${freePoints}`
          : skill.perks.length < MIN_PERKS
            ? `Перков меньше ${MIN_PERKS} — пул ещё не собран`
            : null,
      perkPage,
      glance: glancing,
      note: glanceNote,
    };
  }, [skillId, skill, resolved, charState, loading, error, level, freePoints, busy, now, confirmingReset, perkPage, glancing, glanceNote, damage]);

  /** Runs a request that changes the skill, then reloads it and the tree's progress. */
  const act = useCallback(
    async (url: string, success: string, failure: string) => {
      setBusy(true);
      try {
        await axios.post(url);
        toast.success(success);
        await loadAll();
        onRefresh();
      } catch (err) {
        const msg = extractError(err, failure);
        setError(msg);
        toast.error(msg);
      } finally {
        setBusy(false);
      }
    },
    [loadAll, onRefresh],
  );

  const onAction = useCallback(
    (action: SkillPageAction) => {
      if (skillId === null || characterId === null) return;
      const base = `/skills/characters/${characterId}/skills/${skillId}`;
      switch (action.kind) {
        case 'back':
          onBack();
          return;
        case 'retry':
          void loadAll();
          return;
        case 'perkPage':
          setPerkPage(action.page);
          return;
        case 'reset':
          if (model?.reset.enabled) setConfirmingReset(true);
          return;
        case 'cancelReset':
          setConfirmingReset(false);
          return;
        case 'confirmReset':
          setConfirmingReset(false);
          void act(`${base}/reset`, 'Навык сброшен', 'Ошибка сброса навыка');
          return;
        case 'upgrade':
          if (model?.upgrade.enabled) void act(`${base}/upgrade`, 'Навык улучшен!', 'Ошибка улучшения навыка');
          return;
        case 'pick':
          if (!busy && freePoints >= 1) void act(`${base}/perks/${action.perkId}`, 'Перк выбран!', 'Ошибка выбора перка');
      }
    },
    [skillId, characterId, onBack, loadAll, model, act, busy, freePoints],
  );

  return { model, onAction };
};

export default useSkillPage;
