// FEAT-253 — the «Сопроводить жителя» block under an `escort_npc` objective of the journal (QuestDetail).
// Shows the NPC, where he waits / where he goes, the running attempt's countdown and the «Взять с собой» button.
// Failures are soft (owner, 20.12): a timed-out / interrupted attempt sends the NPC home and the player may start
// again — the block says so. After a start the journal is refreshed through QUEST_UPDATED_EVENT.
import { useState } from 'react';
import toast from 'react-hot-toast';
import { Footprints, Hourglass, Info, MapPin, RotateCcw, UserRound } from 'lucide-react';
import { startEscort } from '../../../api/questEscorts';
import { apiErrorMessage } from '../../../api/errors';
import { useCountdownTo } from '../../../hooks/useCountdown';
import { QUEST_UPDATED_EVENT, type EscortState } from '../../../types/quests';

interface EscortObjectiveRowProps {
  characterId: number;
  /** the journal entry id (`character_quest_id`) */
  characterQuestId: number;
  objectiveId: number;
  escort: EscortState;
  /** called when the countdown hits zero — the host re-reads the journal */
  onExpire?: () => void;
}

/** «2 ч 30 мин» / «45 мин» / «3 д» of a limit in minutes */
const formatLimit = (minutes: number | null): string | null => {
  if (!minutes || minutes <= 0) return null;
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  const parts: string[] = [];
  if (days) parts.push(`${days} д`);
  if (hours) parts.push(`${hours} ч`);
  if (mins) parts.push(`${mins} мин`);
  return parts.join(' ');
};

const RETRY_NOTE = 'Задание не провалено: можно попробовать снова — время пойдёт заново.';

const EscortObjectiveRow = ({
  characterId,
  characterQuestId,
  objectiveId,
  escort,
  onExpire,
}: EscortObjectiveRowProps) => {
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const active = escort.state === 'active';
  const countdown = useCountdownTo(active ? escort.deadline_at : null, onExpire);
  const npcName = escort.npc_name ?? 'Житель';
  const destination = escort.destination_location_name ?? 'место назначения';
  const limit = formatLimit(escort.time_limit_minutes);

  const start = async () => {
    if (starting) return;
    setStarting(true);
    setError(null);
    try {
      const res = await startEscort(characterId, characterQuestId, objectiveId);
      toast.success(res.detail || `«${npcName}» идёт с вами`);
      window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
    } catch (err) {
      const msg = apiErrorMessage(err, 'Не удалось взять жителя с собой');
      setError(msg);
      toast.error(msg);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="flex flex-col gap-2 min-w-0 rounded-card border border-white/10 bg-white/[0.03] px-3 py-2.5">
      <div className="flex items-center gap-2.5 min-w-0">
        {escort.npc_avatar ? (
          <img
            src={escort.npc_avatar}
            alt={npcName}
            className="w-9 h-9 rounded-full object-cover shrink-0 border border-gold/30"
          />
        ) : (
          <span className="w-9 h-9 rounded-full shrink-0 border border-gold/30 flex items-center justify-center text-gold/70">
            <UserRound size={18} strokeWidth={1.6} />
          </span>
        )}
        <div className="flex flex-col min-w-0">
          <span className="text-[13px] text-white/85 font-medium break-words">{npcName}</span>
          <span className="flex items-center gap-1 text-[11px] text-white/50 break-words">
            <MapPin size={11} strokeWidth={2} className="shrink-0" />
            <span className="min-w-0">до «{destination}»{limit ? ` · на дорогу ${limit}` : ''}</span>
          </span>
        </div>
      </div>

      {active && (
        <div className="flex flex-col gap-1 text-[12px] min-w-0">
          <span className="flex items-start gap-1.5 text-stat-energy break-words">
            <Footprints size={13} strokeWidth={2} className="shrink-0 mt-px" />
            <span className="min-w-0">
              {escort.leader_character_id === characterId || !escort.leader_name
                ? `«${npcName}» идёт с вами — ведите его в «${destination}»`
                : `«${npcName}» идёт с лидером отряда «${escort.leader_name}»`}
            </span>
          </span>
          {escort.deadline_at && (
            <span className="flex items-center gap-1.5 text-gold-light/85">
              <Hourglass size={12} strokeWidth={2} className="shrink-0" />
              {countdown.remaining > 0 ? `Осталось ${countdown.formatted}` : 'Время вышло'}
            </span>
          )}
          <span className="text-[11px] text-white/45 break-words">
            Если время выйдет или вы попадёте в тюрьму, житель вернётся домой — задание не провалится, можно будет
            начать снова.
          </span>
        </div>
      )}

      {escort.state === 'waiting' && (
        <div className="flex flex-col gap-2 min-w-0">
          {escort.last_attempt_text && (
            <span className="flex items-start gap-1.5 text-[12px] text-gold-light/85 break-words">
              <RotateCcw size={13} strokeWidth={2} className="shrink-0 mt-px" />
              <span className="min-w-0">
                {escort.last_attempt_text}. {RETRY_NOTE}
              </span>
            </span>
          )}
          {escort.start_hint && (
            <span className="flex items-start gap-1.5 text-[12px] text-white/60 break-words">
              <Info size={13} strokeWidth={2} className="shrink-0 mt-px" />
              <span className="min-w-0">{escort.start_hint}</span>
            </span>
          )}
          {escort.can_start && (
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
              <button
                type="button"
                onClick={start}
                disabled={starting}
                className="btn-blue !text-xs !px-5 !py-2 min-h-[40px] w-full sm:w-auto disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {starting ? 'Берём с собой…' : 'Взять с собой'}
              </button>
              {limit && (
                <span className="text-[11px] text-white/45">Время пойдёт с этого момента: {limit}</span>
              )}
            </div>
          )}
          {error && (
            <span role="alert" className="text-xs text-site-red break-words">
              {error}
            </span>
          )}
        </div>
      )}
    </div>
  );
};

export default EscortObjectiveRow;
