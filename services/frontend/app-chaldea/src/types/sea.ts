/**
 * FEAT-213 — sea routes, player side (character-service S1–S5, feature file 3.13).
 * Times are naive-UTC server strings (parse with `parseServerDate`).
 */

/** FEAT-217: `sunk` — an own ship (or a line ship) sank and waits for its restore. */
export type ShipStatus = 'docked' | 'sailing' | 'sunk';
export type SeaPassKind = 'ticket' | 'sailor' | 'stowaway';

export interface SeaCaptainRef {
  id: number;
  name: string | null;
  avatar: string | null;
}

export interface SeaLocationRef {
  id: number;
  name: string | null;
}

export interface SeaZoneRef {
  id: number;
  name: string | null;
  /** The zone's region — a sea of the hidden «Моря» country. */
  sea_name: string | null;
}

export interface SeaStop {
  index: number;
  port_id: number;
  port_name: string | null;
}

/** FEAT-214: the active storm over the ship's current zone. */
export interface StormRef {
  zone_id: number;
  zone_name: string | null;
  ends_at: string;
}

/** FEAT-214: the ship's active monster raid — one or more deck battles (none yet right after the roll). */
export interface RaidState {
  monster_name: string | null;
  /** The ship holds (does not sail on) until then; null — it sails on. */
  hold_until: string | null;
  battles: { battle_id: number }[];
}

export interface ShipPublic {
  id: number;
  name: string;
  captain: SeaCaptainRef | null;
  deck_location_id: number;
  status: ShipStatus;
  is_active: boolean;
  docked_port: SeaLocationRef | null;
  next_port: SeaLocationRef | null;
  current_zone: SeaZoneRef | null;
  departs_at: string | null;
  arrives_at: string | null;
  stops: SeaStop[];
  direction: number;
  is_loop: boolean;
  server_now: string;
  /** FEAT-214 */
  storm?: StormRef | null;
  departure_postponed?: boolean;
  raid?: RaidState | null;
  /** FEAT-217 (optional on an older backend): own ships, hull, boarding. */
  kind?: ShipKind;
  owner_name?: string | null;
  hull?: number;
  hull_max?: number;
  /** Own ship, docked: the declared destination of the next trip. */
  voyage_port?: SeaLocationRef | null;
  boarding?: BoardingState | null;
  /** The viewing character owns this ship. */
  is_owner?: boolean;
}

/** FEAT-217: `line` — an NPC route ship with a Captain; `owned` — a player's own ship. */
export type ShipKind = 'line' | 'owned';

/** FEAT-217: the ship's active boarding (as the pirate or as the victim) with its fighting battles. */
export interface BoardingState {
  id: number;
  role: 'attacker' | 'victim';
  battles: { battle_id: number }[];
}

export interface SeaPass {
  id: number;
  ship_id: number;
  kind: SeaPassKind;
  status: string;
  first_trip: number;
  last_trip: number;
  from_port_id: number;
  from_name: string | null;
  to_port_id: number;
  to_name: string | null;
  fare: number;
  created_at: string;
  /** The current trip while sailing, the next trip while docked. */
  valid_now: boolean;
}

export interface SeaDestination {
  to_trip: number;
  stop_index: number;
  port_id: number;
  port_name: string | null;
  region_name: string | null;
  country_name: string | null;
  zones: number;
  fare: number;
  eta: string | null;
  seats_left: number;
  can_buy: boolean;
  reason: string | null;
}

export interface SeaSailorOffer {
  slots_left: number;
  min_chars: number;
  can_hire: boolean;
  reason: string | null;
}

export interface SeaStowawayOffer {
  can_try: boolean;
  reason: string | null;
}

export interface CaptainView {
  npc_id: number;
  ship: ShipPublic;
  balance: number;
  destinations: SeaDestination[];
  sailor: SeaSailorOffer;
  stowaway: SeaStowawayOffer;
  my_passes: SeaPass[];
}

/** FEAT-215: one caravan in the ship's hold (S5). */
export interface SeaDeckCargo {
  caravan_id: number;
  group_name: string | null;
  alight_port_name: string | null;
}

export interface DeckView {
  ship: ShipPublic;
  /** Sailing: ships in the same sea zone; docked: ships at the same pier. */
  ships_nearby: { id: number; name: string }[];
  /** FEAT-215: hidden caravan escorts are not counted. */
  passengers_count: number;
  /** FEAT-215: caravans in the hold — optional on an older backend */
  cargo?: SeaDeckCargo[];
  my_passes: SeaPass[];
  /** Minimum plain length of the sailor's deck post. */
  sailor_post_min_chars: number;
}

export interface SeaMessage {
  message: string;
}

/** 402 body of a ticket purchase. */
export interface SeaInsufficientGold {
  error: 'insufficient_gold';
  message: string;
  required: number;
  balance: number;
}

