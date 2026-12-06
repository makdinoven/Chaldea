import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { Pencil } from 'lucide-react';
import {
  createSeaShipClass,
  fetchSeaShipClasses,
  seaAdminError,
  seaRangeText,
  SEA_LIMITS,
  updateSeaShipClass,
  type SeaLimitKey,
} from '../../../api/seaAdmin';
import type { SeaShipClass, SeaShipClassInput } from '../../../types/seaAdmin';
import { FIELD, LABEL } from '../../pages/EpisodesPage/EpisodeFormModal';

/*
  FEAT-217 — «Классы кораблей» (A1–A3): what the NPC «Владелец порта» sells.
  Stats are copied onto a ship at purchase; price, repair price and minimal crew are read live.
  No delete — a class is switched off with «Продаётся».
*/

type NumKey =
  | 'price'
  | 'hull_max'
  | 'capacity'
  | 'crew_slots'
  | 'min_crew'
  | 'cargo_capacity'
  | 'zone_minutes'
  | 'repair_price_per_point'
  | 'sort_order';

const NUM_FIELDS: { key: NumKey; label: string; hint: string }[] = [
  { key: 'price', label: 'Цена, марок', hint: 'Платится в казну региона порта (с налогом)' },
  { key: 'hull_max', label: 'Прочность корпуса', hint: 'Корпус = 0 — корабль тонет' },
  { key: 'capacity', label: 'Мест для пассажиров', hint: 'Билетов на рейс' },
  { key: 'crew_slots', label: 'Мест для матросов', hint: 'Игроки-матросы в команде' },
  { key: 'min_crew', label: 'Минимальная команда', hint: 'Вместе с капитаном; нехватку закрывают НПС-матросы' },
  { key: 'cargo_capacity', label: 'Трюм, караванов', hint: 'Сколько караванов берёт за рейс' },
  { key: 'zone_minutes', label: 'Время на зону, мин', hint: 'Скорость корабля' },
  { key: 'repair_price_per_point', label: 'Ремонт за единицу, марок', hint: 'Полный ремонт = недостающая прочность × цена' },
  { key: 'sort_order', label: 'Порядок', hint: 'Меньше — выше в списке у Владельца порта' },
];

const CODE_RE = /^[a-z0-9_]{2,32}$/;
const URL_MAX = 512;

const EMPTY: SeaShipClassInput = {
  code: '',
  name: '',
  price: 1000,
  hull_max: 100,
  capacity: 4,
  crew_slots: 2,
  min_crew: 1,
  cargo_capacity: 1,
  zone_minutes: 10,
  repair_price_per_point: 5,
  deck_image_url: null,
  sort_order: 0,
  is_active: true,
};

const CARD = 'bg-site-bg backdrop-blur-sm rounded-card border border-white/[0.07] p-4 sm:p-5 flex flex-col gap-4 min-w-0';

const money = (n: number) => n.toLocaleString('ru-RU');

interface ClassFormProps {
  cls?: SeaShipClass;
  canSave: boolean;
  onSaved: (cls: SeaShipClass) => void;
  onCancel: () => void;
}

