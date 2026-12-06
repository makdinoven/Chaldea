import axios from 'axios';
import { apiErrorMessage } from './errors';
import type {
  SeaCandidates,
  SeaLeg,
  SeaLegsPreviewRequest,
  SeaPirateSea,
  SeaPirateSeaUpdate,
  SeaPirates,
  SeaPort,
  SeaSettings,
  SeaShipAdmin,
  SeaShipClass,
  SeaShipClassInput,
  SeaShipCreate,
  SeaShipUpdate,
  SeaStormAdmin,
  SeaStormSea,
  SeaStormSeaUpdate,
  SeaWeather,
  SeaZone,
} from '../types/seaAdmin';

/**
 * FEAT-213 admin «Корабли» API. Auth header comes from axiosSetup.
 *
 * RBAC (no new permissions): reads need `locations:read`; create `locations:create`;
 * edit and settings `locations:update`; delete `locations:delete`.
 */
const BASE = '/characters/admin/sea';

/** Backend limits mirrored for client-side validation (`sea_core` ranges). */
export const SEA_LIMITS = {
  name: [1, 100],
  capacity: [0, 200],
  crew_slots: [0, 20],
  // FEAT-215 cargo hold: caravans per trip
  cargo_capacity: [0, 20],
  boarding_minutes: [1, 1440],
  zone_minutes: [1, 1440],
  fare_base: [0, 1_000_000],
  fare_per_zone: [0, 1_000_000],
  stops: [2, 30],
  sailor_post_min_chars: [300, 20000],
  stowaway_base_pct: [0, 100],
  stowaway_wanted_points: [1, 1000],
  path_max_zones: [10, 1000],
  // FEAT-214 settings
  storm_min_minutes: [10, 1440],
  storm_max_minutes: [10, 1440],
  storm_move_pct: [0, 100],
  storm_max_moves: [0, 10],
  storm_slow_mult: [1, 10],
  storm_drift_pct: [0, 100],
  storm_hp_pct: [0, 100],
  storm_stamina_pct: [0, 100],
  storm_postpone_minutes: [1, 240],
  storm_postpone_max_minutes: [0, 1440],
  storm_sailor_relief_pct: [0, 100],
  season_mult_spring: [0, 10],
  season_mult_summer: [0, 10],
  season_mult_autumn: [0, 10],
  season_mult_winter: [0, 10],
  raid_chance_mult: [0, 10],
  raid_hold_max_minutes: [0, 1440],
  raid_repelled_delay_minutes: [0, 120],
  // FEAT-214 weather
  chance_per_hour_pct: [0, 100],
  radius: [0, 5],
  minutes: [10, 1440],
  // FEAT-217 ship admin fields
  hull_max: [1, 100_000],
  hull: [0, 100_000],
  guard_count: [0, 5],
  // FEAT-217 ship classes (§3.3)
  price: [0, 10_000_000],
  min_crew: [1, 20],
  repair_price_per_point: [0, 100_000],
  sort_order: [-1_000_000, 1_000_000],
  // FEAT-217 settings (§3.4)
  owner_max_ships: [0, 10],
  npc_sailor_wage: [0, 100_000],
  owner_idle_minutes: [5, 1440],
  autopilot_slow_mult: [1, 10],
  hull_storm_pct: [0, 100],
  hull_monster_pct: [0, 100],
  hull_pirate_pct: [0, 100],
  hull_boarding_pct: [0, 100],
  line_hull_max_default: [1, 100_000],
  sink_ko_minutes: [0, 1440],
  restore_pct: [0, 100],
  restore_hours: [0, 168],
  boarding_marks_pct: [0, 100],
  piracy_wanted_points: [1, 1000],
  pirate_cargo_loss_pct: [0, 100],
  pirate_marks_pct: [0, 100],
  pirate_skip_harbour_zones: [0, 1],
  pirate_season_mult_spring: [0, 10],
  pirate_season_mult_summer: [0, 10],
  pirate_season_mult_autumn: [0, 10],
  pirate_season_mult_winter: [0, 10],
  // FEAT-217 NPC pirates per sea (A5)
  attack_pct: [0, 100],
  pack_size: [1, 5],
  mob_template_ids: [1, 10],
} as const;

