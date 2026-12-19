/** FEAT-250: the movement feed («Кто приходил и уходил») of a location page. */

export type MovementDirection = 'arrive' | 'leave';

/** One piece of the server-rendered sentence: the name link, plain text or the other-location link. */
export interface MovementPart {
  type: 'character' | 'text' | 'location';
  text?: string | null;
}

export interface MovementItem {
  id: number;
  character_id: number;
  user_id: number | null;
  character_name: string;
  character_avatar: string | null;
  direction: MovementDirection;
  kind: string;
  other_location_id: number | null;
  other_location_name: string | null;
  /** naive UTC (`parseServerDate`) */
  created_at: string;
  parts: MovementPart[];
}

export interface MovementFeedResponse {
  items: MovementItem[];
}

/** `POST /locations/{id}/quick_move` — no post any more (FEAT-250). */
export interface QuickMoveResponse {
  detail: string;
  character_id: number;
  location_id: number;
  law_encounter?: unknown;
  law_slipped?: boolean | null;
}

/** `GET /locations/{id}/posts/last-id` as the page poll reads it. */
export interface LocationLastIds {
  lastPostId: number | null;
  lastMovementId: number | null;
}
