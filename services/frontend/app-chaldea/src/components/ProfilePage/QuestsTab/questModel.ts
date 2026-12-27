// FEAT-151 — QuestsTab shared types, labels and progress helpers.
// API shapes match locations-service GET /locations/quests/active.
import type {
  QuestIssuedItem,
  QuestCurrentStage,
  QuestEnding,
  QuestObjectiveParams,
  QuestFailConditionView,
  QuestPartyInfo,
  QuestPartyReward,
  QuestPastStage,
  QuestRewardTitle,
  QuestSourceInfo,
  QuestWanted,
  QuestStagePath,
  QuestTurnInPlace,
  RewardOption,
  RiddleState,
  EscortState,
} from '../../../types/quests';
import { QUEST_GATHER_SKILLS, QUEST_POST_INTENTS } from '../../../types/quests';

export interface QuestObjective {
  objective_id: number;
  description: string;
  objective_type: string;
  target_id?: number | null;
  target_count: number;
  current_count: number;
  /** FEAT-218: the server's verdict (collect is counted live from the bag) */
  is_completed?: boolean;
  /** FEAT-218: collect / deliver — how many of the item are in the bag now */
  held?: number | null;
  target_name?: string | null;
  /** FEAT-219: per-type parameters (UI hints); FEAT-225: always null for riddles */
  params?: QuestObjectiveParams | null;
  /** FEAT-225: the public state of a riddle objective (null for other types) */
  riddle?: RiddleState | null;
  /** FEAT-253: the escort block of an `escort_npc` objective (null for other types) */
  escort?: EscortState | null;
}

export interface QuestRewardItem {
  item_id: number;
  /** FEAT-218: enriched by the server; may be missing for a deleted item */
  item_name?: string | null;
  item_image?: string | null;
  quantity: number;
}

/** FEAT-218 (R13) — a reward item that was not handed out (GET /quests/rewards/pending). */
export interface PendingRewardGrant {
  grant_id: number;
  character_quest_id: number;
  quest_id: number;
  quest_title?: string | null;
  item_id: number;
  item_name?: string | null;
  item_image?: string | null;
  quantity: number;
  status: 'pending' | 'failed' | 'failed_permanent' | string;
  attempts?: number;
  /** FEAT-229: 'reward' (turn-in), 'issue' (handed out at accept), 'stolen' (the parcel after a failure) */
  kind?: 'reward' | 'issue' | 'stolen' | string;
}

/** FEAT-218 — POST /quests/{id}/complete */
export interface QuestCompleteResult {
  success?: boolean;
  message?: string | null;
  reward_currency?: number;
  reward_exp?: number;
  reward_items?: QuestRewardItem[] | null;
  new_balance?: number | null;
  pending_rewards?: PendingRewardGrant[];
  /** FEAT-219: the reward variant the player picked */
  chosen_option?: RewardOption | null;
  /** FEAT-220: the ending reached (its bonus is already in the totals) */
  ending?: QuestEnding | null;
  /** FEAT-221: a party quest — what every rewarded participant got (the caller included); [] = solo */
  party_rewards?: QuestPartyReward[];
  /** FEAT-228: «тень» sent for this turn-in (0 = none) */
  reward_shadow?: number;
  /** FEAT-233: titles granted for this turn-in ([] = none) */
  reward_titles?: QuestRewardTitle[];
  /** FEAT-271: the reached ending put the character under the law (null = no) */
  reward_wanted?: QuestWanted | null;
}

/** FEAT-218 — POST /quests/rewards/retry */
export interface RewardRetryResult {
  granted: number[];
  still_pending: PendingRewardGrant[];
}

export const rewardItemName = (ri: { item_id: number; item_name?: string | null }): string =>
  ri.item_name || `Предмет #${ri.item_id}`;

/** Objective types whose items are taken from the bag when the quest is turned in. */
export const BAG_COUNTED_TYPES = new Set(['collect']);

