import axios from 'axios';
import { BASE_URL } from './api';
import { apiErrorMessage } from './errors';
import type {
  BoardingStarted,
  CaptainView,
  DeckView,
  OwnedShip,
  OwnedShipCard,
  OwnedShipsList,
  SeaMessage,
  SeaNoticeData,
  SeaPass,
  ShipBridge,
  ShipyardView,
} from '../types/sea';

/**
 * FEAT-213 — sea routes, player side (character-service S1–S5, feature file 3.13).
 *
 * A 403 here is a game rule (no «Диалог с НПС» post, reputation, not your character), not missing rights — the
 * caller shows the server's own text, so the global 403 toast is skipped.
 */

const SEA = `${BASE_URL}/characters/sea`;
const QUIET_403 = { skipForbiddenToast: true };
const HTTP_PAYMENT_REQUIRED = 402;
const HTTP_NOT_FOUND = 404;
/** FastAPI's own 404 for an unknown route (vs. a «Корабль не найден» from the handler). */
const ROUTE_NOT_FOUND_DETAIL = 'Not Found';

/** S1 — the Captain dialogue: route, destinations with fares, sailor / stowaway offers, my passes. */
export const fetchCaptain = async (npcId: number, characterId: number): Promise<CaptainView> => {
  const { data } = await axios.get<CaptainView>(`${SEA}/captain/${npcId}`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

/** S2 — buy a ticket up to the stop reached by trip `toTrip`. */
export const buyTicket = async (
  shipId: number,
  body: { character_id: number; npc_id: number; to_trip: number },
): Promise<SeaPass> => {
  const { data } = await axios.post<SeaPass>(`${SEA}/ships/${shipId}/tickets`, body, QUIET_403);
  return data;
};

/** S3 — hire on as a sailor for the next trip. */
export const hireSailor = async (shipId: number, body: { character_id: number; npc_id: number }): Promise<SeaPass> => {
  const { data } = await axios.post<SeaPass>(`${SEA}/ships/${shipId}/sailor`, body, QUIET_403);
  return data;
};

/** S4 — try to sneak aboard (the answer is neutral; the check happens at departure). */
export const sneakAboard = async (shipId: number, characterId: number): Promise<SeaMessage> => {
  const { data } = await axios.post<SeaMessage>(
    `${SEA}/ships/${shipId}/stowaway`,
    { character_id: characterId },
    QUIET_403,
  );
  return data;
};

/** S5 — the deck header; 404 when the location is not a deck. */
export const fetchDeck = async (locationId: number, characterId: number): Promise<DeckView> => {
  const { data } = await axios.get<DeckView>(`${SEA}/decks/${locationId}`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

/* ── FEAT-217: own ships (P1–P18, feature file §3.8) ── */

/** P1 — the «Владелец порта»: ship classes for sale, my ships (repair / restore here), balance. */
export const fetchShipyard = async (npcId: number, characterId: number): Promise<ShipyardView> => {
  const { data } = await axios.get<ShipyardView>(`${SEA}/shipyard/${npcId}`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

/** P2 — buy a ship of the class; the port of purchase becomes its home port. */
export const buyShip = async (
  npcId: number,
  body: { character_id: number; class_id: number; name: string },
): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(`${SEA}/shipyard/${npcId}/buy`, body, QUIET_403);
  return data;
};

/** P3 — repair the hull of my ship docked at this port. */
export const repairShip = async (npcId: number, body: { character_id: number; ship_id: number }): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(`${SEA}/shipyard/${npcId}/repair`, body, QUIET_403);
  return data;
};

/** P4 — pay the restore of my sunk ship at its home port. */
export const restoreShip = async (npcId: number, body: { character_id: number; ship_id: number }): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(`${SEA}/shipyard/${npcId}/restore`, body, QUIET_403);
  return data;
};

/** P5 — my own ships. */
export const fetchMyShips = async (characterId: number): Promise<OwnedShipsList> => {
  const { data } = await axios.get<OwnedShipsList>(`${SEA}/ships/mine`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

const isMissingRoute = (err: unknown): boolean =>
  axios.isAxiosError(err) &&
  err.response?.status === HTTP_NOT_FOUND &&
  (err.response.data as { detail?: unknown } | undefined)?.detail === ROUTE_NOT_FOUND_DETAIL;

/**
 * P6 — the bridge of my ship. Until the bridge endpoint is deployed (FEAT-217 task #5) the view falls back to P5
 * (`partial: true`): settings and crew work, sailing orders are hidden.
 */
export const fetchBridge = async (shipId: number, characterId: number): Promise<ShipBridge> => {
  try {
    const { data } = await axios.get<ShipBridge>(`${SEA}/ships/${shipId}/bridge`, {
      params: { character_id: characterId },
      ...QUIET_403,
    });
    return data;
  } catch (err) {
    if (!isMissingRoute(err)) throw err;
    const mine = await fetchMyShips(characterId);
    const ship = mine.ships.find((s) => s.id === shipId);
    if (!ship) throw err;
    return { ...ship, partial: true };
  }
};

/** P7 — voyage (destination + ticket price) and hired NPC sailors; docked only, before «Отплыть». */
export const updateShipSettings = async (
  shipId: number,
  body: { character_id: number; voyage_port_id: number | null; ticket_price: number; npc_sailors: number },
): Promise<OwnedShip> => {
  const { data } = await axios.put<OwnedShip>(`${SEA}/ships/${shipId}/settings`, body, QUIET_403);
  return data;
};

/** P8 — dismiss a player from my crew (docked). */
export const dismissCrewMember = async (shipId: number, memberId: number, characterId: number): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(
    `${SEA}/ships/${shipId}/crew/${memberId}/dismiss`,
    { character_id: characterId },
    QUIET_403,
  );
  return data;
};

/** P9 — «Отплыть»: the next sea pass takes the ship out (202). */
export const departShip = async (shipId: number, characterId: number): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(`${SEA}/ships/${shipId}/depart`, { character_id: characterId }, QUIET_403);
  return data;
};

/** P10 — set the course to a neighbouring sea zone. */
export const setShipCourse = async (shipId: number, characterId: number, zoneId: number): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(
    `${SEA}/ships/${shipId}/course`,
    { character_id: characterId, zone_id: zoneId },
    QUIET_403,
  );
  return data;
};

/** P11 — «Встать в порт» of the current zone (202, the sea pass docks). */
export const dockShip = async (shipId: number, characterId: number, portId: number): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(
    `${SEA}/ships/${shipId}/dock`,
    { character_id: characterId, port_id: portId },
    QUIET_403,
  );
  return data;
};

/** P12 — take a waiting caravan into the hold. */
export const takeCargo = async (shipId: number, caravanId: number, characterId: number): Promise<OwnedShip> => {
  const { data } = await axios.post<OwnedShip>(
    `${SEA}/ships/${shipId}/cargo/${caravanId}`,
    { character_id: characterId },
    QUIET_403,
  );
  return data;
};

/** P13 — put a caravan back ashore (docked, before sailing with it). */
export const releaseCargo = async (shipId: number, caravanId: number, characterId: number): Promise<OwnedShip> => {
  const { data } = await axios.delete<OwnedShip>(`${SEA}/ships/${shipId}/cargo/${caravanId}`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

/** P14 — board a ship in the same zone (a crime by the law of the victim's departure port). */
export const boardShip = async (shipId: number, characterId: number, targetShipId: number): Promise<BoardingStarted> => {
  const { data } = await axios.post<BoardingStarted>(
    `${SEA}/ships/${shipId}/board`,
    { character_id: characterId, target_ship_id: targetShipId },
    QUIET_403,
  );
  return data;
};

/** P15 — an own ship's card in the port (404 when it is not docked where the character stands). */
export const fetchOwnedCard = async (shipId: number, characterId: number): Promise<OwnedShipCard> => {
  const { data } = await axios.get<OwnedShipCard>(`${SEA}/owned/${shipId}`, {
    params: { character_id: characterId },
    ...QUIET_403,
  });
  return data;
};

/** P16 — buy a ticket for the declared voyage (the fare is held until arrival). */
export const buyOwnedTicket = async (shipId: number, characterId: number): Promise<SeaPass> => {
  const { data } = await axios.post<SeaPass>(`${SEA}/owned/${shipId}/ticket`, { character_id: characterId }, QUIET_403);
  return data;
};

/** P17 — join the crew of an own ship (until leaving / dismissal). */
export const joinOwnedCrew = async (shipId: number, characterId: number): Promise<SeaPass> => {
  const { data } = await axios.post<SeaPass>(`${SEA}/owned/${shipId}/crew/join`, { character_id: characterId }, QUIET_403);
  return data;
};

/** P18 — leave the crew (docked). */
export const leaveOwnedCrew = async (shipId: number, characterId: number): Promise<{ ok: boolean }> => {
  const { data } = await axios.post<{ ok: boolean }>(
    `${SEA}/owned/${shipId}/crew/leave`,
    { character_id: characterId },
    QUIET_403,
  );
  return data;
};

/** Russian text of a sea API failure; the 402 of a ticket carries an object `{message, required, balance}`. */
export const seaErrorMessage = (err: unknown, fallback: string): string => {
  if (axios.isAxiosError(err) && err.response?.status === HTTP_PAYMENT_REQUIRED) {
    const detail = (err.response.data as { detail?: unknown } | undefined)?.detail;
    if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
      return (detail as { message: string }).message;
    }
  }
  return apiErrorMessage(err, fallback);
};

/* ── `ws_type="sea"` notices → open pages (useWebSocket announces, LocationPage / deck header listen) ── */

export const SEA_EVENT = 'chaldea:sea';

/** Events after which the character stands somewhere else (put ashore by the system). */
export const SEA_MOVED_EVENTS: ReadonlySet<string> = new Set([
  'ashore',
  'sailor_ashore',
  'caught',
  'safe_landing',
  'ship_deleted',
  // FEAT-217: the ship sank (everyone aboard is ashore, unconscious); dismissed / left the crew of an own ship.
  'sunk',
  'crew_dismissed',
]);

export const announceSeaNotice = (data: SeaNoticeData): void => {
  window.dispatchEvent(new CustomEvent<SeaNoticeData>(SEA_EVENT, { detail: data }));
};

/** Subscribes to sea notices; returns the unsubscribe function. */
export const onSeaNotice = (handler: (data: SeaNoticeData) => void): (() => void) => {
  const listener = (e: Event) => handler((e as CustomEvent<SeaNoticeData>).detail ?? {});
  window.addEventListener(SEA_EVENT, listener);
  return () => window.removeEventListener(SEA_EVENT, listener);
};
