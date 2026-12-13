// FEAT-221 party quest dialogs, shared by the NPC quest list and (FEAT-222) the quest board:
// «Взять для отряда?» confirmation and the result — who got the quest and who was skipped (and why).
import { Crown, Users } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import { type QuestPartyAcceptResult, formatMinutes } from '../../../types/quests';

/** What the confirmation needs to know about the quest */
export interface PartyConfirmQuest {
  title: string;
  time_limit_minutes?: number | null;
}

interface QuestPartyConfirmModalProps {
  quest: PartyConfirmQuest | null;
  /** a request is in flight — the dialog cannot be dismissed */
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export const QuestPartyConfirmModal = ({ quest, busy, onCancel, onConfirm }: QuestPartyConfirmModalProps) => (
  <ModalShell
    open={quest !== null}
    onClose={onCancel}
    title="Групповое задание"
    icon={<Users size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
    size="sm"
    dismissible={!busy}
    footer={
      <>
        <button type="button" className="btn-line w-full sm:w-auto" onClick={onCancel} disabled={busy}>
          Отмена
        </button>
        <button type="button" className="btn-blue w-full sm:w-auto" onClick={onConfirm} disabled={busy}>
          {busy ? 'Берём…' : 'Взять для отряда'}
        </button>
      </>
    }
  >
    {quest && (
      <div className="flex flex-col gap-2.5 text-sm leading-relaxed">
        <p className="text-white/85 break-words">Взять «{quest.title}» для всего отряда?</p>
        <ul className="flex flex-col gap-1 pl-4 list-disc text-white/65 text-xs sm:text-sm">
          <li>Задание получат все участники отряда, кому оно доступно (уровень, требования, откат).</li>
          <li>Состав фиксируется сейчас: кто вступит в отряд позже, задание не получит.</li>
          <li>Прогресс общий, сдаёт лидер отряда, награду получает каждый участник.</li>
          {quest.time_limit_minutes ? (
            <li>Лимит времени — {formatMinutes(quest.time_limit_minutes)} с этого момента.</li>
          ) : null}
        </ul>
      </div>
    )}
  </ModalShell>
);

export interface PartyAcceptOutcome {
  title: string;
  party: QuestPartyAcceptResult;
}

interface QuestPartyResultModalProps {
  result: PartyAcceptOutcome | null;
  onClose: () => void;
}

export const QuestPartyResultModal = ({ result, onClose }: QuestPartyResultModalProps) => (
  <ModalShell
    open={result !== null}
    onClose={onClose}
    title="Задание взято отрядом"
    icon={<Crown size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
    size="sm"
    footer={
      <button type="button" className="btn-blue w-full sm:w-auto" onClick={onClose}>
        Понятно
      </button>
    }
  >
    {result && (
      <div className="flex flex-col gap-4 text-sm">
        <p className="text-white/85 break-words">«{result.title}»</p>
        <div className="flex flex-col gap-1.5">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Получили задание ({result.party.participants.length})
          </span>
          <ul className="flex flex-col gap-1">
            {result.party.participants.map((p) => (
              <li key={p.character_id} className="flex items-center gap-2 text-stat-energy break-words">
                <span aria-hidden>✓</span>
                <span className="min-w-0">{p.name || `Персонаж #${p.character_id}`}</span>
              </li>
            ))}
          </ul>
        </div>
        {result.party.skipped.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
              Не получили ({result.party.skipped.length})
            </span>
            <ul className="flex flex-col gap-1.5">
              {result.party.skipped.map((p) => (
                <li key={p.character_id} className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-white/80 break-words">{p.name || `Персонаж #${p.character_id}`}</span>
                  <span className="text-site-red/90 text-xs break-words">{p.reason}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    )}
  </ModalShell>
);
