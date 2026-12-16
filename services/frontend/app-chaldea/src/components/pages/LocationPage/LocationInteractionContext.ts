import { createContext, useContext } from 'react';

/**
 * FEAT-237 stage 3: what the location page knows about the current character's
 * interactions with other players / NPCs, shared with the deep action buttons
 * (PlayerActionsMenu in «Кто здесь» and in post headers, NPC «Напасть» buttons)
 * without threading props through every card.
 *
 * Outside a LocationPage (e.g. a profile wall) the default value applies: no
 * gates, nothing to refresh, no squad invite — every gated action stays locked.
 */
export interface LocationInteractionValue {
  /** Open post gates `{action_type: [target_ref | null]}` (`GET /locations/action-gate/status`). */
  gateStatus: Record<string, (number | null)[]>;
  /** Re-read the gate status (after an action that consumed a gate, or a «нужен пост» answer). */
  refetchGates: () => void;
  /** Q5: set when the current character leads a squad with a free slot — the squad to invite into. */
  squadInvitePartyId: number | null;
  /** Characters on this location that already belong to a squad (cannot be invited). */
  squadMemberIds: ReadonlySet<number>;
  /** Re-read squads after a successful invite. */
  onSquadChanged: () => void;
}

const noop = () => {};

export const LocationInteractionContext = createContext<LocationInteractionValue>({
  gateStatus: {},
  refetchGates: noop,
  squadInvitePartyId: null,
  squadMemberIds: new Set<number>(),
  onSquadChanged: noop,
});

export const useLocationInteraction = (): LocationInteractionValue =>
  useContext(LocationInteractionContext);
