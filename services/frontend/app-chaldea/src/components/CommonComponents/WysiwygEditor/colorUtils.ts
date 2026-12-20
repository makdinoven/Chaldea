/** Max colours in the player's own set — mirrors user-service EDITOR_SAVED_COLORS_MAX. */
export const SAVED_COLORS_MAX = 24;

const HEX_RE = /^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;

/**
 * `#RGB`, `RGB`, `#RRGGBB`, `RRGGBB` (any case) → `#rrggbb`; null when invalid.
 * Same rules as the backend, so what the player types is what gets stored.
 */
export const normalizeHex = (value: string): string | null => {
  const match = HEX_RE.exec(value.trim());
  if (!match) return null;
  let digits = match[1].toLowerCase();
  if (digits.length === 3) digits = digits.split('').map((ch) => ch + ch).join('');
  return `#${digits}`;
};
