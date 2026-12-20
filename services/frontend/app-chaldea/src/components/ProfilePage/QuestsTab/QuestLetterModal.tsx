// FEAT-249 stage 3 — one letter of the notebook («письмо-зазывалка»). A sealed letter shows only the seal and how
// to open it (a post with «Вскрыть письмо»); the server never sends the text before that.
import { useEffect, useState } from 'react';
import { Mail, MailOpen } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import { apiErrorMessage } from '../../../api/errors';
import { fetchQuestLetter } from '../../../api/questLeads';
import type { QuestLetterView } from '../../../types/questLeads';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';

interface QuestLetterModalProps {
  characterId: number;
  /** The letter to show; null = closed */
  questId: number | null;
  /** The seal from the notebook (shown while loading) */
  sealName?: string | null;
  onClose: () => void;
}

const QuestLetterModal = ({ characterId, questId, sealName, onClose }: QuestLetterModalProps) => {
  const [letter, setLetter] = useState<QuestLetterView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (questId == null) return undefined;
    let alive = true;
    setLoading(true);
    setError(null);
    setLetter(null);
    fetchQuestLetter(questId, characterId)
      .then((data) => {
        if (alive) setLetter(data);
      })
      .catch((err) => {
        if (alive) setError(apiErrorMessage(err, 'Не удалось открыть письмо'));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [questId, characterId, attempt]);

  const sealed = letter ? letter.sealed : true;

  const renderBody = () => {
    if (loading) return <LoadingState />;
    if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
    if (!letter) return null;
    if (letter.sealed) {
      return (
        <div className="book-page rounded-card shadow-page p-5 sm:p-6 flex flex-col items-center gap-3 text-center">
          <Mail size={40} strokeWidth={1.3} className="text-ink-muted" />
          <p className="lore-heading text-lg break-words">Запечатанное письмо от {letter.seal_name}</p>
          <div className="lore-divider w-full" />
          <p className="lore-body text-[15px] sm:text-base">
            Печать ещё цела. Чтобы прочесть письмо, вскройте его в посте: в локации нажмите «+ Добавить действие» и
            выберите «Вскрыть письмо».
          </p>
        </div>
      );
    }
    return (
      <article className="book-page rounded-card shadow-page p-5 sm:p-6 flex flex-col gap-3">
        <div className="flex items-center gap-3 min-w-0">
          {letter.sender_avatar ? (
            <img
              src={letter.sender_avatar}
              alt=""
              className="w-11 h-11 rounded-full object-cover shrink-0 border border-parchment-dark"
            />
          ) : (
            <MailOpen size={28} strokeWidth={1.5} className="text-ink-muted shrink-0" />
          )}
          <p className="lore-heading text-lg break-words min-w-0">Письмо от {letter.seal_name}</p>
        </div>
        <div className="lore-divider" />
        <p className="lore-body text-[15px] sm:text-base whitespace-pre-line break-words">{letter.text}</p>
      </article>
    );
  };

  return (
    <ModalShell
      open={questId != null}
      onClose={onClose}
      title={sealed ? `Запечатанное письмо${sealName ? ` от ${sealName}` : ''}` : 'Письмо'}
      icon={
        sealed ? (
          <Mail size={18} strokeWidth={1.8} className="text-gold" />
        ) : (
          <MailOpen size={18} strokeWidth={1.8} className="text-gold" />
        )
      }
      size="sm"
    >
      {renderBody()}
    </ModalShell>
  );
};

export default QuestLetterModal;
