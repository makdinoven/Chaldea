import type { ReactNode } from 'react';

/* FEAT-265 — «Карты Таро» card art: an uploaded face / back image, or a dark-gold placeholder (7:12 portrait). */

interface FaceProps {
  numeral: string;
  name: string | null;
  imageUrl: string | null;
  className?: string;
}

/** Shared frame: dark card, double gold border. Fills its parent (give the parent the 7:12 aspect). */
const Frame = ({ children, className = '' }: { children: ReactNode; className?: string }) => (
  <div
    className={`relative w-full h-full overflow-hidden rounded-[10px] border border-gold/70 [container-type:inline-size] bg-gradient-to-b from-[#1b1626] via-[#120f1a] to-[#0b0910] shadow-card ${className}`}
  >
    <div className="pointer-events-none absolute inset-[5%] rounded-[6px] border border-gold/35" />
    {children}
  </div>
);

export const TarotFace = ({ numeral, name, imageUrl, className = '' }: FaceProps) => {
  if (imageUrl) {
    return (
      <div className={`relative w-full h-full overflow-hidden rounded-[10px] border border-gold/70 shadow-card ${className}`}>
        <img src={imageUrl} alt={name ?? ''} className="w-full h-full object-cover" draggable={false} />
      </div>
    );
  }
  return (
    <Frame className={className}>
      <div className="absolute inset-[9%] flex flex-col items-center justify-between py-[6%] text-center">
        <span className="gold-text font-medium leading-none text-[clamp(0.8rem,14cqw,1.8rem)] tracking-widest">{numeral}</span>
        <svg viewBox="0 0 64 64" className="w-1/2 text-gold/70" fill="none" stroke="currentColor" strokeWidth="1.2" aria-hidden="true">
          <circle cx="32" cy="32" r="22" />
          <circle cx="32" cy="32" r="14" strokeOpacity="0.6" />
          <path d="M32 6v10M32 48v10M6 32h10M48 32h10" strokeOpacity="0.7" />
          <path d="M32 20l3.5 8.5L44 32l-8.5 3.5L32 44l-3.5-8.5L20 32l8.5-3.5z" />
        </svg>
        <span className="gold-text font-medium uppercase leading-tight text-[clamp(0.5rem,8cqw,1rem)] px-1">
          {name}
        </span>
      </div>
    </Frame>
  );
};

export const TarotBack = ({ imageUrl, className = '' }: { imageUrl: string | null; className?: string }) => {
  if (imageUrl) {
    return (
      <div className={`relative w-full h-full overflow-hidden rounded-[10px] border border-gold/70 shadow-card ${className}`}>
        <img src={imageUrl} alt="" className="w-full h-full object-cover" draggable={false} />
      </div>
    );
  }
  return (
    <Frame className={className}>
      <div className="absolute inset-[9%] rounded-[4px] bg-[repeating-linear-gradient(45deg,rgba(212,175,55,0.10)_0_2px,transparent_2px_10px),repeating-linear-gradient(-45deg,rgba(212,175,55,0.10)_0_2px,transparent_2px_10px)]" />
      <div className="absolute inset-0 flex items-center justify-center">
        <svg viewBox="0 0 64 64" className="w-[46%] text-gold/80" fill="none" stroke="currentColor" strokeWidth="1.2" aria-hidden="true">
          <circle cx="32" cy="32" r="26" />
          <path d="M32 10a22 22 0 1 0 0 44a16 16 0 1 1 0-44z" fill="currentColor" fillOpacity="0.18" />
          <circle cx="32" cy="32" r="3" fill="currentColor" />
        </svg>
      </div>
    </Frame>
  );
};
