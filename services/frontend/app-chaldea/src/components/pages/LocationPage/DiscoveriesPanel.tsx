// FEAT-223 — «Вы замечаете…»: place discoveries of the location for the character standing in it. A short
// in-world scene on a light parchment strip, the quest's title, «Взять задание» (opens the quest card —
// QuestOfferCard) and «Пройти мимо» (hidden until the next arrival). Hidden when there is nothing to notice.
import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { ChevronDown, ChevronUp, Eye, Footprints } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import { dismissDiscovery, fetchLocationDiscoveries, takeDiscovery } from '../../../api/questSources';
import { type LocationDiscovery, QUEST_UPDATED_EVENT } from '../../../types/quests';
import QuestOfferCard from './QuestOfferCard';
import useQuestOfferTake from './useQuestOfferTake';

interface DiscoveriesPanelProps {
  locationId: number;
  characterId: number;
}

const DiscoveriesPanel = ({ locationId, characterId }: DiscoveriesPanelProps) => {
  const [discoveries, setDiscoveries] = useState<LocationDiscovery[]>([]);
  const [openId, setOpenId] = useState<number | null>(null);
  const [dismissingId, setDismissingId] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await fetchLocationDiscoveries(locationId, characterId);
      setDiscoveries(Array.isArray(res.discoveries) ? res.discoveries : []);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось осмотреться в локации'), { id: 'discoveries-error' });
    }
  }, [locationId, characterId]);

  useEffect(() => {
    setDiscoveries([]);
    setOpenId(null);
    void load();
  }, [load]);

  // A quest push (a discovery here, a quest taken / failed elsewhere) refreshes the block
  useEffect(() => {
    const onQuestUpdate = () => void load();
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdate);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdate);
  }, [load]);

  const { acceptingId, startTake, dialogs } = useQuestOfferTake({
    characterId,
    take: (quest) => takeDiscovery(locationId, quest.id, characterId),
    onTaken: async () => {
      setOpenId(null);
      await load();
    },
    onFailed: load,
  });

  const passBy = async (questId: number) => {
    setDismissingId(questId);
    try {
      await dismissDiscovery(locationId, questId, characterId);
      setDiscoveries((prev) => prev.filter((d) => d.quest.id !== questId));
      if (openId === questId) setOpenId(null);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось пройти мимо'));
      await load();
    } finally {
      setDismissingId(null);
    }
  };

  if (discoveries.length === 0) return <>{dialogs}</>;

  return (
    <section className="flex flex-col gap-3" aria-label="Вы замечаете">
      {discoveries.map(({ quest, discovery_text: scene }) => {
        const open = openId === quest.id;
        return (
          <article
            key={quest.id}
            className="rounded-card border border-gold/25 bg-black/30 backdrop-blur-sm p-3 sm:p-5 flex flex-col gap-3 min-w-0"
          >
            <div className="flex items-center gap-2 min-w-0">
              <Eye size={18} strokeWidth={1.8} className="text-gold shrink-0" />
              <h3 className="font-lore text-gold-light text-lg sm:text-xl leading-tight break-words">Вы замечаете…</h3>
            </div>

            {scene && (
              <p className="font-serif text-white/85 text-base sm:text-lg leading-relaxed whitespace-pre-wrap break-words border-l-2 border-gold/30 pl-3">
                {scene}
              </p>
            )}

            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 sm:gap-4 min-w-0">
              <span className="text-white text-sm sm:text-base font-medium break-words min-w-0">{quest.title}</span>
              <div className="flex flex-col sm:flex-row gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => setOpenId(open ? null : quest.id)}
                  aria-expanded={open}
                  className="w-full sm:w-auto px-4 py-2 rounded-card border border-gold/50 bg-gold/10 text-gold text-xs sm:text-sm font-medium uppercase tracking-wide hover:bg-gold/20 hover:border-gold/80 transition-all duration-200 flex items-center justify-center gap-1.5"
                >
                  {open ? <ChevronUp size={15} strokeWidth={2} /> : <ChevronDown size={15} strokeWidth={2} />}
                  {open ? 'Свернуть' : 'Взять задание'}
                </button>
                <button
                  type="button"
                  onClick={() => void passBy(quest.id)}
                  disabled={dismissingId === quest.id || acceptingId === quest.id}
                  className="btn-line w-full sm:w-auto text-xs sm:text-sm flex items-center justify-center gap-1.5 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Footprints size={15} strokeWidth={1.8} className="shrink-0" />
                  Пройти мимо
                </button>
              </div>
            </div>

            {open && (
              <div className="pt-3 border-t border-white/10">
                <QuestOfferCard
                  quest={quest}
                  showSummary
                  hideTitle
                  accepting={acceptingId === quest.id}
                  onAccept={() => startTake(quest)}
                />
              </div>
            )}
          </article>
        );
      })}
      {dialogs}
    </section>
  );
};

export default DiscoveriesPanel;