export type SeaLimitKey = keyof typeof SEA_LIMITS;

/** Russian field names for validation messages (422 `loc` → label). */
export const SEA_FIELD_LABELS: Record<string, string> = {
  name: 'Название',
  captain_npc_id: 'Капитан',
  deck_location_id: 'Палуба',
  capacity: 'Мест для пассажиров',
  crew_slots: 'Мест для матросов',
  cargo_capacity: 'Трюм (караванов за рейс)',
  boarding_minutes: 'Сборы в порту (мин)',
  zone_minutes: 'Время на морскую зону (мин)',
  fare_base: 'Базовая цена',
  fare_per_zone: 'Цена за зону',
  is_loop: 'По кругу',
  is_active: 'Ходит',
  stops: 'Маршрут',
  port_location_id: 'Порт',
  path_override: 'Ручной путь',
  sailor_post_min_chars: 'Длина поста матроса',
  stowaway_base_pct: 'Шанс поймать зайца',
  stowaway_wanted_points: 'Очки розыска за зайца',
  path_max_zones: 'Предел зон на участок',
  storm_min_minutes: 'Шторм длится минимум (мин)',
  storm_max_minutes: 'Шторм длится максимум (мин)',
  storm_move_pct: 'Шанс шторма сместиться',
  storm_max_moves: 'Смещений шторма за жизнь',
  storm_slow_mult: 'Замедление в шторм',
  storm_drift_pct: 'Шанс сноса с курса',
  storm_hp_pct: 'Урон здоровью в шторм',
  storm_stamina_pct: 'Урон выносливости в шторм',
  storm_postpone_minutes: 'Перенос отплытия (мин)',
  storm_postpone_max_minutes: 'Предел переноса отплытия (мин)',
  storm_sailor_relief_pct: 'Облегчение за матроса',
  season_mult_spring: 'Множитель весны',
  season_mult_summer: 'Множитель лета',
  season_mult_autumn: 'Множитель осени',
  season_mult_winter: 'Множитель зимы',
  raid_chance_mult: 'Множитель шанса нападения',
  raid_hold_max_minutes: 'Стоянка на время боя (мин)',
  raid_repelled_delay_minutes: 'Задержка после «отбились» (мин)',
  is_enabled: 'Шторма включены',
  chance_per_hour_pct: 'Шанс шторма в час',
  radius: 'Радиус шторма',
  zone_id: 'Морская зона',
  minutes: 'Длительность (мин)',
  // FEAT-217
  hull_max: 'Прочность корпуса (макс.)',
  hull: 'Прочность корпуса сейчас',
  guard_count: 'Охрана корабля',
  code: 'Код класса',
  price: 'Цена',
  min_crew: 'Минимальная команда',
  repair_price_per_point: 'Ремонт за единицу прочности',
  deck_image_url: 'Картинка палубы',
  sort_order: 'Порядок',
  player_deck_region_id: 'Регион палуб купленных кораблей',
  owner_max_ships: 'Кораблей на персонажа',
  npc_sailor_wage: 'Плата НПС-матросу за рейс',
  owner_idle_minutes: 'Бездействие капитана до автопилота (мин)',
  autopilot_slow_mult: 'Замедление на автопилоте',
  hull_storm_pct: 'Урон корпусу в шторм',
  hull_monster_pct: 'Урон корпусу от монстров',
  hull_pirate_pct: 'Урон корпусу от НПС-пиратов',
  hull_boarding_pct: 'Урон корпусу при абордаже',
  line_hull_max_default: 'Корпус новых НПС-кораблей',
  sink_ko_minutes: 'Без сознания после крушения (мин)',
  restore_pct: 'Цена восстановления',
  restore_hours: 'Время восстановления (ч)',
  boarding_marks_pct: 'Доля марок проигравших при абордаже',
  piracy_wanted_points: 'Очки розыска за пиратство',
  pirate_cargo_loss_pct: 'Потеря груза от НПС-пиратов',
  pirate_marks_pct: 'Доля марок, отнимаемая НПС-пиратами',
  pirate_skip_harbour_zones: 'Пираты не нападают у портов',
  pirate_season_mult_spring: 'Пираты: множитель весны',
  pirate_season_mult_summer: 'Пираты: множитель лета',
  pirate_season_mult_autumn: 'Пираты: множитель осени',
  pirate_season_mult_winter: 'Пираты: множитель зимы',
  attack_pct: 'Шанс нападения пиратов',
  pack_size: 'Пиратов в группе',
  mob_template_ids: 'Шаблоны пиратов',
};

