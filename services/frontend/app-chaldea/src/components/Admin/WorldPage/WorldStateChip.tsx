// FEAT-227 — the state chip of a world quest in admin lists: «Мировой · открыт» / «… · закрыт: кем, когда».
import { formatServerDateTime, worldClosedByLabel, type QuestWorldState } from '../../../types/quests';

interface WorldStateChipProps {
  state: QuestWorldState | null;
  /** the editor: the full line (winner, ending, date); lists: a compact chip with the details in the tooltip */
  detailed?: boolean;
}

const CHIP = 'px-2 py-0.5 rounded-full text-[10px] font-medium uppercase shrink-0';

/** «закрыт: сдано · Ашари · концовка «Клуб Лотты» · 14 декабря, 18:30» */
export const worldStateText = (state: QuestWorldState | null): string => {
  if (!state || state.status === 'open') return 'открыт';
  if (state.status === 'reserved') return 'сейчас сдают';
  const parts = [`закрыт: ${worldClosedByLabel(state.closed_by)}`];
  if (state.winner_name) parts.push(state.winner_name);
  if (state.ending_title) parts.push(`концовка «${state.ending_title}»`);
  const at = formatServerDateTime(state.closed_at, true);
  if (at) parts.push(at);
  return parts.join(' · ');
};

const WorldStateChip = ({ state, detailed = false }: WorldStateChipProps) => {
  const closed = state?.status === 'closed';
  const reserved = state?.status === 'reserved';
  const text = worldStateText(state);
  if (detailed) {
    return (
      <span
        className={`text-xs leading-snug break-words min-w-0 ${
          closed ? 'text-site-red' : reserved ? 'text-site-blue' : 'text-stat-energy'
        }`}
      >
        {text.charAt(0).toUpperCase() + text.slice(1)}
      </span>
    );
  }
  return (
    <>
      <span className={`${CHIP} bg-gold/15 text-gold`} title="Мировое событие: единственное в мире, побеждает первый">
        Мировой
      </span>
      <span
        className={`${CHIP} ${
          closed ? 'bg-site-red/20 text-site-red' : reserved ? 'bg-site-blue/20 text-site-blue' : 'bg-stat-energy/20 text-stat-energy'
        }`}
        title={text}
      >
        {closed ? 'Закрыт' : reserved ? 'Сдают' : 'Открыт'}
      </span>
    </>
  );
};

export default WorldStateChip;
