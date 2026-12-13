// FEAT-151 — QuestsTab shared types, labels and progress helpers.
// API shapes match locations-service GET /locations/quests/active.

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
}

export const QUEST_TYPE_LABELS: Record<string, string> = {
  standard: 'Обычный',
  daily: 'Ежедневный',
  repeatable: 'Повторяемый',
};

/** Text color for the small type label in journal rows */
export const QUEST_TYPE_TEXT_COLORS: Record<string, string> = {
  standard: 'text-gold/80',
  daily: 'text-site-blue',
  repeatable: 'text-stat-energy',
};

/** Badge (pill) classes for the detail header */
export const QUEST_TYPE_BADGES: Record<string, string> = {
  standard: 'text-gold bg-gold/10',
  daily: 'text-site-blue bg-site-blue/10',
  repeatable: 'text-stat-energy bg-stat-energy/10',
};

/**
 * FEAT-218: an objective is done when the server says so. The count is only a
 * fallback for an older response without `is_completed`.
 */
export const isObjectiveDone = (obj: QuestObjective): boolean =>
  typeof obj.is_completed === 'boolean' ? obj.is_completed : obj.current_count >= obj.target_count;

/**
 * A quest is ready to turn in when every objective is done. A quest without
 * objectives is not blocked here — the server decides on «Сдать задание».
 */
export const isQuestComplete = (quest: ActiveQuest): boolean => quest.objectives.every(isObjectiveDone);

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
