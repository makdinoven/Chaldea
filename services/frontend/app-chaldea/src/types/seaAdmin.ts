/**
 * FEAT-213 — sea routes, admin side.
 *
 * Ships: character-service `/characters/admin/sea/*` (A1–A7).
 * Ports / sea zones: locations-service `/locations/admin/sea-ports` (L5) and `/locations/admin/sea-zones` (L8).
 * Datetimes are naive UTC strings (project convention, parse with `utils/serverDate`).
 */

export interface SeaRef {
  id: number;
  name: string | null;
}

/** Leg problem codes of the legs preview (A5) and the `legs` of a ship row (A1). */
export type SeaLegProblem = 'no_zone' | 'no_path' | 'bad_override' | 'same_port' | 'not_port';

export interface SeaLeg {
  /** Index of the stop the leg starts from (the loop's closing leg = last index). */
  index: number;
  from: SeaRef | null;
  to: SeaRef | null;
  zones: SeaRef[];
  minutes_per_zone_hint: number | null;
  minutes: number | null;
  /** The manual zone path was used */
  override: boolean;
  ok: boolean;
  problem: SeaLegProblem | null;
  /** Russian text of `problem` */
  problem_text: string | null;
}

export interface SeaShipStopAdmin {
  index: number;
  port_id: number;
  port_name: string | null;
  path_override: number[] | null;
}

export interface SeaCaptainAdmin {
  id: number;
  name: string | null;
  avatar: string | null;
  location_id: number | null;
  location_name: string | null;
}

export interface SeaZoneRef {
  id: number;
  name: string | null;
  /** The zone's region name = the sea */
  sea_name: string | null;
}

/** `sea_ships.blocked_reason` */
export type SeaBlockedReason = 'no_path' | 'no_valid_stop' | 'no_deck';

/** FEAT-217: `sunk` — hull reached 0; restored at the home port (owned: paid, line: free). */
export type SeaShipStatus = 'docked' | 'sailing' | 'sunk';

/** FEAT-217: `line` — NPC ship on a schedule; `owned` — a player's ship (no route, no NPC captain). */
export type SeaShipKind = 'line' | 'owned';

/** A1 row / A2–A3 response. */
export interface SeaShipAdmin {
  id: number;
  name: string;
  captain_npc_id: number | null;
  captain: SeaCaptainAdmin | null;
  /** Russian «капитана нет» reason (ticket sales closed) */
  captain_problem: string | null;
  deck: SeaRef;
  capacity: number;
  crew_slots: number;
  /** FEAT-215: caravans per trip (0 = no cargo) — optional on an older backend */
  cargo_capacity?: number;
  /** FEAT-215: caravans in the hold right now (read-only) — optional on an older backend */
  cargo_aboard?: number;
  boarding_minutes: number;
  zone_minutes: number;
  fare_base: number;
  fare_per_zone: number;
  is_loop: boolean;
  is_active: boolean;
  status: SeaShipStatus;
  stop_index: number;
  next_stop_index: number | null;
  direction: number;
  trip_no: number;
  docked_port: SeaRef | null;
  next_port: SeaRef | null;
  current_zone: SeaZoneRef | null;
  leg_path: number[] | null;
  leg_pos: number;
  departs_at: string | null;
  next_zone_at: string | null;
  arrives_at: string | null;
  blocked_reason: SeaBlockedReason | string | null;
  stops: SeaShipStopAdmin[];
  legs: SeaLeg[];
  passengers_count: number;
  active_passes: number;
  // FEAT-217 own ships / hull (optional on an older backend)
  kind?: SeaShipKind | string;
  owner_id?: number | null;
  owner_name?: string | null;
  class_id?: number | null;
  hull?: number;
  hull_max?: number;
  /** Line ships: guard mobs that defend the deck against player pirates (0..5) */
  guard_count?: number;
  sunk_at?: string | null;
  /** Owned and sunk: null = restore not paid yet */
  restore_ready_at?: string | null;
  server_now: string;
  created_at: string;
  updated_at: string;
}

