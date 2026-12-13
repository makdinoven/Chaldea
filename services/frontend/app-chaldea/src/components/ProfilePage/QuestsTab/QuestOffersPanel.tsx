// FEAT-224 — «Предложенные задания»: open offers of a GM at the top of the journal. Each offer is a letter on
// parchment (quest title, the GM's message, signed «Летописец») and the quest card in the dark UI (QuestOfferCard)
// with «Принять» / «Отказаться». An unavailable offer (quest deleted / switched off / already taken) is dimmed with
// the reason and only «Убрать». Taking reuses the FEAT-223 flow (party confirm + result dialogs).
import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { Feather, MailOpen, X } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import QuestOfferCard from '../../pages/LocationPage/QuestOfferCard';
import useQuestOfferTake from '../../pages/LocationPage/useQuestOfferTake';
import PanelShell from '../PanelShell';
import LoadingState from '../shared/LoadingState';
import PanelCounter from '../shared/PanelCounter';
import { apiErrorMessage } from '../../../api/errors';
import { acceptQuestOffer, declineQuestOffer, fetchQuestOffers } from '../../../api/questAssignments';
import {
  QUEST_GM_SIGNATURE,
  QUEST_UPDATED_EVENT,
  type QuestOffer,
  type QuestUpdateEventDetail,
  formatServerDateTime,
} from '../../../types/quests';

interface QuestOffersPanelProps {
  characterId: number;
  /** after an offer was accepted — the journal reloads its active quests */
  onAccepted?: () => void | Promise<void>;
}

/** The GM's letter: title, message, signature and date — in-world text on parchment */
const OfferLetter = ({ offer }: { offer: QuestOffer }) => {
  const date = formatServerDateTime(offer.offered_at);
  return (
    <article className="book-page rounded-card shadow-page p-4 sm:p-6 flex flex-col gap-3 min-w-0">
      <div className="flex items-start gap-2 min-w-0">
        <Feather size={18} strokeWidth={1.6} className="text-ink-muted shrink-0 mt-1" aria-hidden />
        <h3 className="lore-heading text-lg sm:text-xl break-words min-w-0">{offer.quest_title}</h3>
      </div>
      <div className="lore-divider" />
      <p className="lore-body text-base sm:text-lg whitespace-pre-wrap break-words">
        {offer.message || 'Предлагаю вам взяться за это задание.'}
      </p>
      <div className="flex flex-col items-end gap-0.5 text-right">
        <span className="lore-body italic text-base sm:text-lg">— {offer.signature || QUEST_GM_SIGNATURE}</span>
        {date && <span className="text-xs text-ink-muted">{date}</span>}
      </div>
    </article>
  );
};

