// FEAT-258 — the steps of a quest. `QuestCardSteps` = the «Что предстоит» / «Что сделать» block of a quest card
// (NPC window, board notice, read note, discovery, GM offer); `QuestJournalSteps` = «Дальше по заданию» in the journal.
// The server sends the path only up to the first fork, and nothing at all for a hidden quest (`stage_path` = null).
import { GitFork } from 'lucide-react';
import type { QuestCardObjective, QuestStagePath, QuestStagePathStep } from '../../types/quests';

type StepsTone = 'dark' | 'parchment';

const TONES: Record<
  StepsTone,
  { header: string; near: string; far: string; nearSmall: string; farSmall: string; current: string; note: string; marker: string; fork: string }
> = {
  dark: {
    header: 'text-white/50 text-xs uppercase font-medium tracking-[0.06em]',
    near: 'text-white/90 text-sm',
    far: 'text-white/55 text-sm',
    nearSmall: 'text-white/75 text-xs sm:text-[13px]',
    farSmall: 'text-white/50 text-xs sm:text-[13px]',
    current: 'text-gold-light text-sm font-medium',
    note: 'text-white/50 text-xs',
    marker: 'marker:text-gold/60',
    fork: 'text-site-blue text-xs sm:text-[13px]',
  },
  parchment: {
    header: 'text-xs uppercase tracking-[0.08em] text-ink-muted',
    near: 'lore-body text-[15px] font-semibold',
    far: 'lore-body text-[15px] !text-ink-muted',
    nearSmall: 'lore-body text-sm',
    farSmall: 'lore-body text-sm !text-ink-muted',
    current: 'lore-body text-[15px] font-semibold',
    note: 'text-xs text-ink-muted',
    marker: 'marker:text-ink/50',
    fork: 'lore-body text-sm',
  },
};

const objectiveText = (o: { description: string; target_count: number }): string =>
  o.target_count > 1 ? `${o.description} — ${o.target_count}` : o.description;

/** The note of a hidden quest: it promises nothing, so it also fits the last stage */
export const QuestHiddenStepsNote = ({ tone = 'dark' }: { tone?: StepsTone }) => (
  <span className={`${TONES[tone].note} italic break-words`}>Что будет дальше, пока неизвестно</span>
);

interface StepListProps {
  path: QuestStagePath;
  tone: StepsTone;
  startNumber?: number;
  /** the journal: the first step is where the holder stands — highlighted, its objectives are shown elsewhere */
  firstIsCurrent?: boolean;
  /** draw the «Дальше зависит от вашего решения» line */
  showDecision: boolean;
}

const StepList = ({ path, tone, startNumber = 1, firstIsCurrent = false, showDecision }: StepListProps) => {
  const t = TONES[tone];
  const titleClass = (idx: number): string => {
    if (idx > 0) return t.far;
    return firstIsCurrent ? t.current : t.near;
  };
  const stepObjectives = (step: QuestStagePathStep, idx: number) =>
    firstIsCurrent && idx === 0 ? [] : step.objectives;

  return (
    <ol className="flex flex-col gap-2 min-w-0">
      {path.stages.map((step, idx) => {
        const objectives = stepObjectives(step, idx);
        return (
          <li
            key={`${idx}-${step.title}`}
            aria-current={firstIsCurrent && idx === 0 ? 'step' : undefined}
            className="flex items-start gap-2 min-w-0"
          >
            <span className={`${titleClass(idx)} shrink-0 tabular-nums`}>{startNumber + idx}.</span>
            <div className="flex flex-col gap-1 min-w-0">
              <span className={`${titleClass(idx)} break-words`}>{step.title}</span>
              {objectives.length > 0 && (
                <ul className={`flex flex-col gap-0.5 pl-4 list-disc ${t.marker}`}>
                  {objectives.map((o, oIdx) => (
                    <li key={oIdx} className={`${idx === 0 ? t.nearSmall : t.farSmall} break-words`}>
                      {objectiveText(o)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </li>
        );
      })}
      {showDecision && (
        <li className={`flex items-start gap-2 min-w-0 ${t.fork}`}>
          <GitFork size={14} strokeWidth={1.8} className="shrink-0 mt-0.5" aria-hidden />
          <span className="min-w-0 break-words">Дальше зависит от вашего решения</span>
        </li>
      )}
    </ol>
  );
};

interface QuestCardStepsProps {
  /** `objectives` = the first stage only (or all of a stageless quest) */
  quest: { objectives?: QuestCardObjective[] | null; has_stages?: boolean; stage_path?: QuestStagePath | null };
  tone?: StepsTone;
  className?: string;
}

/** The block of a quest card; renders nothing when there is nothing to say */
export const QuestCardSteps = ({ quest, tone = 'dark', className = '' }: QuestCardStepsProps) => {
  const t = TONES[tone];
  const path = quest.has_stages ? quest.stage_path ?? null : null;
  const objectives = [...(quest.objectives ?? [])].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
  if (!path && objectives.length === 0 && !quest.has_stages) return null;

  return (
    <div className={`flex flex-col gap-1.5 min-w-0 ${className}`}>
      {tone === 'parchment' && <div className="lore-divider my-1" />}
      {path ? (
        <>
          <span className={t.header}>Что предстоит</span>
          <StepList path={path} tone={tone} showDecision={path.decision_ahead} />
        </>
      ) : (
        <>
          {objectives.length > 0 && (
            <>
              <span className={t.header}>Что сделать</span>
              <ul className={`flex flex-col gap-1 pl-4 list-disc ${t.marker}`}>
                {objectives.map((o) => (
                  <li key={o.id} className={`${tone === 'parchment' ? t.nearSmall : 'text-white/80 text-sm'} break-words`}>
                    {objectiveText(o)}
                  </li>
                ))}
              </ul>
            </>
          )}
          {quest.has_stages && <QuestHiddenStepsNote tone={tone} />}
        </>
      )}
    </div>
  );
};

interface QuestJournalStepsProps {
  /** `stages[0]` = the holder's current stage */
  path: QuestStagePath;
  currentNumber: number;
  /** the fork banner of the current stage already says a decision is due */
  awaitingChoice: boolean;
}

export const QuestJournalSteps = ({ path, currentNumber, awaitingChoice }: QuestJournalStepsProps) => (
  <StepList
    path={path}
    tone="dark"
    startNumber={currentNumber}
    firstIsCurrent
    showDecision={path.decision_ahead && !awaitingChoice}
  />
);

/** Is there anything beyond the current stage to show in «Дальше по заданию»? */
export const hasJournalSteps = (path: QuestStagePath | null | undefined, awaitingChoice: boolean): boolean =>
  !!path && (path.stages.length > 1 || (path.decision_ahead && !awaitingChoice));