export interface SeaStopInput {
  port_location_id: number;
  /** Manual zone ids of the leg stops[i] → stops[i + 1] (loop: last → first); null = shortest path */
  path_override: number[] | null;
}

export interface SeaShipCreate {
  name: string;
  captain_npc_id: number | null;
  deck_location_id: number;
  capacity: number;
  crew_slots: number;
  /** FEAT-215: caravans per trip, 0..20 (backend default 2) */
  cargo_capacity: number;
  boarding_minutes: number;
  zone_minutes: number;
  fare_base: number;
  fare_per_zone: number;
  is_loop: boolean;
  is_active: boolean;
  stops: SeaStopInput[];
  /** FEAT-217: hull of the ship, 1..100 000 */
  hull_max?: number;
  /** FEAT-217: current hull, 0..hull_max */
  hull?: number;
  /** FEAT-217: guard mobs vs player pirates, 0..5 (line ships) */
  guard_count?: number;
}

/** A3: every field optional; `captain_npc_id: null` unbinds the Captain; the deck is immutable. */
export type SeaShipUpdate = Partial<Omit<SeaShipCreate, 'deck_location_id'>>;

export interface SeaLegsPreviewRequest {
  stops: SeaStopInput[];
  is_loop: boolean;
  zone_minutes?: number | null;
}

export interface SeaDeckCandidate {
  id: number;
  name: string | null;
  region_name: string | null;
  country_name: string | null;
}

export interface SeaCaptainCandidate {
  id: number;
  name: string | null;
  avatar: string | null;
  location_name: string | null;
}

export interface SeaCandidates {
  decks: SeaDeckCandidate[];
  captains: SeaCaptainCandidate[];
}

export interface SeaSettings {
  sailor_post_min_chars: number;
  stowaway_base_pct: number;
  stowaway_wanted_points: number;
  path_max_zones: number;
  // FEAT-214 — storms and sea monsters
  storm_min_minutes: number;
  storm_max_minutes: number;
  storm_move_pct: number;
  storm_max_moves: number;
  storm_slow_mult: number;
  storm_drift_pct: number;
  storm_hp_pct: number;
  storm_stamina_pct: number;
  storm_postpone_minutes: number;
  storm_postpone_max_minutes: number;
  storm_sailor_relief_pct: number;
  season_mult_spring: number;
  season_mult_summer: number;
  season_mult_autumn: number;
  season_mult_winter: number;
  raid_chance_mult: number;
  raid_hold_max_minutes: number;
  raid_repelled_delay_minutes: number;
  // FEAT-217 own ships, hull and sinking, pirates (§3.4) — optional on an older backend
  /** Region of a hidden country where decks of bought ships are created; null = sales impossible */
  player_deck_region_id?: number | null;
  owner_max_ships?: number;
  npc_sailor_wage?: number;
  owner_idle_minutes?: number;
  autopilot_slow_mult?: number;
  hull_storm_pct?: number;
  hull_monster_pct?: number;
  hull_pirate_pct?: number;
  hull_boarding_pct?: number;
  line_hull_max_default?: number;
  sink_ko_minutes?: number;
  restore_pct?: number;
  restore_hours?: number;
  boarding_marks_pct?: number;
  piracy_wanted_points?: number;
  pirate_cargo_loss_pct?: number;
  pirate_marks_pct?: number;
  /** 0 / 1 (the backend may send a boolean) */
  pirate_skip_harbour_zones?: number | boolean;
  pirate_season_mult_spring?: number;
  pirate_season_mult_summer?: number;
  pirate_season_mult_autumn?: number;
  pirate_season_mult_winter?: number;
}

// ---------- FEAT-214 weather (GET /admin/sea/weather) ----------

export type SeaSeason = 'spring' | 'summer' | 'autumn' | 'winter';

/** A sea (region with sea zones) and its storm settings. */
export interface SeaStormSea {
  region_id: number;
  name: string | null;
  zones_count: number;
  is_enabled: boolean;
  chance_per_hour_pct: number;
  radius: number;
}

