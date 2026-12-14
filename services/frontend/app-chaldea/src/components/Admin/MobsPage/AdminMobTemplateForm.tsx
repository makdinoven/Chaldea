import { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { useAppDispatch, useAppSelector } from '../../../redux/store';
import {
  createMobTemplate,
  updateMobTemplate,
  selectMobsSaving,
} from '../../../redux/slices/mobsSlice';
import { NPC_CLASSES, NPC_SEXES } from '../../../constants/npc';
import type { MobTemplateCreatePayload, MobUniqueState } from '../../../api/mobs';
import { resetUniqueMob } from '../../../api/world';
import { apiErrorMessage } from '../../../api/errors';
import { formatServerDateTime } from '../../../types/quests';
import { effectiveStat, STAT_CAP_SHORT } from '../../../utils/statCaps';
import { classGrowthText, levelResourceBonus } from '../../../utils/resourceGrowth';
import { useDirtyReport } from '../ExpandableList/useDirtyReport';

interface AdminMobTemplateFormProps {
  editingId: number | null;
  /** FEAT-210: called after a successful save (the form stays open after an update) */
  onSaved: (id: number, created: boolean) => void;
  onCancel: () => void;
  /** FEAT-210: unsaved-changes flag for the panel guard */
  onDirtyChange?: (dirty: boolean) => void;
}

const STAT_KEYS = [
  { key: 'strength', label: 'Сила' },
  { key: 'agility', label: 'Ловкость' },
  { key: 'intelligence', label: 'Интеллект' },
  { key: 'endurance', label: 'Выносливость' },
  { key: 'health', label: 'Здоровье' },
  { key: 'mana', label: 'Мана' },
  { key: 'energy', label: 'Энергия' },
  { key: 'stamina', label: 'Стамина' },
  { key: 'charisma', label: 'Харизма' },
  { key: 'luck', label: 'Удача' },
] as const;

/**
 * A mob starts at zero in every stat — unlike player characters and NPCs it has
 * no subrace preset to build on. Everything it has is bought with the
 * POINTS_PER_LEVEL points its level grants.
 */
const DEFAULT_ATTRIBUTES: Record<string, number> = Object.fromEntries(
  STAT_KEYS.map(({ key }) => [key, 0]),
);

const POINTS_PER_LEVEL = 10;

interface FormData {
  name: string;
  description: string;
  tier: 'normal' | 'elite' | 'boss';
  level: number;
  id_class: number;
  sex: 'male' | 'female' | 'genderless';
  base_attributes: Record<string, number>;
  xp_reward: number;
  gold_reward: number;
  respawn_enabled: boolean;
  respawn_seconds: number | null;
  /** FEAT-227: one in the world — once killed it never comes back (default on for a boss) */
  is_unique: boolean;
}

const INITIAL_FORM: FormData = {
  name: '',
  description: '',
  tier: 'normal',
  level: 1,
  id_class: 1,
  sex: 'genderless',
  base_attributes: { ...DEFAULT_ATTRIBUTES },
  xp_reward: 0,
  gold_reward: 0,
  respawn_enabled: false,
  respawn_seconds: null,
  is_unique: false,
};

const DERIVED_STAT_LABELS: Record<string, string> = {
  max_health: 'Макс. здоровье',
  max_mana: 'Макс. мана',
  max_energy: 'Макс. энергия',
  max_stamina: 'Макс. выносливость',
  damage: 'Урон',
  dodge: 'Уклонение',
  critical_hit_chance: 'Шанс крита',
  critical_damage: 'Крит. урон',
  res_physical: 'Физ. защита',
  res_catting: 'Защ. реж.',
  res_crushing: 'Защ. дроб.',
  res_piercing: 'Защ. кол.',
  res_magic: 'Маг. защита',
  res_fire: 'Защ. огонь',
  res_ice: 'Защ. лёд',
  res_watering: 'Защ. вода',
  res_electricity: 'Защ. электр.',
  res_wind: 'Защ. ветер',
  res_sainting: 'Защ. свет',
  res_damning: 'Защ. тьма',
  res_effects: 'Сопр. эффектам',
};

const PREVIEW_RESOURCE_KEYS = ['max_health', 'max_mana', 'max_energy', 'max_stamina'] as const;
const PREVIEW_COMBAT_KEYS = ['damage', 'dodge', 'critical_hit_chance', 'critical_damage'] as const;
const PREVIEW_RESISTANCE_KEYS = [
  'res_physical', 'res_catting', 'res_crushing', 'res_piercing',
  'res_magic', 'res_fire', 'res_ice', 'res_watering',
  'res_electricity', 'res_wind', 'res_sainting', 'res_damning', 'res_effects',
] as const;

// Mirrors character-attributes-service `compute_derived_stats` (FEAT-195:
// every stat goes through `effectiveStat`, resource pools are floored).
// `damage` is a pure flat bonus since FEAT-167 — the class main attribute is
// added by the battle engine, not stored — so a fresh template starts at 0.
// FEAT-196: resource maxima also get level × class rate (outside the cap).
const computeDerivedStats = (base: Record<string, number>, level: number, classId: number) => {
  const eff = (key: string): number => effectiveStat(base[key] ?? 0);
  const str = eff('strength');
  const agi = eff('agility');
  const int = eff('intelligence');
  const end = eff('endurance');
  const luck = eff('luck');

  return {
    max_health: 100 + Math.floor(eff('health') * 10) + levelResourceBonus('health', classId, level),
    max_mana: 75 + Math.floor(eff('mana') * 10) + levelResourceBonus('mana', classId, level),
    max_energy: 50 + Math.floor(eff('energy') * 5) + levelResourceBonus('energy', classId, level),
    max_stamina: 100 + Math.floor(eff('stamina') * 5) + levelResourceBonus('stamina', classId, level),
    damage: 0,
    dodge: 5.0 + agi * 0.1 + luck * 0.1,
    critical_hit_chance: 20.0 + luck * 0.1,
    critical_damage: 125.0,
    res_physical: str * 0.1,
    res_catting: str * 0.1,
    res_crushing: str * 0.1,
    res_piercing: str * 0.1,
    res_magic: int * 0.1,
    res_fire: int * 0.1,
    res_ice: int * 0.1,
    res_watering: int * 0.1,
    res_electricity: int * 0.1,
    res_wind: int * 0.1,
    res_sainting: int * 0.1,
    res_damning: int * 0.1,
    res_effects: end * 0.2 + luck * 0.1,
  };
};

const AdminMobTemplateForm = ({ editingId, onSaved, onCancel, onDirtyChange }: AdminMobTemplateFormProps) => {
  const dispatch = useAppDispatch();
  const saving = useAppSelector(selectMobsSaving);

  const [form, setForm] = useState<FormData>(INITIAL_FORM);
  const [avatarFile, setAvatarFile] = useState<File | null>(null);
  const [avatarPreview, setAvatarPreview] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  /** FEAT-227: death state of a unique template (null = alive / not unique) */
  const [uniqueState, setUniqueState] = useState<MobUniqueState | null>(null);
  /** FEAT-227: the admin touched «Уникальный» on a new template — the tier no longer drives it */
  const [uniqueTouched, setUniqueTouched] = useState(false);
  const [reviving, setReviving] = useState(false);
  /** bumped after «Воскресить» — re-reads the template */
  const [reloadSeq, setReloadSeq] = useState(0);
  // FEAT-210: baseline for the unsaved-changes check (loaded template / empty create form)
  const [snapshot, setSnapshot] = useState<string>(JSON.stringify(INITIAL_FORM));

  const isDirty = !loadingDetail && (JSON.stringify(form) !== snapshot || avatarFile !== null);
  useDirtyReport(isDirty, onDirtyChange);

  const derivedStats = useMemo(
    () => computeDerivedStats(form.base_attributes, Number(form.level) || 0, Number(form.id_class)),
    [form.base_attributes, form.level, form.id_class],
  );

  const totalPoints = Math.max(0, Number(form.level) || 0) * POINTS_PER_LEVEL;
  const spentPoints = useMemo(
    () => STAT_KEYS.reduce(
      (sum, { key }) => sum + Math.max(0, Number(form.base_attributes[key] ?? 0)),
      0,
    ),
    [form.base_attributes],
  );
  const remainingPoints = totalPoints - spentPoints;
  const growthText = classGrowthText(Number(form.id_class));

  const renderPreviewGroup = (title: string, keys: readonly string[], stats: Record<string, number>) => (
    <div className="flex flex-col gap-2">
      <h4 className="text-white/70 text-xs font-medium uppercase tracking-wide">{title}</h4>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
        {keys.map((key) => {
          const val = stats[key];
          if (val === undefined) return null;
          const formatted = Number.isInteger(val) ? String(val) : val.toFixed(1);
          return (
            <div key={key} className="flex flex-col gap-0.5">
              <span className="text-white/50 text-[10px] uppercase truncate" title={DERIVED_STAT_LABELS[key] || key}>
                {DERIVED_STAT_LABELS[key] || key}
              </span>
              <span className="text-white/80 text-sm">{formatted}</span>
            </div>
          );
        })}
      </div>
    </div>
  );

  useEffect(() => {
    if (editingId) {
      setLoadingDetail(true);
      axios.get(`/characters/admin/mob-templates/${editingId}`)
        .then((res) => {
          const t = res.data;
          const loaded: FormData = {
            name: t.name || '',
            description: t.description || '',
            tier: t.tier || 'normal',
            level: t.level || 1,
            id_class: t.id_class || 1,
            sex: t.sex || 'genderless',
            base_attributes: t.base_attributes || { ...DEFAULT_ATTRIBUTES },
            xp_reward: t.xp_reward || 0,
            gold_reward: t.gold_reward || 0,
            respawn_enabled: t.respawn_enabled ?? false,
            respawn_seconds: t.respawn_seconds ?? null,
            is_unique: t.is_unique ?? t.tier === 'boss',
          };
          setUniqueState(t.unique_state ?? null);
          setForm(loaded);
          setSnapshot(JSON.stringify(loaded));
          if (t.avatar) {
            setAvatarPreview(t.avatar);
          }
        })
        .catch((err) => {
          toast.error(apiErrorMessage(err, 'Не удалось загрузить данные шаблона'));
        })
        .finally(() => setLoadingDetail(false));
    }
  }, [editingId, reloadSeq]);

  /** FEAT-227: lift the death of a unique mob (it is not placed back automatically) */
  const handleRevive = async () => {
    if (!editingId) return;
    if (
      !window.confirm(
        `Воскресить «${form.name}»? Смерть снимется, моба снова можно будет разместить — сам он не появится.`,
      )
    ) {
      return;
    }
    setReviving(true);
    try {
      await resetUniqueMob(editingId);
      toast.success('Моб воскрешён — разместите его заново');
      setReloadSeq((n) => n + 1);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось воскресить моба'));
    } finally {
      setReviving(false);
    }
  };

  const handleChange = (
    e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>,
  ) => {
    const { name, value, type } = e.target;
    if (type === 'checkbox') {
      const checked = (e.target as HTMLInputElement).checked;
      if (name === 'is_unique') setUniqueTouched(true);
      setForm((prev) => ({ ...prev, [name]: checked }));
      return;
    }
    // FEAT-227: a new template follows the tier until «Уникальный» is touched (boss = unique by default)
    if (name === 'tier' && !editingId && !uniqueTouched) {
      setForm((prev) => ({ ...prev, tier: value as FormData['tier'], is_unique: value === 'boss' }));
      return;
    }
    setForm((prev) => ({
      ...prev,
      [name]: type === 'number' ? (value === '' ? 0 : Number(value)) : value,
    }));
  };

  const handleAttrChange = (key: string, value: string) => {
    setForm((prev) => ({
      ...prev,
      base_attributes: {
        ...prev.base_attributes,
        [key]: value === '' ? 0 : Number(value),
      },
    }));
  };

  const handleAvatarFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setAvatarFile(file);
    setAvatarPreview(URL.createObjectURL(file));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.name.trim()) {
      toast.error('Имя моба обязательно');
      return;
    }
    if (form.level < 1) {
      toast.error('Уровень должен быть не менее 1');
      return;
    }

    const payload: MobTemplateCreatePayload = {
      name: form.name,
      description: form.description,
      tier: form.tier,
      level: form.level,
      id_class: form.id_class,
      sex: form.sex,
      base_attributes: form.base_attributes,
      xp_reward: form.xp_reward,
      gold_reward: form.gold_reward,
      respawn_enabled: form.respawn_enabled,
      respawn_seconds: form.respawn_enabled ? form.respawn_seconds : null,
      is_unique: form.is_unique,
    };

    try {
      let templateId = editingId;
      if (editingId) {
        await dispatch(updateMobTemplate({ id: editingId, payload })).unwrap();
      } else {
        const result = await dispatch(createMobTemplate(payload)).unwrap();
        templateId = result.id;
      }

      // Upload avatar if file selected
      if (avatarFile && templateId) {
        try {
          const formData = new FormData();
          formData.append('mob_template_id', String(templateId));
          formData.append('file', avatarFile);
          await axios.post('/photo/change_mob_avatar', formData);
        } catch {
          toast.error('Шаблон сохранён, но не удалось загрузить аватар');
        }
      }

      // Re-baseline: the form stays open after an update
      setSnapshot(JSON.stringify(form));
      setAvatarFile(null);
      if (templateId) onSaved(templateId, !editingId);
    } catch {
      // Error already shown by thunk
    }
  };

  if (loadingDetail) {
    return (
      <div className="gray-bg p-6 flex items-center justify-center">
        <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <form className="gray-bg p-4 sm:p-6 flex flex-col gap-5 min-w-0" onSubmit={handleSubmit}>
      {/* Basic fields */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 sm:gap-5">
        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Имя</span>
          <input name="name" value={form.name} onChange={handleChange} required className="input-underline" />
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Тип</span>
          <select name="tier" value={form.tier} onChange={handleChange} className="input-underline">
            <option value="normal" className="bg-site-dark text-white">Обычный</option>
            <option value="elite" className="bg-site-dark text-white">Элитный</option>
            <option value="boss" className="bg-site-dark text-white">Босс</option>
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Уровень</span>
          <input type="number" name="level" value={form.level} onChange={handleChange} min={1} className="input-underline" />
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Класс</span>
          <select name="id_class" value={form.id_class} onChange={handleChange} className="input-underline">
            {NPC_CLASSES.map((c) => (
              <option key={c.value} value={c.value} className="bg-site-dark text-white">{c.label}</option>
            ))}
          </select>
          <span className="text-white/30 text-[10px] mt-0.5">
            {form.id_class === 1 && 'Урон от Силы'}
            {form.id_class === 2 && 'Урон от Ловкости'}
            {form.id_class === 3 && 'Урон от Интеллекта'}
          </span>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Пол</span>
          <select name="sex" value={form.sex} onChange={handleChange} className="input-underline">
            {NPC_SEXES.map((s) => (
              <option key={s.value} value={s.value} className="bg-site-dark text-white">{s.label}</option>
            ))}
          </select>
        </label>

        {/* Avatar upload */}
        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Аватар</span>
          <div className="flex items-center gap-3">
            {avatarPreview && (
              <img
                src={avatarPreview}
                alt="Превью"
                className="w-12 h-12 rounded-full object-cover shrink-0 border border-white/20"
              />
            )}
            <input
              type="file"
              accept="image/*"
              onChange={handleAvatarFile}
              className="text-sm text-white/70 file:mr-3 file:py-1.5 file:px-4 file:rounded file:border-0 file:text-sm file:bg-white/10 file:text-white/70 hover:file:bg-white/20 file:cursor-pointer"
            />
          </div>
        </label>
      </div>

      {/* Description */}
      <label className="flex flex-col gap-1">
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Описание</span>
        <textarea name="description" value={form.description} onChange={handleChange} rows={3} className="textarea-bordered" />
      </label>

      {/* Rewards */}
      <div>
        <h3 className="text-white text-sm font-medium uppercase tracking-[0.06em] mb-3">Награды</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <label className="flex flex-col gap-1">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Опыт (XP)</span>
            <input type="number" name="xp_reward" value={form.xp_reward} onChange={handleChange} min={0} className="input-underline" />
          </label>
        </div>
      </div>

      {/* Base attributes */}
      <div>
        <h3 className="text-white text-sm font-medium uppercase tracking-[0.06em] mb-3">Базовые атрибуты</h3>

        {/* Stat points counter */}
        <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-card px-4 py-3 text-sm mb-4 ${
          remainingPoints < 0 ? 'bg-yellow-500/10 border border-yellow-500/30' : 'bg-white/[0.05]'
        }`}>
          <span className="text-white font-medium">
            Очки статов: {spentPoints} / {totalPoints}
          </span>
          {remainingPoints >= 0 ? (
            <span className="text-white/50">(осталось: {remainingPoints})</span>
          ) : (
            <span className="text-yellow-400 font-medium">
              Превышен лимит на {Math.abs(remainingPoints)}!
            </span>
          )}
          <span className="text-white/40 text-xs">
            {POINTS_PER_LEVEL} очков за уровень, стартовые статы моба — 0
          </span>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3 sm:gap-4">
          {STAT_KEYS.map(({ key, label }) => (
            <label key={key} className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">{label}</span>
              <input
                type="number"
                value={form.base_attributes[key] ?? 0}
                onChange={(e) => handleAttrChange(key, e.target.value)}
                min={0}
                className="input-underline"
              />
            </label>
          ))}
        </div>
      </div>

      {/* Derived stats preview */}
      <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
        <h3 className="gold-text text-sm font-medium uppercase tracking-[0.06em]">
          Расчётные характеристики (предпросмотр)
        </h3>
        <p className="text-white/50 text-xs leading-snug">
          Убывающая отдача характеристик: {STAT_CAP_SHORT}.
          {growthText && ` Ресурсы с учётом роста по классу. ${growthText}.`}
        </p>
        {renderPreviewGroup('Ресурсы', PREVIEW_RESOURCE_KEYS, derivedStats)}
        {renderPreviewGroup('Боевые', PREVIEW_COMBAT_KEYS, derivedStats)}
        {renderPreviewGroup('Сопротивления', PREVIEW_RESISTANCE_KEYS, derivedStats)}
      </div>

      {/* Respawn */}
      <div>
        <h3 className="text-white text-sm font-medium uppercase tracking-[0.06em] mb-3">Респавн</h3>
        <div className="flex flex-col sm:flex-row items-start sm:items-center gap-4">
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              name="respawn_enabled"
              checked={form.respawn_enabled}
              onChange={handleChange}
              className="w-4 h-4 accent-gold"
            />
            <span className="text-white text-sm">Включить респавн</span>
          </label>
          {form.respawn_enabled && (
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Таймер (сек)</span>
              <input
                type="number"
                value={form.respawn_seconds ?? ''}
                onChange={(e) => setForm((prev) => ({
                  ...prev,
                  respawn_seconds: e.target.value === '' ? null : Number(e.target.value),
                }))}
                min={0}
                className="input-underline w-[140px]"
                placeholder="300"
              />
            </label>
          )}
        </div>
      </div>

      {/* FEAT-227: unique mob */}
      <div className={`flex flex-col gap-2 rounded-card p-3 sm:p-4 ${form.is_unique ? 'border border-gold/40 bg-gold/[0.06]' : 'bg-white/[0.03]'}`}>
        <label className="flex items-start gap-2 cursor-pointer select-none">
          <input
            type="checkbox"
            name="is_unique"
            checked={form.is_unique}
            onChange={handleChange}
            className="w-4 h-4 mt-0.5 accent-gold shrink-0"
          />
          <span className="text-white text-sm">Уникальный — единственный в мире</span>
        </label>
        <span className="text-white/40 text-xs leading-snug">
          Убитый уникальный моб больше не появляется — ни респавном, ни шансом, ни в стае, ни ручным размещением, пока
          его не воскресят здесь или в разделе «Мир». Живым он может быть только в одном месте. Его гибель — событие
          мира (летопись, условия диалогов и заданий). Боссы уникальны по умолчанию; подземелья, налёты на караваны и
          морские монстры флаг не учитывают.
        </span>
        {editingId && form.is_unique && (
          uniqueState?.dead ? (
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-4">
              <span className="text-site-red text-sm break-words min-w-0">
                Убит
                {formatServerDateTime(uniqueState.killed_at, true) ? ` ${formatServerDateTime(uniqueState.killed_at, true)}` : ''}
                {uniqueState.killer_names.length > 0 ? ` — ${uniqueState.killer_names.join(', ')}` : ''}
              </span>
              <button
                type="button"
                onClick={() => void handleRevive()}
                disabled={reviving}
                className="btn-line !w-auto !px-5 !py-1.5 !text-xs self-start sm:self-auto shrink-0 disabled:opacity-50"
              >
                {reviving ? 'Воскрешение...' : 'Воскресить'}
              </button>
            </div>
          ) : (
            <span className="text-stat-energy text-sm">Жив</span>
          )
        )}
      </div>

      {/* Buttons */}
      <div className="flex flex-col sm:flex-row gap-3 sm:gap-4 pt-2">
        <button type="submit" disabled={saving} className="btn-blue !text-base !px-8 !py-2 disabled:opacity-50">
          {saving ? 'Сохранение...' : editingId ? 'Сохранить' : 'Создать'}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="btn-line !w-auto !px-8"
        >
          Отмена
        </button>
      </div>
    </form>
  );
};

export default AdminMobTemplateForm;