export interface ActiveQuest {
  id: number;
  quest_id: number;
  title: string;
  description: string;
  quest_type: string;
  reward_currency: number;
  reward_exp: number;
  reward_items: QuestRewardItem[];
  objectives: QuestObjective[];
  accepted_at: string;
  /** FEAT-219: reward variants — the player picks one on turn-in */
  reward_options?: RewardOption[];
  /** FEAT-220: stages. `objectives` = the current stage only; stageless: has_stages false, at_ending true */
  has_stages?: boolean;
  at_ending?: boolean;
  current_stage?: QuestCurrentStage | null;
  past_stages?: QuestPastStage[];
  /** FEAT-258: the path from the current stage to the first fork; null with `has_stages` = hidden */
  stage_path?: QuestStagePath | null;
  /** FEAT-221: deadline (UTC) and seconds left at the moment of the response; null = no time limit */
  deadline_at?: string | null;
  seconds_left?: number | null;
  time_limit_minutes?: number | null;
  /** FEAT-242: the deadline is the daily / weekly limit — missing it removes the quest without a penalty */
  expires_quietly?: boolean;
  /** FEAT-221: «Провал, если: …» — quest-level + current-stage conditions */
  fail_conditions?: QuestFailConditionView[];
  /** FEAT-221: the party block (null = solo quest) */
  party?: QuestPartyInfo | null;
  /** FEAT-227: a world quest — someone else may turn it in first */
  is_world?: boolean;
  /** FEAT-228: «тень» this turn-in would give now (the reached ending's own value replaces the quest's) */
  reward_shadow?: number;
  /** FEAT-233: titles this turn-in would give now (the quest's + the reached ending's) */
  reward_titles?: QuestRewardTitle[];
  /** FEAT-271: «розыск» this turn-in would put on the character now (the reached ending's) */
  reward_wanted?: QuestWanted | null;
  /** FEAT-229: items issued at accept + the penalty of a failure */
  issued_items?: QuestIssuedItem[];
  issued_become_stolen?: boolean;
  fail_reputation_penalty?: number;
  fail_shadow_penalty?: number;
  /**
   * Client-only: `Date.now() + seconds_left` taken when the journal was loaded. The countdown runs from it, so a
   * skewed browser clock does not matter (the server already computed `seconds_left`).
   */
  ends_at_ms?: number | null;
}

/** FEAT-219: an active quest with its effective turn-in place (fields are optional on older responses);
 *  FEAT-222: + where a board quest came from */
export type ActiveQuestWithPlace = ActiveQuest & Partial<QuestTurnInPlace> & QuestSourceInfo;

/** FEAT-219: may this quest be turned in right from the journal? */
export const canTurnInFromJournal = (quest: ActiveQuestWithPlace): boolean =>
  quest.can_turn_in_from_journal !== false;

/** FEAT-221: a party quest is turned in only by the participant the server allows (`party.can_turn_in`) */
export const canTurnInParty = (quest: ActiveQuest): boolean => !quest.party || quest.party.can_turn_in;

/** FEAT-221: stamp the client-side end of the countdown on freshly loaded journal entries */
export const withCountdown = <T extends ActiveQuest>(quests: T[], nowMs: number = Date.now()): T[] =>
  quests.map((q) => ({
    ...q,
    ends_at_ms: typeof q.seconds_left === 'number' ? nowMs + Math.max(0, q.seconds_left) * 1000 : null,
  }));