export interface SeaStormAdmin {
  id: number;
  region_id: number | null;
  sea_name: string | null;
  center_zone: SeaRef;
  zones: SeaRef[];
  started_at: string;
  ends_at: string;
  moves: number;
  /** auto | admin */
  source: string;
}

export type SeaRaidStatus = 'starting' | 'fighting' | 'won' | 'lost' | 'aborted' | 'expired';

export interface SeaRaidAdmin {
  id: number;
  /** FEAT-217: `monster` | `pirate` (NPC pirates); absent on an older backend = monster */
  kind?: 'monster' | 'pirate' | string;
  ship_id: number;
  /** null when the ship was deleted */
  ship_name: string | null;
  zone: SeaRef;
  monster_name: string | null;
  players: SeaRef[];
  battle_id: number | null;
  status: SeaRaidStatus | string;
  created_at: string;
}

export interface SeaWeather {
  /** null — no game calendar */
  season: SeaSeason | null;
  season_mult: number;
  seas: SeaStormSea[];
  storms: SeaStormAdmin[];
  /** active first (newest first), then the last 20 finished */
  raids: SeaRaidAdmin[];
}

export interface SeaStormSeaUpdate {
  is_enabled: boolean;
  chance_per_hour_pct: number;
  radius: number;
}

/** L5 row */
export interface SeaPort {
  id: number;
  name: string;
  region_id: number | null;
  region_name: string | null;
  country_id: number | null;
  country_name: string | null;
  area_id: number | null;
  port_sea_zone_id: number | null;
  port_sea_zone_name: string | null;
}

/** L8 row */
export interface SeaZone {
  id: number;
  name: string;
  region_id: number | null;
  /** The sea */
  region_name: string | null;
  country_name: string | null;
  neighbor_ids: number[];
}

// ---------- FEAT-217 ship classes (A1–A3) ----------

export interface SeaShipClass {
  id: number;
  code: string;
  name: string;
  price: number;
  hull_max: number;
  /** Passenger seats */
  capacity: number;
  crew_slots: number;
  min_crew: number;
  /** Caravans in the hold */
  cargo_capacity: number;
  zone_minutes: number;
  repair_price_per_point: number;
  deck_image_url: string | null;
  sort_order: number;
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
}

/** A2 / A3 body (no delete — deactivate via `is_active`). */
export type SeaShipClassInput = Omit<SeaShipClass, 'id' | 'created_at' | 'updated_at'>;

// ---------- FEAT-217 NPC pirates and boardings (A4 / A5) ----------

export interface SeaPirateSea {
  region_id: number;
  name: string | null;
  zones_count: number;
  is_enabled: boolean;
  /** Attack chance per effective zone entry, 0..100 */
  attack_pct: number;
  mob_template_ids: number[];
  templates: { id: number; name: string | null }[];
  /** Pirates per battle group, 1..5 */
  pack_size: number;
}

export type SeaBoardingStatus = 'starting' | 'fighting' | 'won' | 'repelled' | 'aborted';

/** `battles` per §3.8 A4; items may come as `{battle_id}` (like P14) or bare ids — both are accepted. */
export type SeaBoardingBattleRef = { battle_id: number | null } | number;

export interface SeaBoardingAdmin {
  id: number;
  /** Ship refs (id = sea_ships.id) */
  attacker: SeaRef;
  victim: SeaRef;
  zone: SeaRef;
  status: SeaBoardingStatus | string;
  battles: SeaBoardingBattleRef[];
  created_at: string;
}

export interface SeaPirates {
  season: SeaSeason | null;
  seas: SeaPirateSea[];
  /** Active and the last 20 boardings */
  boardings: SeaBoardingAdmin[];
}

export interface SeaPirateSeaUpdate {
  is_enabled: boolean;
  attack_pct: number;
  /** 1..10 existing templates (may be empty when disabled) */
  mob_template_ids: number[];
  pack_size: number;
}
