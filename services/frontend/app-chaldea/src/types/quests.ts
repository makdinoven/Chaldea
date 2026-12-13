/*
  FEAT-219: shared quest types (admin editor + player UI).
  Mirrors locations-service schemas (Pydantic v1, `/locations/...`).
*/

/** Where a quest is turned in: from the journal (default) or only at an NPC */
export type QuestTurnInMode = 'journal' | 'npc';

/** A reward item of a reward option (player reads come enriched with name / image) */
export interface RewardOptionItem {
  item_id: number;
  quantity: number;
  item_name?: string | null;
  item_image?: string | null;
}

/** A reward variant of a quest (`RewardOptionRead`) — the player picks exactly one */
export interface RewardOption {
  id: number;
  title: string | null;
  sort_order: number;
  reward_currency: number;
  reward_exp: number;
  reward_items: RewardOptionItem[];
}

/** Admin save shape of a reward variant (`RewardOptionWrite`); no id = a new option */
export interface RewardOptionWrite {
  id?: number;
  title: string | null;
  sort_order: number;
  reward_currency: number;
  reward_exp: number;
  reward_items: { item_id: number; quantity: number }[];
}

/**
 * Per-type objective parameters (`quest_objectives.params`). Keys allowed per type:
 * kill types — location_id | region_id (not both); rp_post — min_chars, intent, intent_target_id;
 * craft_item — profession_id; gather_resource — skill_slug; escort_caravan — from_region_id, to_region_id;
 * deliver_cargo — to_region_id.
 */
export interface QuestObjectiveParams {
  location_id?: number;
  region_id?: number;
  min_chars?: number;
  intent?: string;
  intent_target_id?: number;
  profession_id?: number;
  skill_slug?: string;
  from_region_id?: number;
  to_region_id?: number;
}

/** A requirement line of a quest at an NPC («Нужно: …») */
export interface QuestRequirement {
  kind: string;
  text: string;
  met: boolean;
}

/** A quest the character can turn in at this NPC (`GET /npcs/{id}/turn-ins`, dialogue `turn_ins`) */
export interface TurnInOffer {
  quest_id: number;
  character_quest_id: number;
  title: string;
  ready: boolean;
  missing: string[];
  reward_currency: number;
  reward_exp: number;
  reward_items: RewardOptionItem[];
  reward_options: RewardOption[];
  /** FEAT-220: the current stage when it is an ending (totals above already include its bonus) */
  ending?: QuestEnding | null;
}

/** What a completed quest actually gave (`reward_snapshot`) */
export interface CompletedQuestRewards {
  currency: number;
  exp: number;
  items: RewardOptionItem[];
  option: { id: number; title: string | null } | null;
}

export interface CompletedQuest {
  id: number;
  quest_id: number;
  title: string;
  description: string | null;
  quest_type: string;
  npc_id: number | null;
  npc_name: string | null;
  accepted_at: string | null;
  completed_at: string | null;
  rewards: CompletedQuestRewards;
  /** FEAT-220: the ending reached (staged quests only) */
  ending?: QuestEnding | null;
  /** FEAT-220: the stage path; `choice_text` = the answer given ON that stage */
  stages?: CompletedQuestStage[];
}

export interface CompletedQuestPage {
  total: number;
  page: number;
  page_size: number;
  items: CompletedQuest[];
}

/* ── Limits (mirror locations-service schemas) ── */

export const QUEST_PREREQUISITES_MAX = 10;
export const QUEST_REWARD_OPTIONS_MIN = 2;
export const QUEST_REWARD_OPTIONS_MAX = 6;
export const QUEST_REWARD_OPTION_ITEMS_MAX = 5;
export const QUEST_REWARD_OPTION_AMOUNT_MAX = 1_000_000;
export const QUEST_REWARD_OPTION_QUANTITY_MAX = 1000;
export const QUEST_REWARD_OPTION_TITLE_MAX = 100;
export const QUEST_RP_POST_MIN_CHARS = 300;
export const QUEST_RP_POST_MAX_CHARS = 20_000;

/** Post intents (`GATED_POST_TYPES`) usable in an `rp_post` objective */
export const QUEST_POST_INTENTS: { value: string; label: string }[] = [
  { value: 'npc_dialogue', label: 'Диалог с НПС' },
  { value: 'combat', label: 'Нападение на мобов' },
  { value: 'pvp', label: 'PvP' },
  { value: 'gathering', label: 'Сбор ресурсов' },
  { value: 'dungeon', label: 'Вход в подземелье' },
  { value: 'caravan', label: 'Налёт на караван' },
];

/** Gathering professions (`skill_slug`) of a `gather_resource` objective */
export const QUEST_GATHER_SKILLS: { value: string; label: string }[] = [
  { value: 'mining', label: 'Горное дело (руда)' },
  { value: 'herbalism', label: 'Травничество (травы)' },
  { value: 'woodcutting', label: 'Лесорубство (древесина)' },
  { value: 'foraging', label: 'Собирательство (ингредиенты)' },
];

