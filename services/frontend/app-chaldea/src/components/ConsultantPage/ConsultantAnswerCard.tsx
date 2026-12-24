import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { SOURCE_KIND_LABELS } from '../../api/consultant';
import type { ConsultantSource } from '../../api/consultant';

interface ConsultantAnswerCardProps {
  question: string;
  answer?: string;
  sources?: ConsultantSource[];
  /** replaces the answer (the «листает Архив…» placeholder) */
  children?: ReactNode;
}

/** Where to look when the answer cites nothing */
const FALLBACK_LINKS: { to: string; label: string }[] = [
  { to: '/guide/technobook', label: 'Технобук' },
  { to: '/support', label: 'Написать в поддержку' },
];

const chipClass =
  'chip-outline inline-flex max-w-full items-center rounded-full px-3 py-1.5 text-xs font-medium';

/** FEAT-267: one Q&A of the consultant — the player's question on the right, the answer with source chips below */
const ConsultantAnswerCard = ({ question, answer, sources = [], children }: ConsultantAnswerCardProps) => (
  <article className="flex flex-col gap-2.5">
    <div className="ml-auto max-w-[88%] rounded-card border border-white/10 bg-white/[0.07] px-4 py-2.5 text-sm text-white sm:max-w-[75%]">
      <p className="whitespace-pre-wrap break-words">{question}</p>
    </div>
    <div className="gray-bg gold-outline relative max-w-full rounded-card px-4 py-3.5 sm:max-w-[92%] sm:px-5">
      <span className="mb-1.5 block text-[11px] font-medium uppercase tracking-[0.12em] text-gold/80">Консультант</span>
      {children ?? (
        <>
          <p className="whitespace-pre-wrap break-words text-[15px] leading-relaxed text-white/90">{answer}</p>
          <div className="mt-3 flex flex-col gap-2 border-t border-white/[0.06] pt-3 sm:flex-row sm:items-start sm:gap-3">
            <span className="shrink-0 pt-1.5 text-xs text-white/50">
              {sources.length > 0 ? 'Подробнее:' : 'Где поискать:'}
            </span>
            <ul className="flex min-w-0 flex-wrap gap-2">
              {sources.length > 0
                ? sources.map((s) => (
                    <li key={s.url} className="min-w-0 max-w-full">
                      <Link to={s.url} className={chipClass} title={s.title}>
                        <span className="shrink-0 text-gold/80">{SOURCE_KIND_LABELS[s.kind] ?? 'Статья'}</span>
                        <span className="mx-1 shrink-0 text-white/30">→</span>
                        <span className="truncate">{s.title}</span>
                      </Link>
                    </li>
                  ))
                : FALLBACK_LINKS.map((l) => (
                    <li key={l.to}>
                      <Link to={l.to} className={chipClass}>
                        {l.label}
                      </Link>
                    </li>
                  ))}
            </ul>
          </div>
        </>
      )}
    </div>
  </article>
);

export default ConsultantAnswerCard;