/** «Поле «X»: допустимо от A до B» when the field has known limits. */
export const seaRangeText = (key: SeaLimitKey): string => {
  const [min, max] = SEA_LIMITS[key];
  return `«${SEA_FIELD_LABELS[key] ?? key}»: допустимо от ${min.toLocaleString('ru-RU')} до ${max.toLocaleString('ru-RU')}`;
};

/**
 * Any failure → Russian text. Pydantic 422s (English `msg`) are rewritten into
 * «Неверное значение поля …» with the field's allowed range when known.
 */
export const seaAdminError = (error: unknown, fallback: string): string => {
  if (axios.isAxiosError(error) && error.response?.status === 422) {
    const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
    if (Array.isArray(detail) && detail[0]) {
      const loc = (detail[0] as { loc?: unknown }).loc;
      const parts = Array.isArray(loc) ? loc.filter((p): p is string => typeof p === 'string' && p !== 'body') : [];
      const stopIdx = Array.isArray(loc) ? loc.find((p): p is number => typeof p === 'number') : undefined;
      const field = parts[parts.length - 1];
      if (field && field in SEA_LIMITS) return `Неверное значение: ${seaRangeText(field as SeaLimitKey)}`;
      if (field && SEA_FIELD_LABELS[field]) {
        const where = stopIdx !== undefined ? ` (остановка ${stopIdx + 1})` : '';
        return `Неверное значение поля «${SEA_FIELD_LABELS[field]}»${where}`;
      }
    }
    return 'Некорректные данные — проверьте поля формы';
  }
  return apiErrorMessage(error, fallback);
};

// ---------- A1–A7 (character-service) ----------

export const fetchSeaShips = async (): Promise<SeaShipAdmin[]> => {
  const { data } = await axios.get<SeaShipAdmin[]>(`${BASE}/ships`);
  return data;
};

export const createSeaShip = async (body: SeaShipCreate): Promise<SeaShipAdmin> => {
  const { data } = await axios.post<SeaShipAdmin>(`${BASE}/ships`, body);
  return data;
};

export const updateSeaShip = async (id: number, body: SeaShipUpdate): Promise<SeaShipAdmin> => {
  const { data } = await axios.patch<SeaShipAdmin>(`${BASE}/ships/${id}`, body);
  return data;
};

export const deleteSeaShip = async (id: number): Promise<void> => {
  await axios.delete(`${BASE}/ships/${id}`);
};

export const previewSeaLegs = async (body: SeaLegsPreviewRequest): Promise<SeaLeg[]> => {
  const { data } = await axios.post<SeaLeg[]>(`${BASE}/legs/preview`, body);
  return data;
};

/** Free decks and Captains; the edited ship's own deck/Captain are included via `shipId`. */
export const fetchSeaCandidates = async (shipId?: number): Promise<SeaCandidates> => {
  const { data } = await axios.get<SeaCandidates>(`${BASE}/candidates`, {
    params: shipId ? { ship_id: shipId } : undefined,
  });
  return data;
};

export const fetchSeaSettings = async (): Promise<SeaSettings> => {
  const { data } = await axios.get<SeaSettings>(`${BASE}/settings`);
  return data;
};

