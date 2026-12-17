// FEAT-223 — the source-agnostic body of a quest offer, extracted from FEAT-222's BoardNoteDetail: labels,
// «Провал, если…», rewards (+ variants), where it is turned in, «Нужно: …» and the action — «Взять задание» /
// «Взять для отряда» / «Пока нельзя взять» (or the character's status). Board notes, read notes and place
// discoveries all render it; the in-world part (notice, note text, scene) stays with the caller.
import { AlertTriangle, CheckCircle2, Clock, Hourglass, Lock, MapPin, RotateCcw, Users, XCircle } from 'lucide-react';
import QuestRewardChips from '../../CommonComponents/QuestRewardChips';
import QuestCourierLines from '../../CommonComponents/QuestCourierLines';
import WorldQuestBadge from '../../CommonComponents/WorldQuestBadge';
import QuestRepeatDeadlineHint from '../../CommonComponents/QuestRepeatDeadlineHint';
import QuestRequirementText from '../../CommonComponents/QuestRequirementText';
import { type QuestOfferCardData, formatMinutes, formatServerDateTime } from '../../../types/quests';

const QUEST_TYPE_LABELS: Record<string, string> = {
  standard: 'Обычное',
  daily: 'Ежедневное',
  repeatable: 'Повторяемое',
  // FEAT-227
  weekly: 'Еженедельное',
};

/** Small info chip (dark UI) */
const chipClass = (tone: 'blue' | 'gold' | 'red' | 'epic' | 'muted'): string =>
  `inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] sm:text-xs font-medium shrink-0 ${
    {
      blue: 'bg-site-blue/15 text-site-blue',
      gold: 'bg-gold/15 text-gold',
      red: 'bg-site-red/15 text-site-red',
      epic: 'bg-rarity-epic/15 text-rarity-epic',
      muted: 'bg-white/10 text-white/70',
    }[tone]
  }`;

/** Sorted first-stage objectives of a card */
export const sortedObjectives = (quest: QuestOfferCardData) =>
  [...(quest.objectives ?? [])].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);

/** «Сдавать: …»; `ownBoardId` = the board the card is opened at (a board quest's own board reads «на этой доске») */
const turnInText = (quest: QuestOfferCardData, ownBoardId?: number): string | null => {
  if (quest.turn_in_mode === 'board') {
    if (ownBoardId != null && (quest.turn_in_board_id == null || quest.turn_in_board_id === ownBoardId)) {
      return 'Сдавать: на этой доске';
    }
    const place = quest.turn_in_location_name ? ` (${quest.turn_in_location_name})` : '';
    return quest.turn_in_board_name
      ? `Сдавать: на доске «${quest.turn_in_board_name}»${place}`
      : `Сдавать: на доске объявлений${place}`;
  }
  if (quest.turn_in_mode === 'npc') {
    return quest.turn_in_npc_name ? `Сдавать: у НПС «${quest.turn_in_npc_name}»` : 'Сдавать: у НПС';
  }
  return 'Сдавать: из журнала заданий';
};

interface QuestOfferCardProps {
  quest: QuestOfferCardData;
  accepting: boolean;
  onAccept: () => void;
  /** title, description and objectives in the dark UI (when the caller has no parchment for them) */
  showSummary?: boolean;
  /** with `showSummary`: the caller already shows the title */
  hideTitle?: boolean;
  /** the board the card is opened at (board notes only) */
  ownBoardId?: number;
  /** why the character cannot take it here and now (e.g. «Взять можно, только находясь у этой доски») */
  blockedHint?: string | null;
  /** FEAT-224: the accept button text (default «Взять задание» / «Взять для отряда») */
  acceptLabel?: string;
}

