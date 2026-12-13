// FEAT-219 — reward choice on turn-in: the base reward (always given) plus one of the
// quest's reward variants, picked as a card. Used by the journal, the NPC quest board
// and the NPC dialogue (through `useQuestTurnIn`).
import { useEffect, useState } from 'react';
import { Check, Gift } from 'lucide-react';
import ModalShell from './ModalShell/ModalShell';
import QuestRewardChips, { type QuestRewardChipItem } from './QuestRewardChips';
import type { RewardOption } from '../../types/quests';

interface QuestRewardChoiceModalProps {
  open: boolean;
  questTitle: string;
  baseCurrency: number;
  baseExp: number;
  baseItems: QuestRewardChipItem[];
  /** FEAT-220: the ending reached (its bonus is included in the base reward) */
  endingTitle?: string | null;
  options: RewardOption[];
  submitting: boolean;
  onConfirm: (optionId: number) => void;
  onClose: () => void;
}

const QuestRewardChoiceModal = ({
  open,
  questTitle,
  baseCurrency,
  baseExp,
  baseItems,
  endingTitle,
  options,
  submitting,
  onConfirm,
  onClose,
}: QuestRewardChoiceModalProps) => {
  const [picked, setPicked] = useState<number | null>(null);

  // A fresh choice every time the modal opens (or the variants are reloaded).
  useEffect(() => {
    if (open) setPicked(null);
  }, [open, options]);

  const sorted = [...options].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
  const hasBase = baseCurrency > 0 || baseExp > 0 || baseItems.length > 0;

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Выбор награды"
      icon={<Gift size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      size="md"
      dismissible={!submitting}
      footer={
        <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2.5 w-full">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="w-full sm:w-auto px-5 py-2.5 rounded-[10px] border border-white/[0.16] text-white/65 text-[13px] font-medium uppercase tracking-[0.04em] transition-colors duration-200 ease-site hover:text-white hover:border-white/40 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Отмена
          </button>
          <button
            type="button"
            onClick={() => picked != null && onConfirm(picked)}
            disabled={picked == null || submitting}
            className="w-full sm:w-auto flex items-center justify-center gap-2 px-5 py-2.5 rounded-[10px] border border-stat-energy/50 bg-stat-energy/[0.14] text-stat-energy text-[13px] font-medium uppercase tracking-[0.04em] transition-colors duration-200 ease-site hover:bg-stat-energy/[0.24] disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {submitting ? (
              <span className="w-4 h-4 border-2 border-stat-energy/30 border-t-stat-energy rounded-full animate-spin" />
            ) : (
              <Check size={16} strokeWidth={2.4} className="shrink-0" />
            )}
            Получить
          </button>
        </div>
      }
    >
      <div className="flex flex-col gap-5">
        <p className="text-sm text-white/70 break-words">
          Задание «<span className="text-white">{questTitle}</span>»: выберите одну награду.
        </p>
        {endingTitle && (
          <p className="text-[13px] text-gold-light break-words -mt-2">Концовка: «{endingTitle}»</p>
        )}

        {hasBase && (
          <div className="flex flex-col gap-2">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
              Обязательная награда
            </span>
            <QuestRewardChips currency={baseCurrency} exp={baseExp} items={baseItems} />
          </div>
        )}

        <div className="flex flex-col gap-2">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Награда на выбор
          </span>
          <div role="radiogroup" className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {sorted.map((opt, idx) => {
              const active = picked === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => setPicked(opt.id)}
                  disabled={submitting}
                  className={`flex flex-col gap-2.5 text-left p-3 rounded-card border transition-colors duration-200 ease-site disabled:cursor-not-allowed ${
                    active
                      ? 'border-gold/70 bg-gold/[0.10]'
                      : 'border-white/15 bg-white/[0.03] hover:border-gold/40 hover:bg-white/[0.06]'
                  }`}
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <span
                      className={`w-4 h-4 shrink-0 rounded-full border-[1.5px] flex items-center justify-center ${
                        active ? 'border-gold bg-gold/30' : 'border-white/40'
                      }`}
                    >
                      {active && <span className="w-1.5 h-1.5 rounded-full bg-gold" />}
                    </span>
                    <span className={`text-sm font-medium break-words min-w-0 ${active ? 'text-gold' : 'text-white/85'}`}>
                      {opt.title || `Вариант ${idx + 1}`}
                    </span>
                  </span>
                  <QuestRewardChips
                    currency={opt.reward_currency}
                    exp={opt.reward_exp}
                    items={opt.reward_items}
                    emptyText="Без награды"
                  />
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </ModalShell>
  );
};

export default QuestRewardChoiceModal;