export const saveSeaSettings = async (body: SeaSettings): Promise<SeaSettings> => {
  const { data } = await axios.put<SeaSettings>(`${BASE}/settings`, body);
  return data;
};

// ---------- L5 / L8 (locations-service) ----------

export const fetchSeaPorts = async (): Promise<SeaPort[]> => {
  const { data } = await axios.get<SeaPort[]>('/locations/admin/sea-ports');
  return data;
};

export const fetchSeaZones = async (): Promise<SeaZone[]> => {
  const { data } = await axios.get<SeaZone[]>('/locations/admin/sea-zones');
  return data;
};

// ---------- FEAT-214 weather (character-service) ----------

/** Seasons, multipliers, seas with their storm settings, active storms and recent monster raids. */
export const fetchSeaWeather = async (): Promise<SeaWeather> => {
  const { data } = await axios.get<SeaWeather>(`${BASE}/weather`);
  return data;
};

export const putSeaStormSea = async (regionId: number, body: SeaStormSeaUpdate): Promise<SeaStormSea> => {
  const { data } = await axios.put<SeaStormSea>(`${BASE}/seas/${regionId}`, body);
  return data;
};

/** A storm centred on `zone_id` (plus the sea's radius) for `minutes`. */
export const createSeaStorm = async (body: { zone_id: number; minutes: number }): Promise<SeaStormAdmin> => {
  const { data } = await axios.post<SeaStormAdmin>(`${BASE}/storms`, body);
  return data;
};

export const endSeaStorm = async (stormId: number): Promise<void> => {
  await axios.delete(`${BASE}/storms/${stormId}`);
};

// ---------- FEAT-217 ship classes (A1–A3) ----------

export const fetchSeaShipClasses = async (): Promise<SeaShipClass[]> => {
  const { data } = await axios.get<{ classes: SeaShipClass[] }>(`${BASE}/ship-classes`);
  return data.classes;
};

export const createSeaShipClass = async (body: SeaShipClassInput): Promise<SeaShipClass> => {
  const { data } = await axios.post<SeaShipClass>(`${BASE}/ship-classes`, body);
  return data;
};

export const updateSeaShipClass = async (id: number, body: SeaShipClassInput): Promise<SeaShipClass> => {
  const { data } = await axios.put<SeaShipClass>(`${BASE}/ship-classes/${id}`, body);
  return data;
};

// ---------- FEAT-217 NPC pirates (A4 / A5) ----------

/** Seas with their NPC pirate settings plus active and recent boardings. */
export const fetchSeaPirates = async (): Promise<SeaPirates> => {
  const { data } = await axios.get<SeaPirates>(`${BASE}/pirates`);
  return data;
};

export const putSeaPirateSea = async (regionId: number, body: SeaPirateSeaUpdate): Promise<SeaPirateSea> => {
  const { data } = await axios.put<SeaPirateSea>(`${BASE}/pirates/${regionId}`, body);
  return data;
};

// ---------- FEAT-217 deck region picker (locations-service, public) ----------

export interface SeaRegionOption {
  id: number;
  name: string;
  country_name: string;
}

/**
 * Regions of hidden countries — the only valid `player_deck_region_id` values (the backend re-checks).
 * `/locations/countries/list` carries `is_hidden`; the regions come from each hidden country's details.
 */
export const fetchHiddenRegionOptions = async (): Promise<SeaRegionOption[]> => {
  const { data: countries } = await axios.get<{ id: number; name: string; is_hidden?: boolean }[]>(
    '/locations/countries/list',
  );
  const hidden = countries.filter((c) => c.is_hidden);
  const details = await Promise.all(
    hidden.map((c) =>
      axios
        .get<{ regions?: { id: number; name: string }[] }>(`/locations/countries/${c.id}/details`)
        .then(({ data }) => (data.regions ?? []).map((r) => ({ id: r.id, name: r.name, country_name: c.name }))),
    ),
  );
  return details
    .flat()
    .sort((a, b) => a.country_name.localeCompare(b.country_name, 'ru') || a.name.localeCompare(b.name, 'ru'));
};