const QuestOffersPanel = ({ characterId, onAccepted }: QuestOffersPanelProps) => {
  const [offers, setOffers] = useState<QuestOffer[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [declineTarget, setDeclineTarget] = useState<QuestOffer | null>(null);
  const [decliningId, setDecliningId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setOffers(await fetchQuestOffers(characterId));
      setError(null);
    } catch (err) {
      const message = apiErrorMessage(err, 'Не удалось загрузить предложенные задания');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [characterId]);

  useEffect(() => {
    setOffers(null);
    void load();
  }, [load]);

  // A `quest_update` push (offered / assigned / accepted elsewhere) or a take in this tab — reload the offers
  useEffect(() => {
    const onQuestUpdated = (e: Event) => {
      const detail = (e as CustomEvent<QuestUpdateEventDetail>).detail;
      if (detail?.character_id != null && detail.character_id !== characterId) return;
      void load();
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
  }, [characterId, load]);

  const { acceptingId, startTake, dialogs } = useQuestOfferTake({
    characterId,
    // the hook works with quest cards: one open offer per (character, quest) — find it by the quest id
    take: async (quest) => {
      const offer = offers?.find((o) => o.quest_id === quest.id && o.available);
      if (!offer) throw new Error('Предложение не найдено');
      return acceptQuestOffer(offer.assignment_id, characterId);
    },
    onTaken: async () => {
      // QUEST_UPDATED_EVENT (fired by the hook) reloads the offers; the journal is told explicitly too
      await onAccepted?.();
    },
    onFailed: async () => {
      await load();
    },
  });

  const handleDecline = async (offer: QuestOffer, confirmed: boolean) => {
    setDecliningId(offer.assignment_id);
    try {
      const res = await declineQuestOffer(offer.assignment_id, characterId);
      setOffers((prev) => (prev ?? []).filter((o) => o.assignment_id !== offer.assignment_id));
      if (confirmed) toast.success(res?.detail || 'Вы отказались от задания');
      else toast.success('Предложение убрано');
      setDeclineTarget(null);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось отказаться от задания'));
      setDeclineTarget(null);
      await load();
    } finally {
      setDecliningId(null);
    }
  };

  // Hidden while nothing is offered (and on the first load)
  if (offers === null && !error) return null;
  if (offers !== null && offers.length === 0 && !error) return null;

  return (
    <PanelShell
      title="Предложенные задания"
      icon={<MailOpen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      headerExtra={
        <div className="flex items-center gap-2.5">
          {loading && <LoadingState size="xs" />}
          {offers && offers.length > 0 && <PanelCounter>{offers.length}</PanelCounter>}
        </div>
      }
      className="lg:col-span-2"
      bodyClassName="p-3 sm:p-4 lg:p-5 lg:max-h-[70vh] lg:overflow-y-auto gold-scrollbar-wide"
    >

      {error && (offers === null || offers.length === 0) ? (
        <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 p-3 rounded-card border border-site-red/30 bg-site-red/[0.05]">
          <span className="text-sm text-white/75 break-words flex-1 min-w-0">{error}</span>
          <button type="button" className="btn-line w-full sm:w-auto" onClick={() => void load()} disabled={loading}>
            Повторить
          </button>
        </div>
      ) : (
        <div className="flex flex-col gap-6 divide-y divide-white/10 [&>*+*]:pt-6">
          {(offers ?? []).map((offer) => {
            const quest = offer.quest;
            const declining = decliningId === offer.assignment_id;
            if (!offer.available || !quest) {
              return (
                <div
                  key={offer.assignment_id}
                  className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-4 items-start opacity-60"
                >
                  <OfferLetter offer={offer} />
                  <div className="flex flex-col gap-3 min-w-0">
                    <p className="text-sm text-white/75 break-words">
                      {offer.unavailable_reason || 'Задание больше недоступно'}
                    </p>
                    <button
                      type="button"
                      className="btn-line w-full sm:w-auto sm:self-start flex items-center justify-center gap-2"
                      onClick={() => void handleDecline(offer, false)}
                      disabled={declining}
                    >
                      {declining ? <LoadingState size="xs" /> : <X size={14} strokeWidth={2} className="shrink-0" />}
                      Убрать
                    </button>
                  </div>
                </div>
              );
            }
            return (
              <div
                key={offer.assignment_id}
                className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-4 items-start"
              >
                <OfferLetter offer={offer} />
                <div className="flex flex-col gap-3 min-w-0">
                  <QuestOfferCard
                    quest={quest}
                    showSummary
                    hideTitle
                    accepting={acceptingId === quest.id}
                    acceptLabel={quest.is_party ? 'Принять для отряда' : 'Принять'}
                    onAccept={() => startTake(quest)}
                  />
                  <button
                    type="button"
                    className="btn-line w-full"
                    onClick={() => setDeclineTarget(offer)}
                    disabled={declining || acceptingId === quest.id}
                  >
                    Отказаться
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ModalShell
        open={declineTarget !== null}
        onClose={() => setDeclineTarget(null)}
        title="Отказ от предложения"
        icon={<MailOpen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
        size="sm"
        dismissible={decliningId === null}
        footer={
          <>
            <button
              type="button"
              className="btn-line w-full sm:w-auto"
              onClick={() => setDeclineTarget(null)}
              disabled={decliningId !== null}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn-blue w-full sm:w-auto flex items-center justify-center gap-2"
              onClick={() => declineTarget && void handleDecline(declineTarget, true)}
              disabled={decliningId !== null}
            >
              {decliningId !== null && <LoadingState size="xs" />}
              Отказаться
            </button>
          </>
        }
      >
        {declineTarget && (
          <p className="text-sm leading-relaxed text-white/85 break-words">
            Отказаться от задания «{declineTarget.quest_title}»? Предложение исчезнет — вернуть его сможет только{' '}
            {declineTarget.signature || QUEST_GM_SIGNATURE}.
          </p>
        )}
      </ModalShell>
      {dialogs}
    </PanelShell>
  );
};

export default QuestOffersPanel;