/* ── Player side (FEAT-219 task #8) ── */

/** `GET /quests/active` — effective turn-in place of an active quest (NPC unavailable → journal) */
export interface QuestTurnInPlace {
  turn_in_mode: QuestTurnInMode;
  turn_in_npc_id: number | null;
  turn_in_npc_name: string | null;
  turn_in_location_id: number | null;
  turn_in_location_name: string | null;
  can_turn_in_from_journal: boolean;
}

/** The window event an open journal listens to (fired by the WebSocket `quest_update` push) */
export const QUEST_UPDATED_EVENT = 'quest-updated';

/** `ws_data` of a `quest_update` push */
export interface QuestUpdateEventDetail {
  character_id?: number;
  quest_id?: number;
  /** FEAT-221: + failed / party_accepted / party_completed */
  kind?: 'objective_done' | 'ready' | 'unlocked' | 'stage' | 'failed' | 'party_accepted' | 'party_completed' | string;
}

/** Page size of the «Выполненные» history (server max 50) */
export const QUEST_HISTORY_PAGE_SIZE = 20;

/* ── FEAT-220: stages, dialogue conditions and branches (admin side) ── */

export const QUEST_STAGES_MAX = 20;
export const QUEST_STAGE_TITLE_MAX = 255;
export const QUEST_STAGE_ENDING_TITLE_MAX = 100;
export const DIALOGUE_CONDITIONS_MAX = 10;
export const DIALOGUE_CONDITION_LEVEL_MAX = 1000;
export const DIALOGUE_CONDITION_QUANTITY_MAX = 1000;
export const DIALOGUE_EFFECT_FROM_MAX = 10;

/** A stage of a quest as the admin reads it (`QuestStageRead`, ordered by sort_order, id) */
export interface QuestStage {
  id: number;
  title: string;
  description: string | null;
  sort_order: number;
  is_ending: boolean;
  next_stage_id: number | null;
  /** index of `next_stage_id` in the same `stages` list (null = the next one by order) */
  next_stage_index: number | null;
  ending_title: string | null;
  reward_currency: number;
  reward_exp: number;
  reward_items: RewardOptionItem[];
  /** FEAT-221: failure conditions while the holder is on this stage (null = none) */
  fail_conditions?: DialogueCondition[] | null;
}

/** Admin save shape of a stage (`QuestStageWrite`); no id = a new stage */
export interface QuestStageWrite {
  id?: number;
  title: string;
  description: string | null;
  sort_order: number;
  is_ending: boolean;
  /** index in the same payload `stages` array; null = the next stage by order */
  next_stage_index: number | null;
  ending_title: string | null;
  reward_currency: number;
  reward_exp: number;
  reward_items: { item_id: number; quantity: number }[];
  /** FEAT-221: null = none */
  fail_conditions: DialogueCondition[] | null;
}

/** Condition kinds of a dialogue option (all-of; each may be negated with `not`) */
export type DialogueConditionKind =
  | 'quest_completed'
  | 'quest_active'
  | 'quest_stage'
  | 'quest_ending'
  | 'has_item'
  | 'min_level'
  | 'reputation_tier'
  | 'fame_tier';

/** FEAT-221: kinds of a quest / stage fail condition (`schemas.FAIL_CONDITION_KINDS`) */
export type FailConditionKind =
  | 'npc_dead'
  | 'jailed'
  | 'has_item'
  | 'quest_completed'
  | 'quest_ending'
  | 'reputation_tier';

/** Any condition kind the shared condition editor knows (dialogue options + fail conditions) */
export type QuestConditionKind = DialogueConditionKind | FailConditionKind;

/**
 * A condition record `{kind, …params, not}` (normalised by the server, unknown keys dropped).
 * Used by dialogue options (FEAT-220, all-of) and by quest / stage fail conditions (FEAT-221, any-of).
 */
export interface DialogueCondition {
  kind: QuestConditionKind;
  not?: boolean;
  quest_id?: number;
  stage_id?: number;
  level?: number;
  tier?: string;
  /** reputation_tier only; absent = the region of the dialogue NPC */
  region_id?: number;
  item_id?: number;
  quantity?: number;
  /** FEAT-221: npc_dead only */
  npc_id?: number;
}

/** FEAT-221: a fail condition of a quest or a stage (same record shape, kinds of `FailConditionKind`) */
export type QuestFailConditionRecord = DialogueCondition;

/** The branch effect of a dialogue option: moves the character's quest to a stage */
export interface DialogueSetStageEffect {
  type: 'quest_set_stage';
  quest_id: number;
  to_stage_id: number;
  /** only from these stages (absent = from any stage) */
  from_stage_ids?: number[];
}