const QuestOfferCard = ({
  quest,
  accepting,
  onAccept,
  showSummary = false,
  hideTitle = false,
  ownBoardId,
  blockedHint,
  acceptLabel,
}: QuestOfferCardProps) => {
  const lockedReason = quest.player_status === 'available' ? quest.locked_reason : null;
  const hasUnmet = (quest.requirements ?? []).some((r) => !r.met);
  const lockedButtonText =
    lockedReason && hasUnmet && lockedReason.startsWith('Нужно:') ? 'Пока нельзя взять' : lockedReason;
  const rewardOptions = [...(quest.reward_options ?? [])].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
  const objectives = sortedObjectives(quest);
  const cooldown = quest.retry_cooldown_minutes ?? 0;
  const turnIn = turnInText(quest, ownBoardId);

  return (
    <div className="flex flex-col gap-5">
      {showSummary && (
        <div className="flex flex-col gap-2 min-w-0">
          {!hideTitle && (
            <h3 className="text-white text-base sm:text-lg font-medium leading-snug break-words">{quest.title}</h3>
          )}
          {quest.description && (
            <p className="text-white/70 text-sm leading-relaxed whitespace-pre-wrap break-words">{quest.description}</p>
          )}
          {objectives.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className="text-white/50 text-xs uppercase font-medium tracking-[0.06em]">Что сделать</span>
              <ul className="flex flex-col gap-1 pl-4 list-disc marker:text-gold/60">
                {objectives.map((o) => (
                  <li key={o.id} className="text-white/80 text-sm break-words">
                    {o.description}
                    {o.target_count > 1 ? ` — ${o.target_count}` : ''}
                  </li>
                ))}
              </ul>
              {quest.has_stages && (
                <span className="text-xs italic text-white/50">
                  Задание из нескольких этапов — дальнейшие откроются по ходу дела.
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* Labels */}
      <div className="flex flex-wrap gap-1.5">
        {quest.is_world && <WorldQuestBadge />}
        <span className={chipClass('muted')}>{QUEST_TYPE_LABELS[quest.quest_type] ?? quest.quest_type}</span>
        {quest.time_limit_minutes ? (
          <span className={chipClass('blue')} title="Время на выполнение — с момента взятия">
            <Hourglass size={11} strokeWidth={2} className="shrink-0" />
            Лимит: {formatMinutes(quest.time_limit_minutes)}
          </span>
        ) : null}
        {quest.is_party && (
          <span className={chipClass('epic')} title="Берёт лидер отряда, прогресс общий, награда каждому">
            <Users size={11} strokeWidth={2} className="shrink-0" />
            Групповое
          </span>
        )}
        {quest.fail_is_final ? (
          <span className={chipClass('red')} title="После провала задание взять снова нельзя">
            <Lock size={11} strokeWidth={2} className="shrink-0" />
            Провал окончательный
          </span>
        ) : cooldown > 0 ? (
          <span className={chipClass('gold')} title="Через сколько можно взять снова после провала">
            <RotateCcw size={11} strokeWidth={2} className="shrink-0" />
            Провал — снова через {formatMinutes(cooldown)}
          </span>
        ) : null}
      </div>

      {/* FEAT-242: a daily / weekly quest has a deadline counted from the take */}
      <QuestRepeatDeadlineHint quest={quest} />

      {/* What fails the quest */}
      {(quest.fail_conditions?.length ?? 0) > 0 && (
        <div className="flex items-start gap-2 text-xs sm:text-sm">
          <AlertTriangle size={15} strokeWidth={2} className="text-site-red shrink-0 mt-px" />
          <div className="flex flex-col gap-0.5 min-w-0">
            <span className="text-site-red">Провал, если:</span>
            <ul className="flex flex-col gap-0.5 pl-4 list-disc marker:text-site-red/60">
              {quest.fail_conditions.map((fc, idx) => (
                <li key={`${fc.kind}-${idx}`} className="text-white/70 break-words">
                  {fc.text}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {/* FEAT-229: issued at accept + the failure penalty */}
      <QuestCourierLines info={quest} />

      {/* Rewards */}
      <div className="flex flex-col gap-2">
        <span className="text-white/50 text-xs uppercase font-medium tracking-[0.06em]">Награда</span>
        <QuestRewardChips
          currency={quest.reward_currency}
          exp={quest.reward_exp}
          items={quest.reward_items ?? []}
          shadow={quest.reward_shadow ?? 0}
          titles={quest.reward_titles}
          emptyText={rewardOptions.length > 0 ? undefined : 'Без награды'}
        />
        {rewardOptions.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-white/50 text-xs">На выбор (одна, при сдаче):</span>
            {rewardOptions.map((opt, idx) => (
              <div key={opt.id} className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-3 min-w-0">
                <span className="text-white/70 text-xs shrink-0 break-words">{opt.title || `Вариант ${idx + 1}`}</span>
                <QuestRewardChips currency={opt.reward_currency} exp={opt.reward_exp} items={opt.reward_items} />
              </div>
            ))}
          </div>
        )}
      </div>

      {turnIn && (
        <p className="flex items-start gap-1.5 text-xs text-gold-light/80 break-words">
          <MapPin size={13} strokeWidth={2} className="shrink-0 mt-px" />
          <span className="min-w-0">{turnIn}</span>
        </p>
      )}

      {/* «Нужно: …» — met lines greyed out and crossed */}
      {lockedReason && hasUnmet && (
        <div className="flex flex-col gap-1">
          <span className="text-white/60 text-xs uppercase font-medium">Нужно:</span>
          <ul className="flex flex-col gap-1">
            {quest.requirements.map((req, idx) => (
              <li
                key={`${req.kind}-${idx}`}
                className={`flex items-start gap-2 text-xs break-words ${
                  req.met ? 'text-white/35 line-through' : 'text-site-red/90'
                }`}
              >
                <span className="shrink-0 mt-px" aria-hidden>
                  {req.met ? '✓' : '✗'}
                </span>
                <QuestRequirementText requirement={req} />
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Action */}
      {lockedReason ? (
        <button
          type="button"
          disabled
          className="w-full px-4 py-2.5 rounded-card border border-white/15 bg-white/[0.03] text-white/60 text-xs sm:text-sm font-medium tracking-wide cursor-not-allowed flex items-center justify-center gap-2 text-center"
        >
          <Lock size={16} strokeWidth={2} className="shrink-0" />
          <span className="break-words">{lockedButtonText}</span>
        </button>
      ) : quest.player_status === 'active' ? (
        <div className="w-full px-4 py-2.5 rounded-card border border-site-blue/50 bg-site-blue/10 text-site-blue text-sm font-medium uppercase tracking-wide flex items-center justify-center gap-2">
          <Clock size={16} strokeWidth={2} className="shrink-0" />
          Задание взято
        </div>
      ) : quest.player_status === 'completed' ? (
        <div className="w-full px-4 py-2.5 rounded-card border border-stat-energy/50 bg-stat-energy/10 text-stat-energy text-sm font-medium tracking-wide flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 text-center">
          <span className="flex items-center gap-2 uppercase">
            <CheckCircle2 size={16} strokeWidth={2} className="shrink-0" />
            Задание выполнено
          </span>
          {formatServerDateTime(quest.available_again_at) && (
            <span className="text-xs text-white/60 normal-case">
              доступно снова {formatServerDateTime(quest.available_again_at)}
            </span>
          )}
        </div>
      ) : quest.player_status === 'failed_final' ? (
        <div className="w-full px-4 py-2.5 rounded-card border border-site-red/40 bg-site-red/[0.08] text-site-red text-sm font-medium tracking-wide flex items-center justify-center gap-2 text-center">
          <XCircle size={16} strokeWidth={2} className="shrink-0" />
          <span className="uppercase">Провалено — закрыто навсегда</span>
        </div>
      ) : quest.player_status === 'cooldown' ? (
        <div className="w-full px-4 py-2.5 rounded-card border border-gold/30 bg-gold/[0.06] text-gold text-sm font-medium tracking-wide flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 text-center">
          <span className="flex items-center gap-2 uppercase">
            <Lock size={16} strokeWidth={2} className="shrink-0" />
            Задание провалено
          </span>
          <span className="text-xs text-white/65 normal-case">
            {formatServerDateTime(quest.available_again_at)
              ? `Можно взять снова: ${formatServerDateTime(quest.available_again_at)}`
              : 'Скоро можно будет взять снова'}
          </span>
        </div>
      ) : blockedHint ? (
        <button
          type="button"
          disabled
          className="w-full px-4 py-2.5 rounded-card border border-white/15 bg-white/[0.03] text-white/60 text-xs sm:text-sm font-medium tracking-wide cursor-not-allowed flex items-center justify-center gap-2 text-center"
        >
          <MapPin size={16} strokeWidth={2} className="shrink-0" />
          {blockedHint}
        </button>
      ) : (
        <button
          type="button"
          onClick={onAccept}
          disabled={accepting}
          className="w-full px-4 py-2.5 rounded-card border border-gold/50 bg-gold/10 text-gold text-sm font-medium uppercase tracking-wide hover:bg-gold/20 hover:border-gold/80 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 flex items-center justify-center gap-2"
        >
          {accepting ? (
            <div className="w-4 h-4 border-2 border-gold/30 border-t-gold rounded-full animate-spin" />
          ) : (
            <CheckCircle2 size={16} strokeWidth={2} className="shrink-0" />
          )}
          {acceptLabel ?? (quest.is_party ? 'Взять для отряда' : 'Взять задание')}
        </button>
      )}
    </div>
  );
};

export default QuestOfferCard;