/** `data` of a `ws_type="sea"` notice. */
export interface SeaNoticeData {
  character_id?: number;
  ship_id?: number;
  event?: string;
  message?: string;
  notification_id?: number;
  silent?: boolean;
  /** FEAT-214: a deck battle with monsters — the notice leads to it. */
  battle_id?: number;
  /** The deck of that battle; FEAT-217 `sunk` — the shore port the deck was thrown to. */
  location_id?: number;
  /** FEAT-214/217: the monster / NPC pirate raid (`raid*`, `pirates*`). */
  sea_raid_id?: number;
  /** FEAT-217: the boarding of `boarding*` notices. */
  sea_boarding_id?: number;
  [key: string]: unknown;
}

/* ── FEAT-217: own ships (character-service P1–P18, feature file §3.8) ── */

export interface OwnedCrewMember {
  character_id: number;
  name: string | null;
  /** Standing on the deck now. */
  aboard: boolean;
}

/** P5 `OwnedShipOut` — an own ship as its owner sees it. */
export interface OwnedShip {
  id: number;
  name: string;
  class_id: number | null;
  class_name: string | null;
  status: ShipStatus;
  is_active: boolean;
  hull: number;
  hull_max: number;
  home_port: SeaLocationRef | null;
  docked_port: SeaLocationRef | null;
  zone: SeaLocationRef | null;
  deck_location_id: number;
  /** Declared destination of the next trip; null — free sailing. */
  voyage_port: SeaLocationRef | null;
  ticket_price: number;
  npc_sailors: number;
  npc_sailors_max: number;
  min_crew: number;
  crew_slots: number;
  crew: OwnedCrewMember[];
  tickets_sold: number;
  seats: number;
  cargo_aboard: number;
  cargo_capacity: number;
  autopilot: boolean;
  sunk_at: string | null;
  restore_ready_at: string | null;
  /** «Отплыть» was ordered — the next sea pass takes the ship out; the voyage can't be changed any more. */
  departs_requested: boolean;
  blocked_reason: string | null;
  server_now: string;
}

export interface BridgeZone {
  zone_id: number;
  name: string | null;
  storm: boolean;
}

export interface BridgePort {
  id: number;
  name: string | null;
  /** The port won't let the ship in — the captain is wanted in its country. */
  refused: boolean;
  /** A pirate haven — takes everyone, no customs. */
  haven: boolean;
}

export interface BridgeCargo {
  caravan_id: number;
  group_name: string | null;
  alight_port: SeaLocationRef | null;
}

export interface BridgeTarget {
  ship_id: number;
  name: string;
  kind: ShipKind;
  can_board: boolean;
  reason: string | null;
}

/**
 * P6 — the bridge: `OwnedShipOut` + the orders. The extra fields are optional: until the bridge endpoint is deployed
 * the panel falls back to P5 (settings, crew) and hides the sailing orders.
 */
export interface ShipBridge extends OwnedShip {
  owner_aboard?: boolean;
  crew_count?: number;
  crew_ok?: boolean;
  wage_total?: number;
  neighbours?: BridgeZone[];
  ports_here?: BridgePort[];
  /** Ports the voyage can be declared to (docked). */
  ports_reachable?: SeaLocationRef[];
  cargo_waiting?: BridgeCargo[];
  cargo?: BridgeCargo[];
  targets?: BridgeTarget[];
  boarding?: BoardingState | null;
  hold_until?: string | null;
  /** Client-side: P6 is not available yet, the view came from P5. */
  partial?: boolean;
}

export interface OwnedShipsList {
  ships: OwnedShip[];
}

/** P1 — a ship class the «Владелец порта» sells. */
export interface ShipClassOffer {
  id: number;
  code: string;
  name: string;
  price: number;
  hull_max: number;
  /** Passenger seats. */
  capacity: number;
  crew_slots: number;
  min_crew: number;
  cargo_capacity: number;
  /** Minutes per sea zone. */
  zone_minutes: number;
}

export interface ShipyardShip {
  id: number;
  name: string;
  class_name: string | null;
  status: ShipStatus;
  hull: number;
  hull_max: number;
  /** Docked at this port (repair) / this is its home port (restore). */
  here: boolean;
  repair_cost: number | null;
  restore_cost: number | null;
  restore_ready_at: string | null;
}

export interface ShipyardView {
  npc_id: number;
  port: SeaLocationRef;
  classes: ShipClassOffer[];
  my_ships: ShipyardShip[];
  can_buy: boolean;
  reason: string | null;
  balance: number;
}

/** P15 — an own ship's card in the port (passengers / crew). */
export interface OwnedShipCard {
  id: number;
  name: string;
  class_name: string | null;
  owner_name: string | null;
  hull: number;
  hull_max: number;
  docked_port: SeaLocationRef | null;
  voyage_port: SeaLocationRef | null;
  ticket_price: number;
  seats_left: number;
  crew_slots_left: number;
  my_pass: { kind: SeaPassKind; status: string } | null;
  is_owner: boolean;
  can_buy: boolean;
  can_join: boolean;
  reason: string | null;
  join_reason?: string | null;
  balance: number;
}

/** P14 — boarding started. `free_win`: nobody could defend the deck, the pirates won at once. */
export interface BoardingStarted {
  boarding_id: number;
  battles: { battle_id: number }[];
  free_win: boolean;
}