/** FEAT-221 §3.2.2: the answer fails the character's quest (optionally only from some stages) */
export interface DialogueFailEffect {
  type: 'quest_fail';
  quest_id: number;
  from_stage_ids?: number[];
  /** shown to the player; absent = «Провалено в разговоре с «NPC»» */
  fail_text?: string;
}

export type DialogueQuestEffect = DialogueSetStageEffect | DialogueFailEffect;

export const DIALOGUE_EFFECT_FAIL_TEXT_MAX = 255;

export const DIALOGUE_CONDITION_KIND_LABELS: { value: DialogueConditionKind; label: string }[] = [
  { value: 'quest_active', label: 'Задание взято' },
  { value: 'quest_stage', label: 'Задание на этапе' },
  { value: 'quest_completed', label: 'Задание выполнено' },
  { value: 'quest_ending', label: 'Задание завершено концовкой' },
  { value: 'has_item', label: 'Есть предмет в сумке' },
  { value: 'min_level', label: 'Уровень не ниже' },
  { value: 'reputation_tier', label: 'Репутация в крае' },
  { value: 'fame_tier', label: 'Слава' },
];

/* ── FEAT-221: time limits, failure, party quests (admin side) ── */

/** Time limit and retake cooldown, minutes (30 days) */
export const QUEST_TIME_LIMIT_MAX_MINUTES = 43_200;
export const FAIL_CONDITIONS_MAX = 10;

/** Fail condition kinds as the admin picks them (any-of: the first met condition fails the quest) */
export const FAIL_CONDITION_KIND_LABELS: { value: FailConditionKind; label: string }[] = [
  { value: 'npc_dead', label: 'Погиб НПС' },
  { value: 'jailed', label: 'Персонаж в тюрьме' },
  { value: 'has_item', label: 'Есть предмет в сумке' },
  { value: 'quest_completed', label: 'Выполнено задание' },
  { value: 'quest_ending', label: 'Задание завершено концовкой' },
  { value: 'reputation_tier', label: 'Репутация в крае не ниже' },
];

/** What a fail condition of each kind means — shown under the row */
export const FAIL_CONDITION_HINTS: Partial<Record<QuestConditionKind, string>> = {
  npc_dead: 'Провал, когда этот НПС мёртв. Удалённый НПС условие не выполняет.',
  jailed: 'Провал, когда персонаж сидит в тюрьме.',
  has_item: 'Обычно с «НЕ»: провал, когда в сумке меньше указанного (предмет утрачен или отдан).',
  quest_completed: 'Провал, когда персонаж выполнил указанное задание-соперника.',
  quest_ending: 'Провал, когда задание-соперник завершено этой концовкой.',
  reputation_tier: 'Обычно с «НЕ»: провал, когда репутация упала ниже ступени.',
};

/* ── FEAT-220: stages, endings and branches (player side) ── */

/** The ending a staged quest reached / will reach (`QuestEndingRead`; title = ending title or stage title) */
export interface QuestEnding {
  stage_id: number;
  title: string | null;
}

/**
 * The holder's current stage (`QuestCurrentStageRead`, `GET /quests/active`). `number` = position on the
 * player's own path (future stages are never sent). `awaiting_choice` = a fork waiting for a dialogue choice.
 * Endings carry `ending_title` and the ending bonus (added to the base reward on turn-in).
 */
export interface QuestCurrentStage {
  id: number;
  number: number;
  title: string;
  description: string | null;
  is_ending: boolean;
  ending_title: string | null;
  awaiting_choice: boolean;
  reward_currency: number;
  reward_exp: number;
  reward_items: RewardOptionItem[];
}

/** A passed stage of the player's path (`QuestPastStageRead`); `choice_text` = the answer given on it */
export interface QuestPastStage {
  stage_id: number;
  title: string;
  choice_text: string | null;
  entered_at: string | null;
  completed_at: string | null;
}

/** A stage of a completed quest's path (`CompletedQuestStageRead`) */
export interface CompletedQuestStage {
  title: string;
  choice_text: string | null;
  entered_at: string | null;
}

/** `quest_update` of a dialogue `choose` answer: the chosen answer moved a quest to another stage */
export interface QuestUpdateNotice {
  quest_id: number;
  quest_title: string;
  stage_id: number | null;
  stage_title: string;
  /** the stage reached is an ending whose objectives are done — the quest can be turned in */
  ready: boolean;
  message: string;
  /** FEAT-221: the answer failed the quest (`quest_fail`); stage_id null, message «Задание «X» провалено: …» */
  failed?: boolean;
}

/** A dialogue answer as the player gets it: locked = shown with a lock and «Нужно: …», not clickable */
export interface DialogueOptionView {
  id: number;
  text: string;
  next_node_id: number | null;
  locked?: boolean;
  locked_reason?: string | null;
}