/** FEAT-221: «1 ч 12 мин», «4 мин 05 с», «2 д 3 ч» — the time left of a quest timer */
export const formatTimeLeft = (seconds: number): string => {
  const s = Math.max(0, Math.floor(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (d > 0) return h > 0 ? `${d} д ${h} ч` : `${d} д`;
  if (h > 0) return m > 0 ? `${h} ч ${m} мин` : `${h} ч`;
  if (m >= 10) return `${m} мин`;
  if (m > 0) return `${m} мин ${String(sec).padStart(2, '0')} с`;
  return `${sec} с`;
};

/** Below this many seconds left the timer turns amber (or below 10 % of the limit) */
export const QUEST_TIMER_WARN_SECONDS = 10 * 60;
/** Below this many seconds left the timer turns red */
export const QUEST_TIMER_DANGER_SECONDS = 60;
const QUEST_TIMER_WARN_SHARE = 0.1;

export type QuestTimerLevel = 'normal' | 'warn' | 'danger' | 'expired';

/** FEAT-221: the colour level of a timer: amber < 10 % of the limit or < 10 min, red < 1 min */
export const timerLevel = (secondsLeft: number, limitMinutes?: number | null): QuestTimerLevel => {
  if (secondsLeft <= 0) return 'expired';
  if (secondsLeft < QUEST_TIMER_DANGER_SECONDS) return 'danger';
  const limitSeconds = limitMinutes ? limitMinutes * 60 : null;
  if (secondsLeft < QUEST_TIMER_WARN_SECONDS) return 'warn';
  if (limitSeconds && secondsLeft < limitSeconds * QUEST_TIMER_WARN_SHARE) return 'warn';
  return 'normal';
};

export const QUEST_TIMER_TEXT_CLASSES: Record<QuestTimerLevel, string> = {
  normal: 'text-site-blue',
  warn: 'text-gold',
  danger: 'text-site-red',
  expired: 'text-site-red',
};

export const QUEST_TIMER_CHIP_CLASSES: Record<QuestTimerLevel, string> = {
  normal: 'border-site-blue/30 bg-site-blue/[0.08] text-site-blue',
  warn: 'border-gold/40 bg-gold/[0.08] text-gold',
  danger: 'border-site-red/50 bg-site-red/[0.1] text-site-red',
  expired: 'border-site-red/50 bg-site-red/[0.1] text-site-red',
};

/** FEAT-221: abandoning a timed / conditioned quest counts as a failure (server rule, §3.1.2) */
export const abandonCountsAsFailure = (quest: ActiveQuest): boolean =>
  (quest.deadline_at != null && !quest.expires_quietly) ||
  (quest.time_limit_minutes ?? 0) > 0 ||
  (quest.fail_conditions?.length ?? 0) > 0;

export const QUEST_TYPE_LABELS: Record<string, string> = {
  standard: 'Обычный',
  daily: 'Ежедневный',
  repeatable: 'Повторяемый',
  // FEAT-227
  weekly: 'Еженедельный',
};

/** Text color for the small type label in journal rows */
export const QUEST_TYPE_TEXT_COLORS: Record<string, string> = {
  standard: 'text-gold/80',
  daily: 'text-site-blue',
  repeatable: 'text-stat-energy',
  weekly: 'text-rarity-epic',
};

/** Badge (pill) classes for the detail header */
export const QUEST_TYPE_BADGES: Record<string, string> = {
  standard: 'text-gold bg-gold/10',
  daily: 'text-site-blue bg-site-blue/10',
  repeatable: 'text-stat-energy bg-stat-energy/10',
  weekly: 'text-rarity-epic bg-rarity-epic/10',
};

/**
 * FEAT-218: an objective is done when the server says so. The count is only a
 * fallback for an older response without `is_completed`.
 */
export const isObjectiveDone = (obj: QuestObjective): boolean =>
  typeof obj.is_completed === 'boolean' ? obj.is_completed : obj.current_count >= obj.target_count;

/**
 * A quest is ready to turn in when every objective (of the current stage) is done and — FEAT-220 —
 * the quest stands on an ending (a staged quest on a normal stage or a fork is not ready). A quest
 * without objectives is not blocked here — the server decides on «Сдать задание».
 */
export const isQuestComplete = (quest: ActiveQuest): boolean =>
  quest.at_ending !== false && quest.objectives.every(isObjectiveDone);

/** FEAT-220: the title of an ending (its own title, else the stage title) */
export const endingTitle = (stage: Pick<QuestCurrentStage, 'title' | 'ending_title'>): string =>
  stage.ending_title || stage.title;

/** FEAT-220: the ending bonus of the current stage, when the quest stands on an ending with a bonus */
export const endingBonus = (quest: ActiveQuest): QuestCurrentStage | null => {
  const stage = quest.current_stage;
  if (!stage?.is_ending) return null;
  const has = stage.reward_currency > 0 || stage.reward_exp > 0 || (stage.reward_items?.length ?? 0) > 0;
  return has ? stage : null;
};

/** FEAT-220: base reward items + ending bonus items, summed per item (what the turn-in will give) */
export const mergeRewardItems = (...lists: (QuestRewardItem[] | null | undefined)[]): QuestRewardItem[] => {
  const merged = new Map<number, QuestRewardItem>();
  for (const list of lists) {
    for (const ri of list ?? []) {
      const prev = merged.get(ri.item_id);
      merged.set(ri.item_id, prev ? { ...prev, quantity: prev.quantity + ri.quantity } : { ...ri });
    }
  }
  return [...merged.values()];
};

/** Overall quest progress 0–100 across all objectives */
export const questProgressPct = (quest: ActiveQuest): number => {
  if (quest.objectives.length === 0) return 0;
  let current = 0;
  let target = 0;
  for (const obj of quest.objectives) {
    const t = Math.max(obj.target_count, 1);
    target += t;
    current += isObjectiveDone(obj) ? t : Math.min(obj.current_count, t);
  }
  return Math.round((current / target) * 100);
};

/** FEAT-219: short labels of objective types (the description stays the main text) */
export const OBJECTIVE_TYPE_LABELS: Record<string, string> = {
  rp_post: 'Отыграть пост',
  craft_item: 'Скрафтить предмет',
  gather_resource: 'Собрать ресурс',
  complete_dungeon: 'Пройти подземелье',
  escort_caravan: 'Сопроводить караван',
  deliver_cargo: 'Довезти груз на своём корабле',
  riddle: 'Загадка',
  escort_npc: 'Сопроводить жителя',
};

/**
 * FEAT-219: a one-line «how it counts» hint for the new objective types, built
 * from the objective's params. Old types return null (their description says it all).
 */
export const objectiveHint = (obj: QuestObjective): string | null => {
  const label = OBJECTIVE_TYPE_LABELS[obj.objective_type];
  if (!label) return null;
  const p = obj.params ?? {};
  const parts: string[] = [label];
  if (obj.objective_type === 'rp_post') {
    if (p.min_chars) parts.push(`от ${p.min_chars} символов`);
    const intent = QUEST_POST_INTENTS.find((i) => i.value === p.intent);
    if (intent) parts.push(`с намерением «${intent.label}»`);
  }
  if (obj.objective_type === 'gather_resource') {
    const skill = QUEST_GATHER_SKILLS.find((s) => s.value === p.skill_slug);
    if (skill) parts.push(skill.label.toLowerCase());
  }
  if (obj.target_name) parts.push(obj.target_name);
  return parts.join(' · ');
};
