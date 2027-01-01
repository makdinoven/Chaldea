// FEAT-279 — item icon in a rarity-coloured frame (recipe cards and squares).
// GoldIconFrame is gold by design; a recipe cell shows its quality instead.

interface RarityStyle {
  /** Name / label colour */
  text: string;
  /** ProfileCard border override (important: the card emits its own border colour) */
  border: string;
  /** Icon frame border */
  frame: string;
}

const RARITY_STYLES: Record<string, RarityStyle> = {
  common: { text: 'text-white', border: '!border-white/20', frame: 'border-white/50' },
  rare: { text: 'text-rarity-rare', border: '!border-rarity-rare/45', frame: 'border-rarity-rare' },
  epic: { text: 'text-rarity-epic', border: '!border-rarity-epic/45', frame: 'border-rarity-epic' },
  legendary: { text: 'text-rarity-legendary', border: '!border-rarity-legendary/45', frame: 'border-rarity-legendary' },
  mythical: { text: 'text-rarity-mythical', border: '!border-rarity-mythical/45', frame: 'border-rarity-mythical' },
};

const RARITY_ALIAS: Record<string, string> = { divine: 'legendary', demonic: 'mythical' };

export const rarityStyle = (rarity: string): RarityStyle =>
  RARITY_STYLES[RARITY_ALIAS[rarity] ?? rarity] ?? RARITY_STYLES.common;

interface RarityIconFrameProps {
  rarity: string;
  src?: string | null;
  alt?: string;
  /** Fixed size in px; omit to fill the parent (square cells) */
  size?: number;
  className?: string;
}

const RarityIconFrame = ({ rarity, src, alt = '', size, className = '' }: RarityIconFrameProps) => (
  <div
    className={`shrink-0 rounded-[10px] border-2 bg-site-dark overflow-hidden flex items-center justify-center ${
      rarityStyle(rarity).frame
    } ${size === undefined ? 'w-full aspect-square' : ''} ${className}`}
    style={size === undefined ? undefined : { width: size, height: size }}
  >
    {src ? (
      <img src={src} alt={alt} loading="lazy" className="w-full h-full object-cover" />
    ) : (
      <span className="text-white/30 text-base">?</span>
    )}
  </div>
);

export default RarityIconFrame;
