/**
 * FEAT-239: characters of one account must not interact (trade, duels, squads, …).
 * The server is authoritative; this only greys out own characters in target lists.
 */
export const SAME_ACCOUNT_HINT = 'Нельзя со своим персонажем';

/** True when the target belongs to the viewer's account (false when either side is unknown). */
export const isOwnAccount = (
  targetUserId: number | null | undefined,
  myUserId: number | null | undefined,
): boolean => targetUserId != null && myUserId != null && targetUserId === myUserId;
