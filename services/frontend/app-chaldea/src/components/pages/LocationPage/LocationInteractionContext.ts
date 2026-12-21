import { createContext, useContext } from 'react';
import type { PendingQuestChoice } from '../../../types/npcAi';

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
  /**
   * FEAT-257: put a decision into the composer («Решение: <имя>»), open it and scroll to it.
   * `false` = refused, the reason is already shown — keep the calling window open.
   * `null` = there is no composer around (not a LocationPage).
   */
  pickQuestChoice: ((choice: PendingQuestChoice) => boolean) | null;
  /**
   * FEAT-257: grows whenever the NPCs' `talk-state` may have changed (own post, AI reply, quest
   * update) — put it into the effect deps of whatever loads `fetchNpcTalkState`.
   */
  talkStateVersion: number;
}

const noop = () => {};

export const LocationInteractionContext = createContext<LocationInteractionValue>({
  gateStatus: {},
  refetchGates: noop,
  squadInvitePartyId: null,
  squadMemberIds: new Set<number>(),
  onSquadChanged: noop,
  pickQuestChoice: null,
  talkStateVersion: 0,
});

export const useLocationInteraction = (): LocationInteractionValue =>
  useContext(LocationInteractionContext);