/** Server texts of `choose` after which the open node is stale and the dialogue restarts from its root */
export const DIALOGUE_CHOICE_STALE_MESSAGES = ['Выбор уже сделан', 'Задание не взято', 'Этот ответ сейчас недоступен'];

/* ── FEAT-221: time limits, failure, party quests (player side) ── */

/** A fail condition as the player sees it («Провал, если: <text>») */
export interface QuestFailConditionView {
  kind: string;
  text: string;
}

/** A participant of a party run (journal); `active` false = dropped out (left / failed / overdue) */
export interface QuestPartyParticipant {
  character_id: number;
  name: string | null;
  avatar: string | null;
  active: boolean;
  status: string | null;
}

/** The party block of a journal entry (`QuestPartyRead`; null for solo quests) */
export interface QuestPartyInfo {
  run_id: number;
  party_id: number | null;
  /** the party's CURRENT leader */
  leader_character_id: number | null;
  is_leader: boolean;
  /** the viewer may turn the run in (current leader, or any participant when the leader dropped out) */
  can_turn_in: boolean;
  participants: QuestPartyParticipant[];
}

/** `POST /quests/{id}/accept` → `party` (null for solo quests) */
export interface QuestPartyAcceptResult {
  run_id: number;
  participants: { character_id: number; name: string | null }[];
  skipped: { character_id: number; name: string | null; reason: string }[];
}

export interface QuestAcceptResponse {
  detail: string;
  character_quest_id: number;
  party: QuestPartyAcceptResult | null;
}

/** `POST /quests/{id}/abandon` */
export interface QuestAbandonResponse {
  detail: string;
  /** true = the refusal counted as a failure (timed / conditioned quest, or a party row) */
  failed: boolean;
}

/** `POST /quests/{id}/complete` → `party_rewards[]`: the full reward each rewarded participant got */
export interface QuestPartyReward {
  character_id: number;
  name: string | null;
  reward_currency: number;
  reward_exp: number;
}

/** Why a quest failed (`character_quests.fail_reason`) */
export type QuestFailReason =
  | 'timeout'
  | 'condition'
  | 'dialogue'
  | 'admin'
  | 'abandoned'
  | 'party_left'
  | 'party_disbanded';

export const QUEST_FAIL_REASON_LABELS: Record<QuestFailReason, string> = {
  timeout: 'Время вышло',
  condition: 'Условие провала',
  dialogue: 'Решение в разговоре',
  admin: 'Решение администрации',
  abandoned: 'Отказ от задания',
  party_left: 'Выход из отряда',
  party_disbanded: 'Отряд распался',
};

/** Fail reason label with a fallback for an unknown / missing reason */
export const failReasonLabel = (reason: string | null | undefined): string =>
  (reason && QUEST_FAIL_REASON_LABELS[reason as QuestFailReason]) || 'Задание провалено';

/** An entry of «Проваленные» (`GET /quests/failed`) */
export interface FailedQuest {
  character_quest_id: number;
  quest_id: number;
  title: string;
  accepted_at: string | null;
  failed_at: string | null;
  fail_reason: QuestFailReason | string | null;
  fail_text: string | null;
  /** a party run row */
  party: boolean;
  /** end of the retake cooldown (UTC) while it runs */
  available_again_at: string | null;
  /** the quest is closed for this character for good */
  final: boolean;
  stages: CompletedQuestStage[];
}

export interface FailedQuestPage {
  total: number;
  page: number;
  page_size: number;
  items: FailedQuest[];
}

/** NPC board `player_status` (`active > completed > failed_final > cooldown > available`) */
export type QuestPlayerStatus = 'available' | 'active' | 'completed' | 'failed_final' | 'cooldown';

/** The server's naive datetimes are UTC: without a zone suffix the browser would read them as local. */
export const parseServerTime = (iso: string): Date =>
  new Date(/([zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);

/** «14 декабря, 18:30» (local time) or null for a missing / bad value */
export const formatServerDateTime = (iso: string | null | undefined, withYear = false): string | null => {
  if (!iso) return null;
  const d = parseServerTime(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString('ru-RU', {
    day: 'numeric',
    month: 'long',
    ...(withYear ? { year: 'numeric' } : {}),
    hour: '2-digit',
    minute: '2-digit',
  });
};

/** «2 ч», «1 ч 30 мин», «3 д», «45 мин» — a duration given in minutes */
export const formatMinutes = (minutes: number): string => {
  const m = Math.max(0, Math.round(minutes));
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  const mm = m % 60;
  const parts: string[] = [];
  if (d) parts.push(`${d} д`);
  if (h) parts.push(`${h} ч`);
  if (mm || parts.length === 0) parts.push(`${mm} мин`);
  return parts.join(' ');
};
