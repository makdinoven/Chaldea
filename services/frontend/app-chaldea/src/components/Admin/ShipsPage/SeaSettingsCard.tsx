import { useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import {
  fetchHiddenRegionOptions,
  fetchSeaSettings,
  saveSeaSettings,
  seaAdminError,
  seaRangeText,
  SEA_LIMITS,
  type SeaRegionOption,
} from '../../../api/seaAdmin';
import type { SeaSettings } from '../../../types/seaAdmin';
import { FIELD, LABEL } from '../../pages/EpisodesPage/EpisodeFormModal';

/** Numeric inputs; the deck region (select) and the harbour switch (checkbox) are handled separately. */
type SettingKey = Exclude<keyof SeaSettings, 'player_deck_region_id' | 'pirate_skip_harbour_zones'>;

interface FieldDef {
  key: SettingKey;
  label: string;
  hint: string;
  step: number;
}

const GROUPS: { title: string; note?: string; fields: FieldDef[] }[] = [
  {
    title: 'Плавание',
    fields: [
      {
        key: 'sailor_post_min_chars',
        label: 'Длина поста матроса, символов',
        hint: 'Сколько нужно отписать на палубе до отплытия, чтобы проезд матросом засчитался (без HTML)',
        step: 1,
      },
      {
        key: 'stowaway_base_pct',
        label: 'Шанс поймать зайца, %',
        hint: 'Базовый шанс команды заметить безбилетника; скрытность персонажа его снижает',
        step: 0.01,
      },
      {
        key: 'stowaway_wanted_points',
        label: 'Очки розыска за пойманного зайца',
        hint: 'Преступление «безбилетный проезд» в крае порта',
        step: 1,
      },
      {
        key: 'path_max_zones',
        label: 'Предел зон на один участок',
        hint: 'Ограничение поиска пути и длины ручного пути между двумя портами',
        step: 1,
      },
    ],
  },
  {
    title: 'Шторма',
    note: 'Шанс появления шторма задаётся для каждого моря на вкладке «Погода».',
    fields: [
      { key: 'storm_min_minutes', label: 'Шторм длится от, мин', hint: 'Нижняя граница случайной длительности', step: 1 },
      { key: 'storm_max_minutes', label: 'Шторм длится до, мин', hint: 'Не меньше нижней границы', step: 1 },
      {
        key: 'storm_move_pct',
        label: 'Шанс сместиться, %',
        hint: 'Когда время шторма выходит, он может перейти в соседнюю зону того же моря и начаться заново',
        step: 0.01,
      },
      { key: 'storm_max_moves', label: 'Смещений за жизнь шторма', hint: 'Сколько раз один шторм может перейти в соседнюю зону', step: 1 },
      {
        key: 'storm_slow_mult',
        label: 'Замедление в шторм, раз',
        hint: 'Во сколько раз дольше корабль проходит зону шторма',
        step: 0.01,
      },
      {
        key: 'storm_drift_pct',
        label: 'Шанс сноса с курса, %',
        hint: 'При входе в зону шторма корабль может отнести в соседнюю зону',
        step: 0.01,
      },
      {
        key: 'storm_hp_pct',
        label: 'Урон здоровью, % от максимума',
        hint: 'Один раз при входе в зону шторма; здоровье не падает ниже 1',
        step: 0.01,
      },
      {
        key: 'storm_stamina_pct',
        label: 'Урон выносливости, % от максимума',
        hint: 'Один раз при входе в зону шторма',
        step: 0.01,
      },
      {
        key: 'storm_postpone_minutes',
        label: 'Перенос отплытия, мин',
        hint: 'На сколько откладывается отплытие, пока над портом шторм',
        step: 1,
      },
      {
        key: 'storm_postpone_max_minutes',
        label: 'Предел переноса отплытия, мин',
        hint: 'Сколько всего корабль готов ждать, затем отплывает в любую погоду (0 — не ждёт)',
        step: 1,
      },
      {
        key: 'storm_sailor_relief_pct',
        label: 'Облегчение от матросов, %',
        hint: 'Какую долю штормовой задержки снимает пост матроса на палубе (раз за зону)',
        step: 0.01,
      },
    ],
  },
  {
    title: 'Сезоны',
    note: 'Множитель шанса штормов по сезону игрового календаря.',
    fields: [
      { key: 'season_mult_spring', label: 'Весна, ×', hint: 'Множитель шанса нового шторма весной', step: 0.01 },
      { key: 'season_mult_summer', label: 'Лето, ×', hint: 'Множитель шанса шторма летом', step: 0.01 },
      { key: 'season_mult_autumn', label: 'Осень, ×', hint: 'Множитель шанса шторма осенью', step: 0.01 },
      { key: 'season_mult_winter', label: 'Зима, ×', hint: 'Множитель шанса шторма зимой', step: 0.01 },
    ],
  },
  {
    title: 'Нападения',
    note: 'Монстры берутся из настроек мобов морской зоны; здесь — общие множители.',
    fields: [
      {
        key: 'raid_chance_mult',
        label: 'Множитель шанса нападения, ×',
        hint: 'Умножает шанс появления мобов зоны (0 — нападений нет)',
        step: 0.01,
      },
      {
        key: 'raid_hold_max_minutes',
        label: 'Стоянка на время боя, мин',
        hint: 'Сколько корабль ждёт, пока на палубе идёт бой (0 — не ждёт)',
        step: 1,
      },
      {
        key: 'raid_repelled_delay_minutes',
        label: 'Задержка после «отбились», мин',
        hint: 'Если сражаться было некому — корабль теряет это время',
        step: 1,
      },
    ],
  },
  {
    title: 'Свои корабли',
    note: 'Корабли игроков продаёт НПС «Владелец порта»; классы и цены — на вкладке «Классы кораблей».',
    fields: [
      {
        key: 'owner_max_ships',
        label: 'Кораблей на персонажа',
        hint: 'Сколько кораблей может быть у одного персонажа (0 — продажа закрыта)',
        step: 1,
      },
      {
        key: 'npc_sailor_wage',
        label: 'Плата НПС-матросу за рейс',
        hint: 'Марок за каждого нанятого матроса при отплытии; идёт в казну порта',
        step: 1,
      },
      {
        key: 'owner_idle_minutes',
        label: 'Бездействие до автопилота, мин',
        hint: 'Капитан в море не задаёт курс столько времени — корабль сам идёт в ближайший порт',
        step: 1,
      },
      {
        key: 'autopilot_slow_mult',
        label: 'Замедление на автопилоте, раз',
        hint: 'Во сколько раз дольше корабль без капитана проходит зону',
        step: 0.01,
      },
    ],
  },
  {
    title: 'Корпус и потопление',
    note: 'Корпус = 0 — корабль тонет: все на борту без сознания в ближайшем порту, груз пропадает.',
    fields: [
      {
        key: 'hull_storm_pct',
        label: 'Урон в шторм, % корпуса',
        hint: 'От максимальной прочности, за каждый вход в зону шторма',
        step: 0.01,
      },
      {
        key: 'hull_monster_pct',
        label: 'Урон от монстров, % корпуса',
        hint: 'Умножается на долю проигранных групп нападения',
        step: 0.01,
      },
      {
        key: 'hull_pirate_pct',
        label: 'Урон от НПС-пиратов, % корпуса',
        hint: 'Так же, по доле проигранных групп; и при грабеже без боя',
        step: 0.01,
      },
      {
        key: 'hull_boarding_pct',
        label: 'Урон при абордаже, % корпуса',
        hint: 'Корпус жертвы, когда пираты-игроки победили',
        step: 0.01,
      },
      {
        key: 'line_hull_max_default',
        label: 'Корпус новых НПС-кораблей',
        hint: 'Прочность по умолчанию для нового корабля с маршрутом (меняется в карточке корабля)',
        step: 1,
      },
      {
        key: 'sink_ko_minutes',
        label: 'Без сознания после крушения, мин',
        hint: 'Сколько все, кто был на борту, лежат без сознания в ближайшем порту',
        step: 1,
      },
      {
        key: 'restore_pct',
        label: 'Восстановление, % цены класса',
        hint: 'Сколько владелец платит за восстановление затонувшего корабля в порту приписки',
        step: 0.01,
      },
      {
        key: 'restore_hours',
        label: 'Восстановление длится, ч',
        hint: 'Время в порту приписки после оплаты (НПС-корабли — бесплатно)',
        step: 1,
      },
    ],
  },
  {
    title: 'Пираты',
    note: 'Шанс нападения НПС-пиратов и их шаблоны задаются для каждого моря на вкладке «Пираты».',
    fields: [
      {
        key: 'boarding_marks_pct',
        label: 'Марки проигравших при абордаже, %',
        hint: 'Доля марок каждого проигравшего игрока; делится поровну между победителями',
        step: 0.01,
      },
      {
        key: 'piracy_wanted_points',
        label: 'Очки розыска за пиратство',
        hint: 'Преступление «Пиратство» в регионе порта отплытия жертвы',
        step: 1,
      },
      {
        key: 'pirate_cargo_loss_pct',
        label: 'Потеря груза от НПС-пиратов, %',
        hint: 'Доля груза в трюме, умножается на долю проигранных групп',
        step: 0.01,
      },
      {
        key: 'pirate_marks_pct',
        label: 'Марки, отнимаемые НПС-пиратами, %',
        hint: 'Доля марок каждого проигравшего игрока (уходят из игры)',
        step: 0.01,
      },
      { key: 'pirate_season_mult_spring', label: 'Весна, ×', hint: 'Множитель шанса нападения пиратов весной', step: 0.01 },
      { key: 'pirate_season_mult_summer', label: 'Лето, ×', hint: 'Множитель шанса нападения пиратов летом', step: 0.01 },
      { key: 'pirate_season_mult_autumn', label: 'Осень, ×', hint: 'Множитель шанса нападения пиратов осенью', step: 0.01 },
      { key: 'pirate_season_mult_winter', label: 'Зима, ×', hint: 'Множитель шанса нападения пиратов зимой', step: 0.01 },
    ],
  },
];

const FIELDS: FieldDef[] = GROUPS.flatMap((g) => g.fields);

interface SeaSettingsCardProps {
  canUpdate: boolean;
}

/** Admin: global sea settings (A7) + FEAT-214 storms, seasons and monster raids + FEAT-217 own ships and pirates. */
const SeaSettingsCard = ({ canUpdate }: SeaSettingsCardProps) => {
  const [values, setValues] = useState<Record<SettingKey, string> | null>(null);
  /** Keys the backend actually sent (an older backend has no FEAT-217 settings — those are hidden, not sent). */
  const [present, setPresent] = useState<Set<SettingKey>>(new Set());
  /** FEAT-217: `undefined` — the backend has no such setting. */
  const [deckRegion, setDeckRegion] = useState<string | undefined>(undefined);
  const [skipHarbour, setSkipHarbour] = useState<boolean | undefined>(undefined);
  const [regions, setRegions] = useState<SeaRegionOption[] | null>(null);
  const [regionsError, setRegionsError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const apply = (s: SeaSettings) => {
    const keys = new Set(FIELDS.map(({ key }) => key).filter((key) => s[key] !== undefined && s[key] !== null));
    setPresent(keys);
    setValues(
      Object.fromEntries(FIELDS.map(({ key }) => [key, keys.has(key) ? String(s[key]) : ''])) as Record<SettingKey, string>,
    );
    setDeckRegion(s.player_deck_region_id === undefined ? undefined : s.player_deck_region_id == null ? '' : String(s.player_deck_region_id));
    setSkipHarbour(s.pirate_skip_harbour_zones === undefined ? undefined : Boolean(Number(s.pirate_skip_harbour_zones)));
  };

  useEffect(() => {
    fetchSeaSettings()
      .then(apply)
      .catch((e) => setLoadError(seaAdminError(e, 'Не удалось загрузить настройки моря')));
    fetchHiddenRegionOptions()
      .then(setRegions)
      .catch((e) => setRegionsError(seaAdminError(e, 'Не удалось загрузить регионы скрытых стран')));
  }, []);

  const regionGroups = useMemo(() => {
    const groups = new Map<string, SeaRegionOption[]>();
    (regions ?? []).forEach((r) => groups.set(r.country_name, [...(groups.get(r.country_name) ?? []), r]));
    return [...groups.entries()];
  }, [regions]);

  const fields = FIELDS.filter(({ key }) => present.has(key));

  const submit = async () => {
    if (!values) return;
    for (const { key, step } of fields) {
      const raw = values[key].trim();
      const value = Number(raw);
      const [min, max] = SEA_LIMITS[key];
      if (raw === '' || Number.isNaN(value) || value < min || value > max || (step === 1 && !Number.isInteger(value))) {
        setError(`Неверное значение: ${seaRangeText(key)}`);
        return;
      }
    }
    if (Number(values.storm_max_minutes) < Number(values.storm_min_minutes)) {
      setError('Максимальная длительность шторма меньше минимальной');
      return;
    }
    setError(null);
    setSaving(true);
    try {
      const body = Object.fromEntries(fields.map(({ key }) => [key, Number(values[key])])) as unknown as SeaSettings;
      if (deckRegion !== undefined) body.player_deck_region_id = deckRegion ? Number(deckRegion) : null;
      if (skipHarbour !== undefined) body.pirate_skip_harbour_zones = skipHarbour ? 1 : 0;
      const saved = await saveSeaSettings(body);
      apply(saved);
      toast.success('Настройки моря сохранены');
    } catch (e) {
      const message = seaAdminError(e, 'Не удалось сохранить настройки моря');
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  };

  if (loadError) return <p className="text-site-red text-sm">{loadError}</p>;
  if (!values) return <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />;

  return (
    <section className="bg-site-bg backdrop-blur-sm rounded-card border border-white/[0.07] p-4 sm:p-5 flex flex-col gap-4">
      <h2 className="gold-text text-lg font-medium uppercase tracking-[0.06em]">Настройки моря</h2>
      {GROUPS.map((group) => {
        const groupFields = group.fields.filter(({ key }) => present.has(key));
        const isOwnShips = group.title === 'Свои корабли';
        const isPirates = group.title === 'Пираты';
        const hasExtra = (isOwnShips && deckRegion !== undefined) || (isPirates && skipHarbour !== undefined);
        if (groupFields.length === 0 && !hasExtra) return null;
        return (
        <fieldset key={group.title} className="flex flex-col gap-3 min-w-0">
          <legend className="text-white/70 text-sm uppercase tracking-[0.06em] mb-1">{group.title}</legend>
          {group.note && <p className="text-white/40 text-xs -mt-1">{group.note}</p>}
          {isOwnShips && deckRegion !== undefined && (
            <label className="flex flex-col gap-1.5 min-w-0">
              <span className={LABEL}>Регион палуб купленных кораблей</span>
              <select
                value={deckRegion}
                disabled={!canUpdate}
                onChange={(e) => setDeckRegion(e.target.value)}
                className={FIELD}
              >
                <option value="">— не задан (корабли не продаются) —</option>
                {deckRegion && regions && !regions.some((r) => String(r.id) === deckRegion) && (
                  <option value={deckRegion}>Регион #{deckRegion} (не в скрытой стране)</option>
                )}
                {regionGroups.map(([country, list]) => (
                  <optgroup key={country} label={country}>
                    {list.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
              <span className="text-white/40 text-xs">
                При покупке корабля в этом регионе скрытой страны создаётся локация-палуба (сначала берутся свободные
                палубы проданных раньше кораблей).
              </span>
              {regionsError && <span className="text-site-red text-xs">{regionsError}</span>}
              {regions && regions.length === 0 && (
                <span className="text-site-red text-xs">Скрытых стран с регионами нет — создайте, например, «Моря».</span>
              )}
            </label>
          )}
          {isPirates && skipHarbour !== undefined && (
            <label className="flex items-start gap-2 text-white/85 text-sm cursor-pointer">
              <input
                type="checkbox"
                checked={skipHarbour}
                disabled={!canUpdate}
                onChange={(e) => setSkipHarbour(e.target.checked)}
                className="w-4 h-4 mt-0.5 shrink-0 accent-gold"
              />
              <span>
                НПС-пираты не нападают у портов
                <span className="block text-white/40 text-xs">
                  В морских зонах, куда выходят порты, пиратов нет — только в открытом море
                </span>
              </span>
            </label>
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {groupFields.map(({ key, label, hint, step }) => (
              <label key={key} className="flex flex-col gap-1.5 min-w-0">
                <span className={LABEL}>{label}</span>
                <input
                  type="number"
                  inputMode="decimal"
                  min={SEA_LIMITS[key][0]}
                  max={SEA_LIMITS[key][1]}
                  step={step}
                  value={values[key]}
                  disabled={!canUpdate}
                  onChange={(e) => setValues((prev) => (prev ? { ...prev, [key]: e.target.value } : prev))}
                  className={FIELD}
                />
                <span className="text-white/40 text-xs">
                  {hint} ({SEA_LIMITS[key][0]}–{SEA_LIMITS[key][1].toLocaleString('ru-RU')})
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        );
      })}
      {error && <p className="text-site-red text-sm">{error}</p>}
      {canUpdate && (
        <div className="flex sm:justify-end">
          <button type="button" onClick={() => void submit()} disabled={saving} className="btn-blue w-full sm:w-auto">
            {saving ? 'Сохранение…' : 'Сохранить'}
          </button>
        </div>
      )}
    </section>
  );
};

export default SeaSettingsCard;
