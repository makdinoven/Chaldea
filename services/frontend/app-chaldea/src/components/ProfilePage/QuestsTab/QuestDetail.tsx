// FEAT-151 — QuestsTab detail panel (right column of the master-detail layout):
// header with icon/title/type, description, objectives with progress bars,
// reward chips, «Сдать задание» / «Отказаться» actions.
// FEAT-166 — sits under the «Детали» PanelShell header; shared primitives.
// FEAT-220 — staged quests: current stage, fork hint, ending + its bonus, passed stages.
// FEAT-221 — timer, «Провал, если: …», party block (participants, leader, who turns in).
import { useState } from 'react';
import { motion } from 'motion/react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Check, ChevronDown, Coins, Crown, Feather, Flag, GitFork, MapPin, MessageCircle, Scroll, Star, Users, X } from 'lucide-react';
import QuestRewardChips, {
  QuestShadowChip,
  QuestTitleChips,
  QuestWantedChip,
} from '../../CommonComponents/QuestRewardChips';
import WorldQuestBadge from '../../CommonComponents/WorldQuestBadge';
import QuestCourierLines from '../../CommonComponents/QuestCourierLines';
import { QuestHiddenStepsNote, QuestJournalSteps, hasJournalSteps } from '../../CommonComponents/QuestSteps';
import SectionHeader from '../shared/SectionHeader';
import GoldIconFrame from '../shared/GoldIconFrame';
import LoadingState from '../shared/LoadingState';
import ProgressBar from '../shared/ProgressBar';
import QuestTimer from './QuestTimer';
import RiddleAnswerForm from './RiddleAnswerForm';
import EscortObjectiveRow from './EscortObjectiveRow';
import {
  type ActiveQuestWithPlace,
  type QuestObjective,
  BAG_COUNTED_TYPES,
  QUEST_TYPE_BADGES,
  QUEST_TYPE_LABELS,
  canTurnInFromJournal,
  canTurnInParty,
  endingBonus,
  endingTitle,
  isObjectiveDone,
  isQuestComplete,
  objectiveHint,
  rewardItemName,
} from './questModel';
import { questFoundSourceText, questGmText } from '../../../types/quests';

/** FEAT-218: the counter of one objective — collect counts what is in the bag right now. */
const objectiveCounter = (obj: QuestObjective): string => {
  if (BAG_COUNTED_TYPES.has(obj.objective_type) && obj.held != null) {
    return `в сумке: ${obj.held} из ${obj.target_count}`;
  }
  return `${obj.current_count}/${obj.target_count}`;
};

interface QuestDetailProps {
  quest: ActiveQuestWithPlace;
  completing: boolean;
  abandoning: boolean;
  onComplete: () => void;
  onAbandon: () => void;
  /** FEAT-221: the timer hit zero — re-fetch the journal */
  onExpire?: () => void;
  /** FEAT-225: the journal owner — riddle objectives get an answer box */
  characterId?: number;
}