const ClassForm = ({ cls, canSave, onSaved, onCancel }: ClassFormProps) => {
  const base: SeaShipClassInput = cls ?? EMPTY;
  const [code, setCode] = useState(base.code);
  const [name, setName] = useState(base.name);
  const [image, setImage] = useState(base.deck_image_url ?? '');
  const [isActive, setIsActive] = useState(base.is_active);
  const [nums, setNums] = useState<Record<NumKey, string>>(
    () => Object.fromEntries(NUM_FIELDS.map(({ key }) => [key, String(base[key])])) as Record<NumKey, string>,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const validate = (): string | null => {
    if (!CODE_RE.test(code.trim())) return 'Код: 2–32 символа, только строчные латинские буквы, цифры и «_»';
    const trimmed = name.trim();
    if (trimmed.length < 1 || trimmed.length > 100) return 'Название: от 1 до 100 символов';
    if (image.trim().length > URL_MAX) return `Ссылка на картинку: не длиннее ${URL_MAX} символов`;
    for (const { key } of NUM_FIELDS) {
      const raw = nums[key].trim();
      const value = Number(raw);
      const [min, max] = SEA_LIMITS[key as SeaLimitKey];
      if (raw === '' || !Number.isInteger(value) || value < min || value > max) return `Неверное значение: ${seaRangeText(key)}`;
    }
    return null;
  };

  const submit = async () => {
    const problem = validate();
    if (problem) {
      setError(problem);
      return;
    }
    setError(null);
    setSaving(true);
    const body: SeaShipClassInput = {
      code: code.trim(),
      name: name.trim(),
      deck_image_url: image.trim() || null,
      is_active: isActive,
      ...(Object.fromEntries(NUM_FIELDS.map(({ key }) => [key, Number(nums[key])])) as Record<NumKey, number>),
    };
    try {
      const saved = cls ? await updateSeaShipClass(cls.id, body) : await createSeaShipClass(body);
      toast.success(cls ? `Класс «${saved.name}» сохранён` : `Класс «${saved.name}» создан`);
      onSaved(saved);
    } catch (e) {
      const message = seaAdminError(e, 'Не удалось сохранить класс корабля');
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <label className="flex flex-col gap-1.5 min-w-0">
          <span className={LABEL}>Название</span>
          <input
            value={name}
            maxLength={100}
            disabled={!canSave}
            onChange={(e) => setName(e.target.value)}
            placeholder="Например, «Шлюп»"
            className={FIELD}
          />
        </label>
        <label className="flex flex-col gap-1.5 min-w-0">
          <span className={LABEL}>Код</span>
          <input
            value={code}
            maxLength={32}
            disabled={!canSave}
            onChange={(e) => setCode(e.target.value.toLowerCase())}
            placeholder="sloop"
            className={FIELD}
          />
          <span className="text-white/40 text-xs">Латиница, цифры и «_», уникальный</span>
        </label>
        {NUM_FIELDS.map(({ key, label, hint }) => (
          <label key={key} className="flex flex-col gap-1.5 min-w-0">
            <span className={LABEL}>{label}</span>
            <input
              type="number"
              inputMode="numeric"
              min={SEA_LIMITS[key][0]}
              max={SEA_LIMITS[key][1]}
              step={1}
              value={nums[key]}
              disabled={!canSave}
              onChange={(e) => setNums((prev) => ({ ...prev, [key]: e.target.value }))}
              className={FIELD}
            />
            <span className="text-white/40 text-xs">
              {hint} ({SEA_LIMITS[key][0].toLocaleString('ru-RU')}–{SEA_LIMITS[key][1].toLocaleString('ru-RU')})
            </span>
          </label>
        ))}
        <label className="flex flex-col gap-1.5 min-w-0 sm:col-span-2">
          <span className={LABEL}>Картинка палубы (ссылка)</span>
          <input
            value={image}
            maxLength={URL_MAX}
            disabled={!canSave}
            onChange={(e) => setImage(e.target.value)}
            placeholder="https://… (необязательно)"
            className={FIELD}
          />
          <span className="text-white/40 text-xs">Ставится на локацию-палубу купленного корабля</span>
        </label>
      </div>
      <label className="flex items-start gap-2 text-white/85 text-sm cursor-pointer">
        <input
          type="checkbox"
          checked={isActive}
          disabled={!canSave}
          onChange={(e) => setIsActive(e.target.checked)}
          className="w-4 h-4 mt-0.5 shrink-0 accent-gold"
        />
        <span>
          Продаётся
          <span className="block text-white/40 text-xs">Снятый с продажи класс не удаляется — купленные корабли остаются</span>
        </span>
      </label>
      {error && <p className="text-site-red text-sm">{error}</p>}
      <div className="flex flex-col sm:flex-row gap-2 sm:justify-end">
        <button type="button" onClick={onCancel} disabled={saving} className="btn-line w-full sm:w-auto">
          Отмена
        </button>
        {canSave && (
          <button type="button" onClick={() => void submit()} disabled={saving} className="btn-blue w-full sm:w-auto">
            {saving ? 'Сохранение…' : cls ? 'Сохранить' : 'Создать класс'}
          </button>
        )}
      </div>
    </div>
  );
};

interface ShipClassesCardProps {
  canUpdate: boolean;
}

/** Admin: ship classes for sale (FEAT-217 A1–A3). */
const ShipClassesCard = ({ canUpdate }: ShipClassesCardProps) => {
  const [classes, setClasses] = useState<SeaShipClass[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | 'new' | null>(null);

  const load = useCallback(() => {
    fetchSeaShipClasses()
      .then((rows) => {
        setClasses(rows);
        setError(null);
      })
      .catch((e) => setError(seaAdminError(e, 'Не удалось загрузить классы кораблей')));
  }, []);

  useEffect(load, [load]);

  const onSaved = (saved: SeaShipClass) => {
    setClasses((prev) => {
      const list = prev ?? [];
      const next = list.some((c) => c.id === saved.id) ? list.map((c) => (c.id === saved.id ? saved : c)) : [...list, saved];
      return [...next].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
    });
    setEditing(null);
  };

  return (
    <section className={CARD}>
      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 className="gold-text text-lg font-medium uppercase tracking-[0.06em]">Классы кораблей</h2>
          <p className="text-white/50 text-sm max-w-2xl">
            Их продаёт НПС «Владелец порта». Вместимость, трюм, скорость и корпус копируются на корабль при покупке;
            цена, ремонт и минимальная команда берутся из класса всегда.
          </p>
        </div>
        {canUpdate && editing !== 'new' && (
          <button type="button" onClick={() => setEditing('new')} className="btn-blue !w-full sm:!w-auto !px-6 shrink-0">
            Новый класс
          </button>
        )}
      </div>

      {editing === 'new' && (
        <div className="rounded-card gold-outline relative p-3 sm:p-4">
          <ClassForm canSave={canUpdate} onSaved={onSaved} onCancel={() => setEditing(null)} />
        </div>
      )}

      {error && (
        <div className="flex flex-col items-start gap-2">
          <p className="text-site-red text-sm">{error}</p>
          <button type="button" className="btn-line !text-sm" onClick={load}>
            Повторить
          </button>
        </div>
      )}
      {!classes && !error && <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />}
      {classes?.length === 0 && <p className="text-white/40 text-sm italic">Классов пока нет — корабли не продаются.</p>}

      {classes && classes.length > 0 && (
        <ul className="flex flex-col gap-2">
          {classes.map((c) =>
            editing === c.id ? (
              <li key={c.id} className="rounded-card gold-outline relative p-3 sm:p-4">
                <ClassForm cls={c} canSave={canUpdate} onSaved={onSaved} onCancel={() => setEditing(null)} />
              </li>
            ) : (
              <li
                key={c.id}
                className={`flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-4 rounded-card border border-white/[0.07] bg-white/[0.03] p-3 min-w-0 ${
                  c.is_active ? '' : 'opacity-60'
                }`}
              >
                <div className="flex flex-col min-w-0 sm:w-48 shrink-0">
                  <span className="text-white/90 text-sm break-words">
                    {c.name} <span className="text-white/40 text-xs">· {c.code}</span>
                  </span>
                  <span className={`text-xs ${c.is_active ? 'text-stat-energy' : 'text-white/50'}`}>
                    {c.is_active ? 'Продаётся' : 'Снят с продажи'}
                  </span>
                </div>
                <span className="text-white/70 text-xs sm:text-sm flex-1 min-w-0 break-words">
                  {money(c.price)} марок · корпус {money(c.hull_max)} · пассажиров {c.capacity} · матросов {c.crew_slots}{' '}
                  (мин. команда {c.min_crew}) · трюм {c.cargo_capacity} · {c.zone_minutes} мин/зона · ремонт{' '}
                  {money(c.repair_price_per_point)}/ед.
                </span>
                {canUpdate && (
                  <button
                    type="button"
                    onClick={() => setEditing(c.id)}
                    className="self-start sm:self-center flex items-center gap-1.5 text-sm text-white/60 hover:text-gold transition-colors"
                  >
                    <Pencil size={14} />
                    Изменить
                  </button>
                )}
              </li>
            ),
          )}
        </ul>
      )}
    </section>
  );
};

export default ShipClassesCard;