const QuestDetail = ({
  quest,
  completing,
  abandoning,
  onComplete,
  onAbandon,
  onExpire,
  characterId,
}: QuestDetailProps) => {
  const complete = isQuestComplete(quest);
  const typeLabel = QUEST_TYPE_LABELS[quest.quest_type] ?? quest.quest_type;
  const typeBadge = QUEST_TYPE_BADGES[quest.quest_type] ?? 'text-white/70 bg-white/10';
  const busy = completing || abandoning;
  const shadow = quest.reward_shadow ?? 0; // FEAT-228
  const titles = quest.reward_titles ?? []; // FEAT-233
  const wanted = quest.reward_wanted ?? null; // FEAT-271
  const hasRewards =
    quest.reward_currency > 0 ||
    quest.reward_exp > 0 ||
    (quest.reward_items?.length ?? 0) > 0 ||
    shadow > 0 ||
    titles.length > 0 ||
    !!wanted;
  // FEAT-218 (R5): collect items leave the bag on turn-in
  const takesItems = quest.objectives.some((o) => BAG_COUNTED_TYPES.has(o.objective_type));
  // FEAT-219: NPC-mode quests are handed in at that NPC (in the dialogue / on its quest board)
  const fromJournal = canTurnInFromJournal(quest);
  const atNpc = quest.turn_in_mode === 'npc' && !fromJournal;
  // FEAT-222: board-mode quests are handed in at their notice board (with an «Изучить доску» post)
  const atBoard = quest.turn_in_mode === 'board' && !fromJournal;
  const boardLabel = quest.turn_in_board_name ? `«${quest.turn_in_board_name}»` : '';
  // FEAT-222: where a board quest was taken — «Доска «X» (Локация)» + the customer signature
  const fromBoard = quest.source_type === 'board';
  // FEAT-223: «Найдено: записка «X»» / «Найдено в локации «Y»»
  const foundText = questFoundSourceText(quest);
  // FEAT-224: given by a GM — «Выдано: Летописец» (+ the GM's message); the moderator is never named
  const gmText = questGmText(quest);
  const npcLabel = quest.turn_in_npc_name ? `«${quest.turn_in_npc_name}»` : '';
  const rewardOptions = [...(quest.reward_options ?? [])].sort(
    (a, b) => a.sort_order - b.sort_order || a.id - b.id,
  );
  // FEAT-220: stages (future stages are never sent by the server)
  const stage = quest.has_stages ? quest.current_stage ?? null : null;
  const stagePath = quest.has_stages ? quest.stage_path ?? null : null;
  const pastStages = quest.has_stages ? quest.past_stages ?? [] : [];
  const bonus = endingBonus(quest);
  const [pastOpen, setPastOpen] = useState(false);
  // FEAT-221: party quests are turned in by the party leader (or any participant when he dropped out)
  const party = quest.party ?? null;
  const partyMayTurnIn = canTurnInParty(quest);
  const partyLeader = party?.participants.find((p) => p.character_id === party.leader_character_id) ?? null;
  const failConditions = quest.fail_conditions ?? [];
  const partyHint = complete && party !== null && !partyMayTurnIn;
  // FEAT-236: the quest can be handed in right here, from the journal
  const canTurnInHere = complete && fromJournal && partyMayTurnIn;
  const leaderLabel = partyLeader?.name ? ` «${partyLeader.name}»` : '';
  const turnInPlace = quest.turn_in_location_name ? ` (${quest.turn_in_location_name})` : '';

  // FEAT-236: one «Сдать задание» button, rendered in the top banner and at the bottom of the card
  const renderTurnInButton = (className: string) => (
    <button
      type="button"
      onClick={onComplete}
      disabled={busy}
      className={`w-full flex items-center justify-center gap-2 px-4 py-3 rounded-[10px] border border-stat-energy/50 bg-stat-energy/[0.14] text-stat-energy text-[13px] font-medium uppercase tracking-[0.04em] cursor-pointer transition-colors duration-200 ease-site hover:bg-stat-energy/[0.24] disabled:opacity-50 disabled:cursor-not-allowed ${className}`}
    >
      {completing ? (
        <LoadingState size="xs" />
      ) : (
        <Check size={16} strokeWidth={2.4} className="shrink-0" />
      )}
      Сдать задание
    </button>
  );

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25, ease: 'easeOut' }}
      className="flex flex-col flex-1 min-h-0"
    >
      {/* Identity band: icon + title + type badges */}
      <div className="flex items-start gap-4 px-4 py-4 lg:px-5 border-b border-white/10 shrink-0">
        <GoldIconFrame size={56} glow>
          <Scroll size={24} strokeWidth={1.6} className="text-gold/70" />
        </GoldIconFrame>
        <div className="flex flex-col gap-2 flex-1 min-w-0">
          <h3 className="text-white text-lg sm:text-xl font-medium leading-tight">
            {quest.title}
          </h3>
          <div className="flex items-center gap-2 flex-wrap">
            <span
              className={`text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded ${typeBadge}`}
            >
              {typeLabel}
            </span>
            {complete && (
              <span className="text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded text-stat-energy bg-stat-energy/[0.16]">
                Выполнено
              </span>
            )}
            {party && (
              <span className="flex items-center gap-1 text-[10px] font-medium uppercase tracking-[0.06em] px-2 py-0.5 rounded text-rarity-epic bg-rarity-epic/[0.14]">
                <Users size={11} strokeWidth={2} className="shrink-0" />
                Групповое
              </span>
            )}
            {/* FEAT-227 */}
            {quest.is_world && <WorldQuestBadge />}
          </div>
          {quest.is_world && (
            <span className="text-xs text-white/55 leading-snug">
              Это мировое событие: дело может сделать кто-то другой — побеждает первый, кто сдаст.
            </span>
          )}
        </div>
      </div>

      {/* FEAT-236: «Готово к сдаче» — pinned under the header so a long quest does not hide the turn-in */}
      {complete && (
        <div className="shrink-0 px-4 pt-4 lg:px-5">
          <div className="flex flex-col sm:flex-row sm:items-center gap-3 p-3 rounded-[10px] border border-stat-energy/[0.35] bg-stat-energy/10">
            <div className="flex items-start gap-2.5 flex-1 min-w-0">
              <span className="mt-[5px] w-2 h-2 shrink-0 rounded-full bg-stat-energy shadow-[0_0_8px_rgba(136,179,50,0.8)]" />
              <div className="flex flex-col gap-1 min-w-0 text-[13px] leading-snug">
                {canTurnInHere ? (
                  <>
                    <span className="text-stat-energy font-medium">Готово к сдаче</span>
                    <span className="text-white/55 text-xs break-words">
                      {takesItems
                        ? 'Все задачи выполнены. При сдаче предметы для задач «Собрать» будут забраны из сумки.'
                        : 'Все задачи выполнены — можно сдать прямо отсюда.'}
                    </span>
                  </>
                ) : partyHint ? (
                  <span className="flex items-start gap-1.5 text-stat-energy font-medium break-words min-w-0">
                    <Crown size={14} strokeWidth={2} className="text-gold shrink-0 mt-px" />
                    <span className="min-w-0">Готово — сдаёт лидер отряда{leaderLabel}</span>
                  </span>
                ) : atNpc || atBoard ? (
                  <>
                    <span className="text-stat-energy font-medium break-words">
                      Готово к сдаче — {atNpc ? `у НПС${npcLabel ? ` ${npcLabel}` : ''}` : `на доске${boardLabel ? ` ${boardLabel}` : ''}`}
                      {turnInPlace}
                    </span>
                    {quest.turn_in_location_id != null && (
                      <Link
                        to={`/location/${quest.turn_in_location_id}`}
                        className="site-link text-xs self-start"
                      >
                        Перейти в локацию
                      </Link>
                    )}
                  </>
                ) : (
                  <span className="text-stat-energy font-medium">Готово к сдаче</span>
                )}
              </div>
            </div>
            {canTurnInHere && renderTurnInButton('sm:w-auto sm:shrink-0')}
          </div>
        </div>
      )}

      {/* Scrollable body */}
      <div className="flex-1 min-h-0 lg:overflow-y-auto gold-scrollbar-wide p-4 lg:p-5 flex flex-col gap-6">
        {/* FEAT-221: time left */}
        {quest.ends_at_ms != null && <QuestTimer quest={quest} variant="block" onExpire={onExpire} />}

        {/* FEAT-222: a quest taken from a notice board */}
        {fromBoard && (quest.board_name || quest.customer_text) && (
          <p className="flex items-start gap-1.5 text-xs leading-snug text-white/55 break-words -mb-3">
            <Scroll size={13} strokeWidth={1.8} className="text-gold/70 shrink-0 mt-px" />
            <span className="min-w-0">
              {quest.board_name ? `С доски «${quest.board_name}»` : 'С доски объявлений'}
              {quest.board_location_name ? ` (${quest.board_location_name})` : ''}
              {quest.customer_text ? ` · заказчик: ${quest.customer_text}` : ''}
            </span>
          </p>
        )}

        {/* FEAT-223: a quest found in a note or at a place */}
        {foundText && (
          <p className="flex items-start gap-1.5 text-xs leading-snug text-white/55 break-words -mb-3">
            <Scroll size={13} strokeWidth={1.8} className="text-gold/70 shrink-0 mt-px" />
            <span className="min-w-0">
              {foundText}
              {quest.source_type === 'place' && quest.source_location_id != null && (
                <>
                  {' · '}
                  <Link to={`/location/${quest.source_location_id}`} className="site-link">
                    перейти
                  </Link>
                </>
              )}
            </span>
          </p>
        )}

        {/* FEAT-224: a quest given by a GM (personal quests show only this line) */}
        {gmText && (
          <div className="flex flex-col gap-1.5 -mb-3 min-w-0">
            <p className="flex items-start gap-1.5 text-xs leading-snug text-white/55 break-words">
              <Feather size={13} strokeWidth={1.8} className="text-gold/70 shrink-0 mt-px" />
              <span className="min-w-0">{gmText}</span>
            </p>
            {quest.gm_message && (
              <p className="pl-3 border-l border-gold/30 text-[13px] italic leading-relaxed text-gold-light/85 whitespace-pre-wrap break-words">
                {quest.gm_message}
              </p>
            )}
          </div>
        )}

        <p className="text-sm leading-relaxed text-white/70">{quest.description}</p>

        {/* FEAT-221: what fails the quest */}
        {failConditions.length > 0 && (
          <div className="flex items-start gap-2.5 p-3 rounded-[10px] border border-site-red/25 bg-site-red/[0.05]">
            <AlertTriangle size={16} strokeWidth={1.8} className="text-site-red shrink-0 mt-0.5" />
            <div className="flex flex-col gap-1 min-w-0 text-[13px] leading-snug">
              <span className="text-site-red">Провал, если:</span>
              <ul className="flex flex-col gap-0.5 pl-4 list-disc marker:text-site-red/60">
                {failConditions.map((fc, idx) => (
                  <li key={`${fc.kind}-${idx}`} className="text-white/70 break-words">
                    {fc.text}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        )}

        {/* FEAT-221: party quest — participants and who turns it in */}
        {party && (
          <div className="flex flex-col gap-2.5">
            <SectionHeader title="Групповое задание" />
            <span className="text-white/55 text-xs leading-snug">
              Прогресс общий для отряда, награду получает каждый участник, оставшийся в отряде.
            </span>
            <ul className="flex flex-col gap-1.5">
              {party.participants.map((p) => {
                const isLeader = p.character_id === party.leader_character_id;
                return (
                  <li key={p.character_id} className="flex items-center gap-2.5 min-w-0">
                    <GoldIconFrame
                      size={28}
                      shape="circle"
                      src={p.avatar}
                      alt={p.name ?? ''}
                      className={p.active ? '' : 'opacity-40'}
                      fallback={<Users size={12} className="text-white/30" />}
                    />
                    <span
                      className={`text-[13px] min-w-0 truncate ${
                        p.active ? 'text-white/85' : 'text-white/35 line-through'
                      }`}
                    >
                      {p.name || `Персонаж #${p.character_id}`}
                    </span>
                    {isLeader && (
                      <span
                        className="flex items-center gap-1 text-[10px] uppercase tracking-[0.05em] text-gold shrink-0"
                        title="Лидер отряда"
                      >
                        <Crown size={12} strokeWidth={2} className="shrink-0" />
                        лидер
                      </span>
                    )}
                    {!p.active && (
                      <span className="text-[10px] text-white/35 shrink-0">
                        {p.status === 'completed' ? 'сдал' : 'выбыл'}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {/* FEAT-220: the current stage */}
        {stage && (
          <div className="flex flex-col gap-2.5">
            <SectionHeader title={`Этап ${stage.number}`} />
            <div className="flex flex-col gap-1.5 min-w-0">
              <span className="text-white text-[15px] font-medium break-words">{stage.title}</span>
              {stage.description && (
                <p className="text-[13px] leading-relaxed text-white/65 whitespace-pre-wrap break-words">
                  {stage.description}
                </p>
              )}
            </div>
            {stage.awaiting_choice && (
              <div className="flex items-start gap-2.5 p-3 rounded-[10px] border border-site-blue/30 bg-site-blue/[0.06]">
                <GitFork size={16} strokeWidth={1.8} className="text-site-blue shrink-0 mt-0.5" />
                <div className="flex flex-col gap-0.5 min-w-0 text-[13px] leading-snug">
                  <span className="text-site-blue">Развилка — ждёт выбора в диалоге</span>
                  <span className="text-white/55 text-xs">Решите, как поступить, в разговоре с НПС.</span>
                </div>
              </div>
            )}
            {stage.is_ending && (
              <div className="flex items-start gap-2.5 p-3 rounded-[10px] border border-gold/25 bg-gold/[0.05]">
                <Flag size={16} strokeWidth={1.8} className="text-gold shrink-0 mt-0.5" />
                <div className="flex flex-col gap-2 min-w-0 text-[13px] leading-snug">
                  <span className="text-gold-light break-words">Концовка: «{endingTitle(stage)}»</span>
                  {bonus && (
                    <div className="flex flex-col gap-1.5">
                      <span className="text-white/55 text-xs">Прибавка к награде за эту концовку:</span>
                      <QuestRewardChips
                        currency={bonus.reward_currency}
                        exp={bonus.reward_exp}
                        items={bonus.reward_items}
                      />
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        {/* FEAT-220: passed stages with the answers given on them */}
        {pastStages.length > 0 && (
          <div className="flex flex-col gap-2">
            <button
              type="button"
              onClick={() => setPastOpen((v) => !v)}
              aria-expanded={pastOpen}
              className="flex items-center justify-between gap-2 text-left text-white/60 hover:text-white text-xs font-medium uppercase tracking-[0.06em] transition-colors duration-200 ease-site"
            >
              <span>Пройденные этапы ({pastStages.length})</span>
              <ChevronDown
                size={16}
                strokeWidth={2}
                className={`shrink-0 transition-transform duration-200 ${pastOpen ? 'rotate-180' : ''}`}
              />
            </button>
            {pastOpen && (
              <ol className="flex flex-col gap-2">
                {pastStages.map((ps, idx) => (
                  <li
                    key={`${ps.stage_id}-${idx}`}
                    className="flex flex-col gap-1 pl-3 border-l-2 border-stat-energy/40 min-w-0"
                  >
                    <span className="flex items-center gap-1.5 text-[13px] text-white/75 min-w-0">
                      <Check size={13} strokeWidth={2.6} className="text-stat-energy shrink-0" />
                      <span className="break-words min-w-0">
                        Этап {idx + 1}: {ps.title}
                      </span>
                    </span>
                    {ps.choice_text && (
                      <span className="flex items-start gap-1.5 text-xs text-gold/80 min-w-0">
                        <MessageCircle size={12} strokeWidth={2} className="shrink-0 mt-0.5" />
                        <span className="break-words min-w-0">Ваш выбор: «{ps.choice_text}»</span>
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </div>
        )}

        {/* Objectives */}
        {quest.objectives.length > 0 && (
          <div className="flex flex-col gap-3.5">
            <SectionHeader title={stage ? 'Задачи этапа' : 'Задачи'} />
            {quest.objectives.map((obj) => {
              const done = isObjectiveDone(obj);
              const barValue = BAG_COUNTED_TYPES.has(obj.objective_type) && obj.held != null
                ? Math.min(obj.held, obj.target_count)
                : obj.current_count;
              return (
                <div key={obj.objective_id} className="flex flex-col gap-1.5 min-w-0">
                  <div className="flex items-center justify-between gap-2.5">
                    <span
                      className={`flex items-center gap-2 min-w-0 text-[13px] ${
                        done ? 'text-stat-energy line-through' : 'text-white/80'
                      }`}
                    >
                      {done ? (
                        <Check
                          size={15}
                          strokeWidth={2.6}
                          className="text-stat-energy shrink-0"
                        />
                      ) : (
                        <span className="w-[13px] h-[13px] shrink-0 rounded-full border-[1.5px] border-white/[0.35]" />
                      )}
                      {obj.description}
                    </span>
                    <span
                      className={`font-mono tabular-nums text-xs font-medium shrink-0 ${
                        done ? 'text-stat-energy' : 'text-white/50'
                      }`}
                    >
                      {objectiveCounter(obj)}
                    </span>
                  </div>
                  {objectiveHint(obj) && (
                    <span className="text-[11px] text-white/45 pl-[21px] break-words">{objectiveHint(obj)}</span>
                  )}
                  {/* FEAT-225: the riddle answer box (the journal refreshes through QUEST_UPDATED_EVENT) */}
                  {obj.objective_type === 'riddle' && !done && obj.riddle && characterId != null && (
                    <div className="pl-[21px] min-w-0">
                      <RiddleAnswerForm
                        characterId={characterId}
                        characterQuestId={quest.id}
                        objectiveId={obj.objective_id}
                        state={obj.riddle}
                      />
                    </div>
                  )}
                  {/* FEAT-253: «Сопроводить жителя» — the NPC, the countdown, «Взять с собой» */}
                  {obj.objective_type === 'escort_npc' && !done && obj.escort && characterId != null && (
                    <div className="pl-[21px] min-w-0">
                      <EscortObjectiveRow
                        characterId={characterId}
                        characterQuestId={quest.id}
                        objectiveId={obj.objective_id}
                        escort={obj.escort}
                        onExpire={onExpire}
                      />
                    </div>
                  )}
                  {obj.objective_type === 'deliver' && !done && obj.held != null && (
                    <span className="text-[11px] text-white/50 pl-[21px]">
                      Отнесите НПС — в сумке: {obj.held} из {obj.target_count}
                    </span>
                  )}
                  <ProgressBar
                    value={done ? Math.max(obj.target_count, 1) : barValue}
                    max={Math.max(obj.target_count, 1)}
                    variant={done ? 'energy' : 'mana'}
                  />
                </div>
              );
            })}
          </div>
        )}

        {/* FEAT-258: the path up to the first fork, or the note of a quest that hides it */}
        {stage && stagePath && hasJournalSteps(stagePath, stage.awaiting_choice) && (
          <div className="flex flex-col gap-2.5 min-w-0">
            <SectionHeader title="Дальше по заданию" />
            <QuestJournalSteps
              path={stagePath}
              currentNumber={stage.number}
              awaitingChoice={stage.awaiting_choice}
            />
          </div>
        )}
        {/* On an ending the «Концовка» block above has already said it all */}
        {stage && !stagePath && !stage.is_ending && <QuestHiddenStepsNote />}

        {/* Rewards */}
        {hasRewards && (
          <div className="flex flex-col gap-3">
            <SectionHeader title="Награда" />
            <div className="flex flex-wrap gap-2.5">
              {quest.reward_currency > 0 && (
                <span className="flex items-center gap-2 px-3 py-2 rounded-[10px] border border-gold/20 bg-gold/[0.06]">
                  <Coins size={15} strokeWidth={1.6} className="text-gold shrink-0" />
                  <span className="font-mono tabular-nums text-[13px] font-medium text-gold">
                    {quest.reward_currency}
                  </span>
                </span>
              )}
              {quest.reward_exp > 0 && (
                <span className="flex items-center gap-2 px-3 py-2 rounded-[10px] border border-site-blue/25 bg-site-blue/[0.08]">
                  <Star size={14} strokeWidth={1.6} className="text-site-blue shrink-0" />
                  <span className="font-mono tabular-nums text-[13px] font-medium text-site-blue">
                    {quest.reward_exp} XP
                  </span>
                </span>
              )}
              {quest.reward_items?.map((ri) => (
                <span
                  key={ri.item_id}
                  className="flex items-center gap-2 pl-1.5 pr-3 py-1.5 rounded-[10px] border border-white/10 bg-white/[0.04]"
                >
                  <GoldIconFrame
                    size={32}
                    shape="circle"
                    src={ri.item_image}
                    alt={rewardItemName(ri)}
                    fallback={<span className="text-[9px] text-white/30">?</span>}
                  />
                  <span className="text-xs text-white/85 break-words">
                    {rewardItemName(ri)}{' '}
                    <span className="font-mono tabular-nums font-medium text-white">
                      ×{ri.quantity}
                    </span>
                  </span>
                </span>
              ))}
              <QuestTitleChips titles={titles} size="md" />
              <QuestShadowChip amount={shadow} size="md" />
              <QuestWantedChip wanted={wanted} size="md" />
            </div>
          </div>
        )}

        {/* FEAT-229: what was issued at accept + what a failure costs */}
        <QuestCourierLines info={quest} taken />

        {/* FEAT-219: reward variants — one is picked on turn-in */}
        {rewardOptions.length > 0 && (
          <div className="flex flex-col gap-3">
            <SectionHeader title="Награда на выбор" />
            <div className="flex flex-col gap-2">
              {rewardOptions.map((opt, idx) => (
                <div
                  key={opt.id}
                  className="flex flex-col gap-2 p-3 rounded-[10px] border border-white/10 bg-white/[0.03]"
                >
                  <span className="text-[13px] text-white/85 font-medium break-words">
                    {opt.title || `Вариант ${idx + 1}`}
                  </span>
                  <QuestRewardChips
                    currency={opt.reward_currency}
                    exp={opt.reward_exp}
                    items={opt.reward_items}
                    emptyText="Без награды"
                  />
                </div>
              ))}
              <span className="text-[11px] text-white/45">При сдаче выберите один вариант.</span>
            </div>
          </div>
        )}

        {/* FEAT-219: where the quest is handed in */}
        {atNpc && (
          <div className="flex items-start gap-2.5 p-3 rounded-[10px] border border-gold/25 bg-gold/[0.05]">
            <MapPin size={16} strokeWidth={1.8} className="text-gold shrink-0 mt-0.5" />
            <div className="flex flex-col gap-1 min-w-0 text-[13px] leading-snug">
              <span className="text-gold-light break-words">
                Сдать у НПС {npcLabel}
                {quest.turn_in_location_name ? ` (${quest.turn_in_location_name})` : ''}
              </span>
              <span className="text-white/55 text-xs">
                Поговорите с ним — нужен пост-намерение «Диалог с НПС».
              </span>
              {quest.turn_in_location_id != null && (
                <Link
                  to={`/location/${quest.turn_in_location_id}`}
                  className="site-link text-xs self-start"
                >
                  Перейти в локацию
                </Link>
              )}
            </div>
          </div>
        )}

        {atBoard && (
          <div className="flex items-start gap-2.5 p-3 rounded-[10px] border border-gold/25 bg-gold/[0.05]">
            <MapPin size={16} strokeWidth={1.8} className="text-gold shrink-0 mt-0.5" />
            <div className="flex flex-col gap-1 min-w-0 text-[13px] leading-snug">
              <span className="text-gold-light break-words">
                Сдать на доске {boardLabel}
                {quest.turn_in_location_name ? ` (${quest.turn_in_location_name})` : ''}
              </span>
              <span className="text-white/55 text-xs">
                Подойдите к доске — нужен пост-намерение «Изучить доску» в этой локации.
              </span>
              {quest.turn_in_location_id != null && (
                <Link
                  to={`/location/${quest.turn_in_location_id}`}
                  className="site-link text-xs self-start"
                >
                  Перейти в локацию
                </Link>
              )}
            </div>
          </div>
        )}

        {/* FEAT-218: what the turn-in takes */}
        {complete && takesItems && (
          <p className="text-xs leading-snug text-gold-light/80 mt-auto pt-4">
            При сдаче предметы для задач «Собрать» будут забраны из сумки.
          </p>
        )}

        {/* FEAT-221: someone else turns the party quest in */}
        {partyHint && (
          <p className="flex items-start gap-2 text-xs leading-snug text-white/60 mt-auto pt-4">
            <Crown size={14} strokeWidth={2} className="text-gold shrink-0 mt-px" />
            <span className="min-w-0 break-words">
              Сдаёт лидер отряда{leaderLabel} — награду получат все участники.
            </span>
          </p>
        )}

        {/* Actions */}
        <div className={`flex flex-col sm:flex-row gap-2.5 ${(complete && takesItems) || partyHint ? 'pt-1' : 'mt-auto pt-4'}`}>
          {canTurnInHere && renderTurnInButton('sm:w-auto sm:flex-1')}
          <button
            type="button"
            onClick={onAbandon}
            disabled={busy}
            className="w-full sm:w-auto flex items-center justify-center gap-2 px-5 py-3 rounded-[10px] border border-white/[0.16] text-white/65 text-[13px] font-medium uppercase tracking-[0.04em] cursor-pointer transition-colors duration-200 ease-site hover:text-site-red hover:border-site-red/60 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {abandoning ? (
              <LoadingState size="xs" />
            ) : (
              <X size={16} strokeWidth={2} className="shrink-0" />
            )}
            Отказаться
          </button>
        </div>
      </div>
    </motion.div>
  );
};

export default QuestDetail;
