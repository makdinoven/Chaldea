/*
  FEAT-219: shared quest types (admin editor + player UI).
  Mirrors locations-service schemas (Pydantic v1, `/locations/...`).
*/

/** Where a quest is turned in: from the journal (default), only at an NPC, or (FEAT-222) at its own board */
export type QuestTurnInMode = 'journal' | 'npc' | 'board';

/* ── FEAT-222: quest boards ── */

/** Who gives the quest: an NPC (dialogue), a notice board of a location, (FEAT-223) a note item or a place */
export type QuestSourceType = 'npc' | 'board' | 'item' | 'place' | 'personal';

/** Look of a board note; `null` in the quest = automatic (wanted for a «kill this mob» quest, else plain) */
export type NoticeStyle = 'plain' | 'wanted' | 'seal';

/** Wax seal palette (`schemas.QUEST_SEAL_COLORS`) — mapped to CSS classes through a whitelist only */
export type SealColor = 'red' | 'black' | 'green' | 'blue' | 'gold' | 'purple';

export const QUEST_SEAL_COLORS: { value: SealColor; label: string }[] = [
  { value: 'red', label: 'Красная' },
  { value: 'black', label: 'Чёрная' },
  { value: 'green', label: 'Зелёная' },
  { value: 'blue', label: 'Синяя' },
  { value: 'gold', label: 'Золотая' },
  { value: 'purple', label: 'Пурпурная' },
];

export const NOTICE_STYLE_LABELS: Record<NoticeStyle, string> = {
  plain: 'Записка',
  wanted: 'Розыск',
  seal: 'С печатью',
};

/** Backend limits (`schemas.QUEST_CUSTOMER_TEXT_MAX`, `QUEST_BOARD_*`) */
export const QUEST_CUSTOMER_TEXT_MAX = 120;
export const QUEST_BOARD_NAME_MAX = 100;
export const QUEST_BOARD_DESCRIPTION_MAX = 500;
export const QUEST_BOARD_SORT_MAX = 1000;

/* ── FEAT-223: item / place sources (admin) ── */

/** Backend limits (`schemas.QUEST_SOURCE_ITEMS_MAX`, `DISCOVERY_TEXT_MAX`); item page limits — `api/items.ts` */
export const QUEST_SOURCE_ITEMS_MAX = 20;
export const QUEST_DISCOVERY_TEXT_MAX = 2000;

/** `QuestRead.source_items` item: an item linked to an item-source quest */
export interface QuestSourceItemAdmin {
  item_id: number;
  name: string | null;
  image: string | null;
  has_read_text: boolean;
  /** false = the item was deleted in inventory */
  exists: boolean;
}

/** `GET /locations/admin/locations/{id}/boards` item (`schemas.QuestBoardAdmin`) */
export interface QuestBoardAdmin {
  id: number;
  location_id: number;
  name: string;
  description: string | null;
  is_active: boolean;
  /** all-of dialogue-condition records; null = open board */
  access_conditions: DialogueCondition[] | null;
  faction_id: number | null;
  min_faction_rank_id: number | null;
  sort_order: number;
  created_at: string | null;
  quests_count: number;
  active_quests_count: number;
}

/** Create (POST) / partial update (PUT) body of a board */
export interface QuestBoardWrite {
  name?: string;
  description?: string | null;
  is_active?: boolean;
  access_conditions?: DialogueCondition[] | null;
  faction_id?: number | null;
  min_faction_rank_id?: number | null;
  sort_order?: number;
}

/** `DELETE /locations/admin/boards/{id}` */
export interface QuestBoardDeleteResult {
  detail: string;
  /** quests left without a source («без источника») */
  detached_quests: number;
}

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
 * deliver_cargo — to_region_id; riddle — question, answers, max_attempts, cooldown_minutes, fail_on_exhaust;
 * escort_npc (FEAT-253) — time_limit_minutes (required), on_success.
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
  /* FEAT-225: riddle (admin `QuestRead` only — players get `params: null` for riddles) */
  question?: string;
  answers?: string[];
  max_attempts?: number;
  cooldown_minutes?: number;
  fail_on_exhaust?: boolean;
  /* FEAT-253: escort_npc */
  time_limit_minutes?: number;
  on_success?: EscortOnSuccess;
}

/** FEAT-253: what the escorted NPC does after arriving (locations `schemas.ESCORT_ON_SUCCESS`) */
export type EscortOnSuccess = 'stay' | 'return';
/** FEAT-253: escort time limit bounds, minutes (locations `schemas.ESCORT_TIME_MIN/MAX`) */
export const ESCORT_TIME_MIN = 10;
export const ESCORT_TIME_MAX = 7 * 24 * 60;

/**
 * FEAT-253: the journal block of an `escort_npc` objective. `state`: waiting (not started, or the last attempt
 * ended softly — may start again), active (the NPC walks with the leader), arrived. `can_start` + `start_hint`
 * say whether «Взять с собой» works now; `last_attempt_text` = how the previous attempt ended.
 */
export interface EscortState {
  state: 'waiting' | 'active' | 'arrived' | string;
  npc_id: number;
  npc_name: string | null;
  npc_avatar: string | null;
  npc_location_id: number | null;
  npc_location_name: string | null;
  destination_location_id: number | null;
  destination_location_name: string | null;
  time_limit_minutes: number | null;
  on_success: EscortOnSuccess | string;
  escort_id: number | null;
  leader_character_id: number | null;
  leader_name: string | null;
  started_at: string | null;
  deadline_at: string | null;
  can_start: boolean;
  start_hint: string | null;
  last_attempt_text: string | null;
}

/** FEAT-253: `POST /locations/quests/escort/start` */
export interface EscortStartResponse {
  detail: string;
  escort: EscortState;
}

/** FEAT-225: riddle limits (locations `schemas.RIDDLE_*`) */
export const RIDDLE_QUESTION_MAX = 1000;
export const RIDDLE_ANSWERS_MAX = 20;
export const RIDDLE_ANSWER_MAX = 200;
export const RIDDLE_MAX_ATTEMPTS_MAX = 100;
export const RIDDLE_COOLDOWN_MINUTES_MAX = 10080;

/** A requirement line of a quest at an NPC («Нужно: …») */
export interface QuestRequirement {
  kind: string;
  text: string;
  met: boolean;
  /** FEAT-245: an unmet «задание «X»» — where X is given («Где взять: Застава — Наставник»); absent = hidden */
  source_hint?: string;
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
  /** FEAT-233: titles of this turn-in (the quest's + the current ending's) */
  reward_titles?: QuestRewardTitle[];
  /** FEAT-222: the board of a `board`-mode offer (null for NPC offers) */
  board_id?: number | null;
  board_name?: string | null;
}

/** What a completed quest actually gave (`reward_snapshot`) */
export interface CompletedQuestRewards {
  currency: number;
  exp: number;
  items: RewardOptionItem[];
  option: { id: number; title: string | null } | null;
  /** FEAT-228: «тень» the completion gave (0 / absent = none) */
  shadow?: number;
  /** FEAT-233: titles the completion gave (absent / [] = none) */
  titles?: QuestRewardTitle[];
  /** FEAT-271: «розыск» the reached ending put on the character (absent / null = none) */
  wanted?: QuestWanted | null;
}

/** FEAT-271: «розыск за концовку» as the player sees it — where (a region or a whole country), never the points */
export interface QuestWanted {
  scope: 'region' | 'country';
  region_id: number | null;
  country_id: number | null;
  /** null = the region / country was deleted since */
  name: string | null;
}

/** FEAT-271: «Розыск: край «X»» / «Розыск: страна «Y»» */
export const questWantedText = (w: QuestWanted): string => {
  const where = w.scope === 'country' ? 'страна' : 'край';
  return w.name ? `${where} «${w.name}»` : where;
};

/** FEAT-233: a title a quest gives («Титул: <name>»); name null = deleted since */
export interface QuestRewardTitle {
  id: number;
  name: string | null;
}

export interface CompletedQuest extends QuestFoundSourceInfo, QuestGmInfo {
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
  /** FEAT-222: a board quest — the board and the customer signature (npc_name is null) */
  source_type?: QuestSourceType;
  board_name?: string | null;
  customer_text?: string | null;
  /** FEAT-227: a world quest (the character won the race) */
  is_world?: boolean;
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
  { value: 'pvp', label: 'Нападение на игрока' },
  { value: 'gathering', label: 'Сбор ресурсов' },
  { value: 'dungeon', label: 'Вход в подземелье' },
  { value: 'caravan', label: 'Налёт на караван' },
  { value: 'board', label: 'Изучить доску' },
  // FEAT-237 stage 3 (Q7): interactions with players / NPCs
  { value: 'trade', label: 'Обмен' },
  { value: 'duel', label: 'Вызов на бой' },
  { value: 'party_invite', label: 'Пригласить в отряд' },
  { value: 'npc_attack', label: 'Нападение на НПС' },
];

/** FEAT-222: intents without a target (one post opens every board of the location) */
export const QUEST_TARGETLESS_POST_INTENTS = new Set(['board']);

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
  /** FEAT-222: effective turn-in board (`turn_in_mode` 'board'); its location = turn_in_location_* */
  turn_in_board_id?: number | null;
  turn_in_board_name?: string | null;
}

/** FEAT-222: where a journal quest came from (`ActiveQuestRead`); NPC quests keep source_type 'npc' */
export interface QuestSourceInfo extends QuestFoundSourceInfo, QuestGmInfo {
  source_type?: QuestSourceType;
  board_id?: number | null;
  board_name?: string | null;
  board_location_id?: number | null;
  board_location_name?: string | null;
  customer_text?: string | null;
}

/** FEAT-223 (D16): a journal / history entry of an item or place quest — the note read, the place found */
export interface QuestFoundSourceInfo {
  source_item_id?: number | null;
  source_item_name?: string | null;
  source_location_id?: number | null;
  source_location_name?: string | null;
}

/**
 * FEAT-224 (D10): a journal / history / failed entry given by a GM (any source). Only the signature «Летописец» and
 * the GM's message — never the moderator's identity.
 */
export interface QuestGmInfo {
  assigned_by_gm?: boolean;
  gm_signature?: string | null;
  gm_message?: string | null;
}

/** FEAT-224: the signature players see instead of the moderator */
export const QUEST_GM_SIGNATURE = 'Летописец';

/** FEAT-224: «Выдано: Летописец» for a GM-given entry (null otherwise) */
export const questGmText = (q: QuestGmInfo): string | null =>
  q.assigned_by_gm ? `Выдано: ${q.gm_signature || QUEST_GM_SIGNATURE}` : null;

/** FEAT-223: «Найдено: записка «X»» / «Найдено в локации «Y»» (null for NPC / board quests) */
export const questFoundSourceText = (q: QuestFoundSourceInfo & { source_type?: QuestSourceType | string }): string | null => {
  if (q.source_type === 'item') {
    return q.source_item_name ? `Найдено: записка «${q.source_item_name}»` : 'Найдено: записка';
  }
  if (q.source_type === 'place') {
    return q.source_location_name ? `Найдено в локации «${q.source_location_name}»` : 'Найдено в пути';
  }
  return null;
};

/** The window event an open journal listens to (fired by the WebSocket `quest_update` push) */
export const QUEST_UPDATED_EVENT = 'quest-updated';

/** `ws_data` of a `quest_update` push */
export interface QuestUpdateEventDetail {
  character_id?: number;
  quest_id?: number;
  /** FEAT-221: + failed / party_accepted / party_completed; FEAT-223: + discovered (with `location_id`) */
  kind?:
    | 'objective_done'
    | 'ready'
    | 'unlocked'
    | 'stage'
    | 'failed'
    | 'party_accepted'
    | 'party_completed'
    | 'discovered'
    | 'offered'
    | 'assigned'
    | string;
  /** FEAT-224: the GM assignment of an `offered` / `assigned` push */
  assignment_id?: number;
  /** FEAT-223: the location of a `discovered` push */
  location_id?: number;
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
  /** FEAT-227: ending only — replaces the quest's reputation / fame for this ending (null = the quest value) */
  reward_reputation?: number | null;
  reward_fame?: number | null;
  /** FEAT-228: ending only — replaces the quest's «тень» for this ending (null = the quest value, 0 = none) */
  reward_shadow?: number | null;
  /** FEAT-233: ending only — a title for this ending, in addition to the quest's title (null = none) */
  reward_title_id?: number | null;
  /** FEAT-252: ending only — «судьба жителя» of this ending (null = none) */
  npc_fates?: NpcFateRule[] | null;
  /** FEAT-271: ending only — «розыск за концовку»: points in one region OR every region of one country */
  wanted_region_id?: number | null;
  wanted_country_id?: number | null;
  wanted_points?: number | null;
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
  /** FEAT-227: ending only; null = the quest value */
  reward_reputation: number | null;
  reward_fame: number | null;
  /** FEAT-228: ending only; null = the quest value */
  reward_shadow: number | null;
  /** FEAT-233: ending only; null = none */
  reward_title_id: number | null;
  /** FEAT-252: ending only; null = none */
  npc_fates: NpcFateRule[] | null;
  /** FEAT-271: ending only; all null = no wanted */
  wanted_region_id: number | null;
  wanted_country_id: number | null;
  wanted_points: number | null;
}

/** FEAT-227: per-ending limits (`schemas`: reputation −2000..2000, fame 0..1000) */
export const ENDING_REPUTATION_LIMIT = 2000;
export const ENDING_FAME_MAX = 1000;
/** FEAT-228: per-ending «тень» (`schemas.SHADOW_REWARD_LIMIT`), 0..1000 */
export const ENDING_SHADOW_MAX = 1000;
/** FEAT-271: wanted points of an ending (per region; the law caps the total) */
export const ENDING_WANTED_POINTS_MAX = 1000;

/** Condition kinds of a dialogue option (all-of; each may be negated with `not`) */
export type DialogueConditionKind =
  | 'quest_completed'
  | 'quest_active'
  | 'quest_stage'
  | 'quest_ending'
  | 'has_item'
  | 'min_level'
  | 'reputation_tier'
  | 'fame_tier'
  /* FEAT-227: world events */
  | WorldConditionKind
  /* FEAT-251: who the character is (sex / class / race) and a held title */
  | CharacterConditionKind;

/** FEAT-251: character condition kinds (dialogue, boards, take conditions — never fail conditions) */
export type CharacterConditionKind = 'char_sex' | 'char_class' | 'char_race' | 'has_title';

/** FEAT-251: `characters.sex` values */
export type CharacterSex = 'male' | 'female' | 'genderless';

/** FEAT-251: limits of the id lists (`schemas.CHARACTER_*_IDS_MAX`) */
export const CHARACTER_CLASS_IDS_MAX = 5;
export const CHARACTER_RACE_IDS_MAX = 10;
export const CHARACTER_SUBRACE_IDS_MAX = 20;

/** FEAT-227: world-event condition kinds (dialogue, boards, take conditions and fail conditions) */
export type WorldConditionKind = 'world_quest_closed' | 'world_quest_ending' | 'unique_mob_dead';

/** FEAT-221: kinds of a quest / stage fail condition (`schemas.FAIL_CONDITION_KINDS`) */
export type FailConditionKind =
  | 'npc_dead'
  | 'jailed'
  | 'has_item'
  | 'quest_completed'
  | 'quest_ending'
  | 'reputation_tier'
  /* FEAT-227 */
  | WorldConditionKind;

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
  /** FEAT-227: unique_mob_dead only */
  mob_template_id?: number;
  /** FEAT-251: char_sex only */
  sex?: CharacterSex;
  /** FEAT-251: char_class only — any of these classes */
  class_ids?: number[];
  /** FEAT-251: char_race only — any of these races OR any of these subraces (at least one id in total) */
  race_ids?: number[];
  subrace_ids?: number[];
  /** FEAT-251: has_title only — held (equipped or not) */
  title_id?: number;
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
  // FEAT-227: world events (the same for every character)
  { value: 'world_quest_closed', label: 'Мировое событие свершилось' },
  { value: 'world_quest_ending', label: 'Мировое событие завершилось концовкой' },
  { value: 'unique_mob_dead', label: 'Уникальный моб повержен' },
  // FEAT-251: who the character is
  { value: 'char_sex', label: 'Пол персонажа' },
  { value: 'char_class', label: 'Класс персонажа' },
  { value: 'char_race', label: 'Раса / подраса персонажа' },
  { value: 'has_title', label: 'Есть титул' },
];

/** FEAT-251: what a character condition means — the condition editor shows it when the context passes no own hint */
export const CHARACTER_CONDITION_HINTS: Partial<Record<QuestConditionKind, string>> = {
  char_sex:
    'Пол не меняется по ходу игры: закрытое так задание игрок не увидит в «Зацепках». «НЕ женский» = мужской или бесполый.',
  char_class: 'Подходит любой из отмеченных классов. Закрытое так задание игрок не увидит в «Зацепках».',
  char_race:
    'Подходит любая из отмеченных рас ИЛИ любая из отмеченных подрас (отмеченная раса включает все свои подрасы). Закрытое так задание игрок не увидит в «Зацепках».',
  has_title: 'Титул получен персонажем (надет или нет). Выключенный титул тоже считается.',
};

/** FEAT-227: what a world condition means — shown under the row (dialogue / board / take / fail editors) */
export const WORLD_CONDITION_HINTS: Partial<Record<QuestConditionKind, string>> = {
  world_quest_closed:
    'Мировое задание закрыто для мира (кем угодно: сдачей, гибелью цели или администратором). Одно для всех персонажей.',
  world_quest_ending: 'Мировое задание сдано именно этой концовкой. Одно для всех персонажей.',
  unique_mob_dead: 'Уникальный моб убит и не воскрешён администратором. Одно для всех персонажей.',
};

/** FEAT-227: limit of `quests.take_conditions` (all-of) */
export const QUEST_TAKE_CONDITIONS_MAX = 10;

/* ── FEAT-221: time limits, failure, party quests (admin side) ── */

/** Time limit and retake cooldown, minutes (30 days) */
export const QUEST_TIME_LIMIT_MAX_MINUTES = 43_200;

/* ── FEAT-229: courier quests (items issued at accept + failure penalty) ── */

/** At most this many «Выдаётся при взятии» lines; quantity 1..ISSUE_QUANTITY_MAX */
export const ISSUE_ITEMS_MAX = 10;
export const ISSUE_QUANTITY_MAX = 999;
/** Reputation / shadow penalty bounds (0..max) */
export const QUEST_FAIL_PENALTY_MAX = 1000;
/** A repeatable kind that issues items needs at least a day of retake cooldown (or «провал окончательный») */
export const COURIER_MIN_COOLDOWN_MINUTES = 1440;

/** An issued line of the admin quest (`GET /locations/admin/quests/{id}` → `issue_items`) */
export interface QuestIssueItemAdmin {
  item_id: number;
  quantity: number;
  stolen_item_id: number | null;
  item_name?: string | null;
  stolen_item_name?: string | null;
}

/** An item the player gets at accept (card / journal) */
export interface QuestIssuedItem {
  item_id: number;
  quantity: number;
  item_name: string | null;
  item_image?: string | null;
}

/** The courier fields of a player card / an active journal entry */
export interface QuestCourierInfo {
  issued_items?: QuestIssuedItem[];
  /** after a penalising failure what is left of the issued items becomes stolen goods */
  issued_become_stolen?: boolean;
  fail_reputation_penalty?: number;
  fail_shadow_penalty?: number;
}

/** «−50 репутации, тень +30» (null without a penalty) */
export const failPenaltyText = (reputation?: number | null, shadow?: number | null): string | null => {
  const parts: string[] = [];
  if ((reputation ?? 0) > 0) parts.push(`−${reputation} репутации`);
  if ((shadow ?? 0) > 0) parts.push(`тень +${shadow}`);
  return parts.length ? parts.join(', ') : null;
};

/** «Посылка ×2, Письмо» */
export const issuedItemsText = (items: { item_id: number; quantity: number; item_name: string | null }[]): string =>
  items
    .map((it) => `${it.item_name || `Предмет #${it.item_id}`}${it.quantity > 1 ? ` ×${it.quantity}` : ''}`)
    .join(', ');

/** The toast after taking a quest: «Получено: …» or the pending hint; null = nothing was issued */
export const acceptIssuedMessage = (res: {
  issued_items?: QuestIssuedItem[];
  issued_pending?: boolean;
}): string | null => {
  const parts: string[] = [];
  if (res.issued_items && res.issued_items.length) parts.push(`Получено: ${issuedItemsText(res.issued_items)}`);
  if (res.issued_pending) parts.push('Часть выданного не дошла — повторите выдачу в журнале заданий');
  return parts.length ? parts.join('. ') : null;
};
export const FAIL_CONDITIONS_MAX = 10;

/** Fail condition kinds as the admin picks them (any-of: the first met condition fails the quest) */
export const FAIL_CONDITION_KIND_LABELS: { value: FailConditionKind; label: string }[] = [
  { value: 'npc_dead', label: 'Погиб НПС' },
  { value: 'jailed', label: 'Персонаж в тюрьме' },
  { value: 'has_item', label: 'Есть предмет в сумке' },
  { value: 'quest_completed', label: 'Выполнено задание' },
  { value: 'quest_ending', label: 'Задание завершено концовкой' },
  { value: 'reputation_tier', label: 'Репутация в крае не ниже' },
  // FEAT-227: world events
  { value: 'world_quest_closed', label: 'Мировое событие свершилось' },
  { value: 'world_quest_ending', label: 'Мировое событие завершилось концовкой' },
  { value: 'unique_mob_dead', label: 'Уникальный моб повержен' },
];

/** What a fail condition of each kind means — shown under the row */
export const FAIL_CONDITION_HINTS: Partial<Record<QuestConditionKind, string>> = {
  npc_dead: 'Провал, когда этот НПС мёртв. Удалённый НПС условие не выполняет.',
  jailed: 'Провал, когда персонаж сидит в тюрьме.',
  has_item: 'Обычно с «НЕ»: провал, когда в сумке меньше указанного (предмет утрачен или отдан).',
  quest_completed: 'Провал, когда персонаж выполнил указанное задание-соперника.',
  quest_ending: 'Провал, когда задание-соперник завершено этой концовкой.',
  reputation_tier: 'Обычно с «НЕ»: провал, когда репутация упала ниже ступени.',
  world_quest_closed: 'Провал, когда указанное мировое задание закрыто для мира (кем угодно).',
  world_quest_ending: 'Провал, когда указанное мировое задание сдано этой концовкой (кем угодно).',
  unique_mob_dead: 'Провал, когда указанный уникальный моб убит (кем угодно).',
};

/* ── FEAT-220: stages, endings and branches (player side) ── */

/** The ending a staged quest reached / will reach (`QuestEndingRead`; title = ending title or stage title) */
export interface QuestEnding {
  stage_id: number;
  title: string | null;
  /** FEAT-227: the ending's own reputation / fame (history; absent = the quest values) */
  reputation?: number | null;
  fame?: number | null;
  /** FEAT-228: the ending's own «тень» (absent = the quest value) */
  shadow?: number | null;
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

/** FEAT-258: a step of the visible path — only the title and the objectives are ever sent */
export interface QuestStagePathStep {
  title: string;
  objectives: { description: string; target_count: number }[];
}

/**
 * FEAT-258: the path up to the first fork (`QuestStagePathRead`). `stages[0]` = the first stage on a card, the
 * holder's current stage in the journal. null with `has_stages` = the quest hides what comes next.
 */
export interface QuestStagePath {
  stages: QuestStagePathStep[];
  decision_ahead: boolean;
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

/** The text of a branch notice (the server's message, else built from the titles) */
export const questUpdateText = (notice: QuestUpdateNotice): string => {
  if (notice.message) return notice.message;
  const quest = notice.quest_title ? `Задание «${notice.quest_title}»` : 'Задание';
  if (notice.failed) return `${quest} провалено`;
  if (notice.ready) return `${quest}: можно сдать`;
  return notice.stage_title ? `${quest}: новый этап — «${notice.stage_title}»` : `${quest} обновлено`;
};

/** A dialogue answer as the player gets it: locked = shown with a lock and «Нужно: …», not clickable */
export interface DialogueOptionView {
  id: number;
  text: string;
  next_node_id: number | null;
  locked?: boolean;
  locked_reason?: string | null;
  /** FEAT-257: the answer moves a quest — it is chosen by a post, never by `choose` */
  by_post?: boolean;
  /** FEAT-257: identifies a `by_post` answer (`QuestChoiceIn.option_key`) */
  option_key?: string | null;
  /** FEAT-257: the quest a `by_post` answer moves */
  quest_id?: number | null;
  quest_title?: string | null;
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
  /** FEAT-229: the items put into the bag at accept */
  issued_items?: QuestIssuedItem[];
  /** FEAT-229: some issued items did not arrive — retry in the journal */
  issued_pending?: boolean;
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
  | 'party_disbanded'
  /* FEAT-227: a world quest was turned in by someone else / its unique target was killed by others */
  | 'world_closed'
  | 'target_gone';

export const QUEST_FAIL_REASON_LABELS: Record<QuestFailReason, string> = {
  timeout: 'Время вышло',
  condition: 'Условие провала',
  dialogue: 'Решение в разговоре',
  admin: 'Решение администрации',
  abandoned: 'Отказ от задания',
  party_left: 'Выход из отряда',
  party_disbanded: 'Отряд распался',
  world_closed: 'Вас опередили',
  target_gone: 'Цель уничтожена другими',
};

/** FEAT-227: reasons that are not the holder's fault (no cooldown sentence, a calm tone) */
export const QUEST_WORLD_FAIL_REASONS = new Set<string>(['world_closed', 'target_gone']);

/** FEAT-227: the «Мировое событие» marker of a quest card / journal entry */
export const WORLD_QUEST_BADGE = 'Мировое событие';
export const WORLD_QUEST_TOOLTIP = 'Это дело может сделать кто-то другой — побеждает первый, кто сдаст';

/** FEAT-227: turn-in 409s of a world quest — the journal must be re-read after them */
export const WORLD_TURN_IN_MESSAGES = ['Вас опередили', 'сейчас сдаёт другой игрок'];

/** Fail reason label with a fallback for an unknown / missing reason */
export const failReasonLabel = (reason: string | null | undefined): string =>
  (reason && QUEST_FAIL_REASON_LABELS[reason as QuestFailReason]) || 'Задание провалено';

/** An entry of «Проваленные» (`GET /quests/failed`) */
export interface FailedQuest extends QuestFoundSourceInfo, QuestGmInfo {
  /** FEAT-223: where the quest came from ('npc' | 'board' | 'item' | 'place') */
  source_type?: QuestSourceType;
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
  /** FEAT-227 */
  is_world?: boolean;
  /** FEAT-229: the penalty this failure cost (0 = none) and the stolen goods the parcel turned into */
  penalty_reputation?: number;
  penalty_shadow?: number;
  stolen_items?: { item_id: number; quantity: number; item_name: string | null }[];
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

/** FEAT-242: the deadline a daily / weekly quest gets at accept (mirrors `quest_failure.accept_deadline`) */
export const QUEST_REPEAT_LIMIT_MINUTES: Record<string, number> = { daily: 24 * 60, weekly: 7 * 24 * 60 };

const QUEST_REPEAT_LIMIT_TEXTS: Record<string, string> = {
  daily: 'Ежедневное: срок — сутки с момента взятия',
  weekly: 'Еженедельное: срок — 7 дней с момента взятия',
};

/** FEAT-242: «Ежедневное: срок — сутки…» for a card before accept; null when the rule does not apply (not daily /
 * weekly, a courier quest with issued items, or an own time limit that is shorter or equal — that one is shown) */
export const repeatDeadlineText = (quest: {
  quest_type: string;
  time_limit_minutes?: number | null;
  issued_items?: QuestIssuedItem[];
}): string | null => {
  const limit = QUEST_REPEAT_LIMIT_MINUTES[quest.quest_type];
  if (!limit || (quest.issued_items?.length ?? 0) > 0) return null;
  const own = quest.time_limit_minutes ?? 0;
  if (own > 0 && own <= limit) return null;
  return QUEST_REPEAT_LIMIT_TEXTS[quest.quest_type] ?? null;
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

/* ── FEAT-222: quest boards (player side) ── */

/** A board of the location as the character sees it (`GET /locations/{id}/boards` item) */
export interface QuestBoardSummary {
  id: number;
  name: string;
  description: string | null;
  sort_order: number;
  /** access conditions / faction not met — no notes are returned */
  locked: boolean;
  /** «Нужно: …» or «Закрыто» (a secret faction) */
  locked_reason: string | null;
  requirements: QuestRequirement[];
  /** notes on the board (drawn as closed backs without the post / on a locked board) */
  notes_count: number;
  /** the character's quests ready to be turned in at this board */
  ready_turn_ins: number;
}

/** `GET /locations/{location_id}/boards` */
export interface LocationBoardsView {
  location_id: number;
  /** an open «Изучить доску» post of the character in this location */
  gate_open: boolean;
  boards: QuestBoardSummary[];
}

/** The «Разыскивается» portrait (`mob_templates`); null when the mob is gone */
export interface WantedMob {
  mob_id: number;
  name: string;
  avatar: string | null;
  tier: string | null;
}

export interface BoardNotice {
  style: NoticeStyle;
  style_is_default: boolean;
  /** only for `seal` */
  seal_color: SealColor | null;
  wanted: WantedMob | null;
}

export interface BoardCustomer {
  /** the signature to display */
  text: string | null;
  npc_id: number | null;
  npc_name: string | null;
}

/** A first-stage objective of a quest card */
export interface QuestCardObjective {
  id: number;
  description: string;
  objective_type: string;
  target_count: number;
  sort_order: number;
}

/** A quest card of an NPC list / a board (`_quest_cards` item) */
export interface QuestCard extends QuestCourierInfo {
  id: number;
  title: string;
  description: string | null;
  quest_type: string;
  min_level: number;
  reward_currency: number;
  reward_exp: number;
  reward_items: RewardOptionItem[] | null;
  objectives: QuestCardObjective[];
  has_stages: boolean;
  /** FEAT-258: null = stageless, or the path is hidden (see `has_stages`) */
  stage_path?: QuestStagePath | null;
  player_status: QuestPlayerStatus;
  available_again_at: string | null;
  min_reputation_tier: string | null;
  min_fame_tier: string | null;
  locked_reason: string | null;
  requirements: QuestRequirement[];
  turn_in_mode: QuestTurnInMode;
  turn_in_npc_id: number | null;
  turn_in_npc_name: string | null;
  reward_options: RewardOption[];
  time_limit_minutes: number | null;
  retry_cooldown_minutes: number | null;
  fail_is_final: boolean;
  is_party: boolean;
  fail_conditions: QuestFailConditionView[];
  /** FEAT-227: a world quest — the first to turn it in wins */
  is_world?: boolean;
  /** FEAT-228: the quest-level «тень» (an ending's own value stays a surprise) */
  reward_shadow?: number;
  /** FEAT-233: the quest-level title (an ending's own title stays a surprise) */
  reward_titles?: QuestRewardTitle[];
  /** FEAT-230: 'daily' / 'weekly' — the quest takes part in its source's rotating pool (null = always shown) */
  rotates?: QuestPoolRotation | null;
}

/**
 * FEAT-223: the card `QuestOfferCard` renders — a quest card built with `board_fields` (where it is turned in) and
 * its source. Board notes, read notes (item) and place discoveries all carry it.
 */
export interface QuestOfferCardData extends QuestCard {
  source_type?: QuestSourceType;
  turn_in_board_id?: number | null;
  turn_in_board_name?: string | null;
  turn_in_location_id?: number | null;
  turn_in_location_name?: string | null;
}

/** A note of a board = the quest card + where it came from and how it looks */
export interface BoardQuestCard extends QuestOfferCardData {
  source_type: QuestSourceType;
  board_id: number | null;
  customer: BoardCustomer;
  notice: BoardNotice;
  turn_in_board_id: number | null;
  turn_in_board_name: string | null;
  turn_in_location_id: number | null;
  turn_in_location_name: string | null;
}

/** `GET /locations/boards/{board_id}/quests`; `quests` = [] without the post or on a locked board */
export interface BoardQuestsView {
  board: QuestBoardSummary;
  location_id: number;
  location_name: string | null;
  gate_open: boolean;
  quests: BoardQuestCard[];
}

/** `LocationClientDetails.boards` item: switched-on boards of a location (public data) */
export interface LocationBoardBrief {
  id: number;
  name: string;
  description: string | null;
}

/* ── FEAT-223: quests from items and places (player side) ── */

/** `GET /locations/quests/readable-items` — bag items that open an active quest */
export interface ReadableItemsView {
  item_ids: number[];
}

/** FEAT-225: one page of a readable item (plain text, never HTML) */
export interface ReadPage {
  title: string | null;
  text: string;
}

/**
 * FEAT-225 (D12): what a player sees of a riddle objective — never its answers.
 * `attempts_left` / `max_attempts` null = unlimited; `retry_at` (UTC) = the next allowed attempt while a
 * cooldown (or the 5 s gap) runs, else null.
 */
export interface RiddleState {
  question: string | null;
  max_attempts: number | null;
  attempts_used: number;
  attempts_left: number | null;
  cooldown_minutes: number | null;
  retry_at: string | null;
  fail_on_exhaust: boolean;
  exhausted: boolean;
}

/** FEAT-225 (D4): an open riddle of the quest a book opens (answered through the journal route) */
export interface ActiveRiddle extends RiddleState {
  character_quest_id: number;
  objective_id: number;
  description: string;
}

/** FEAT-225 (D11): `POST /locations/quests/{cq}/objectives/{o}/answer` — a wrong answer says nothing more */
export interface RiddleAnswerResponse {
  correct: boolean;
  detail: string;
  attempts_used: number;
  attempts_left: number | null;
  retry_at: string | null;
  quest_failed: boolean;
}

/** `GET /locations/quests/items/{item_id}/read` — what the holder of the item reads */
export interface ItemReadView {
  item_id: number;
  item_name: string | null;
  item_image: string | null;
  /** FEAT-225: ≥ 1 page — `read_pages`, else one page of the item description, else «Текст не разобрать.» */
  pages: ReadPage[];
  /** the item has no own text — the description is shown */
  text_is_description: boolean;
  /** taking the quest takes the note from the bag */
  consume_item: boolean;
  /** «Записка уйдёт в задание» when `consume_item` */
  bag_hint: string | null;
  /** the quest the note opens (null: none / switched off / hidden) */
  quest: QuestOfferCardData | null;
  /** FEAT-225: open riddles of the character's active row of that quest (current stage) */
  active_riddles: ActiveRiddle[];
}

/** A «Вы замечаете…» entry of a location */
export interface LocationDiscovery {
  quest: QuestOfferCardData;
  discovery_text: string | null;
}

/** `GET /locations/{location_id}/discoveries` ([] when the character is elsewhere) */
export interface LocationDiscoveriesView {
  location_id: number;
  location_name: string | null;
  discoveries: LocationDiscovery[];
}

/* ── FEAT-224: personal quests from a GM (player side) ── */

/** An open GM offer of `GET /locations/quests/offers` — the signature only, never the moderator */
export interface QuestOffer {
  assignment_id: number;
  offered_at: string | null;
  /** the GM's personal message (plain text, ≤500) */
  message: string | null;
  /** «Летописец» */
  signature: string;
  ignore_requirements: boolean;
  /** false: the quest was deleted / switched off («Задание больше недоступно») or is already taken */
  available: boolean;
  unavailable_reason: string | null;
  quest_id: number | null;
  /** the quest's title (the snapshot when the quest was deleted) */
  quest_title: string;
  /** the card (null when the quest is gone) */
  quest: QuestOfferCardData | null;
}

export interface QuestOffersView {
  offers: QuestOffer[];
}

/* ── FEAT-227: world quests (admin side) ── */

/** `world_quest_states.status`: reserved = a turn-in is in flight (TTL 120 s) */
export type WorldQuestStatus = 'open' | 'reserved' | 'closed';

/** How a world quest was closed */
export type WorldClosedBy = 'turn_in' | 'target_gone' | 'admin';

/** `QuestRead.world_state` / `QuestListItem.world_state` (null for an ordinary quest) */
export interface QuestWorldState {
  status: WorldQuestStatus;
  closed_at: string | null;
  closed_by: WorldClosedBy | string | null;
  winner_name: string | null;
  ending_title: string | null;
}

export const WORLD_CLOSED_BY_LABELS: Record<WorldClosedBy, string> = {
  turn_in: 'сдано',
  target_gone: 'цель убита другими',
  admin: 'закрыто администрацией',
};

export const worldClosedByLabel = (v: string | null | undefined): string =>
  (v && WORLD_CLOSED_BY_LABELS[v as WorldClosedBy]) || 'закрыто';

/* ── FEAT-230: quest pools of a board / an NPC ── */

export type QuestPoolSourceKind = 'board' | 'npc';
export type QuestPoolRotation = 'daily' | 'weekly';

export interface QuestPoolQuestRef {
  id: number;
  title: string;
  quest_type?: string | null;
}

/** One quest day of the preview: the rotating quests shown that day */
export interface QuestPoolDay {
  label: 'today' | 'tomorrow' | string;
  /** the quest day (00:00 UTC = 03:00 МСК), YYYY-MM-DD */
  date: string;
  /** the quest week's Monday, YYYY-MM-DD */
  week_start: string;
  daily: QuestPoolQuestRef[];
  weekly: QuestPoolQuestRef[];
}

/** `GET/PUT /locations/admin/quest-pools/{kind}/{id}` (`schemas.QuestPoolView`) */
export interface QuestPoolView {
  source_kind: QuestPoolSourceKind;
  source_id: number;
  /** N shown per day / week; null = no pool (every quest shown) */
  daily_size: number | null;
  weekly_size: number | null;
  /** M — rotation candidates: switched on, not pinned, not gone */
  daily_total: number;
  weekly_total: number;
  pinned: QuestPoolQuestRef[];
  days: QuestPoolDay[];
  next_daily_change: string | null;
  next_weekly_change: string | null;
}

export interface QuestPoolWrite {
  daily_size: number | null;
  weekly_size: number | null;
}

/* ── FEAT-252: «Судьба жителя» ── */

export type NpcFateMode = 'confirm' | 'auto';

/** One NPC's fate on a quest / an ending (`schemas.NpcFateRule`) */
export interface NpcFateRule {
  npc_id: number;
  die: boolean;
  /** null = stays */
  move_location_id: number | null;
  /** removed from the world (stays in the database, stands nowhere) */
  hide: boolean;
  /** null = keep; '' = clear the role */
  set_role: string | null;
  /** a line appended to the biography; null = none */
  bio_append: string | null;
  /** switch off the NPC's daily / weekly / repeatable quests and dialogue trees */
  deactivate_content: boolean;
  /** confirm = waits for an admin, auto = applied right after the turn-in */
  mode: NpcFateMode;
  /** PER PLAYER: a line pinned in the NPC's AI memory about whoever turns the quest in (every completion); null = none */
  pin_memory?: string | null;
}

/** FEAT-260 (admin only): `quest` — the NPC does not know the quest; `stages` — he does not know some stages */
export type NpcSecretMode = 'quest' | 'stages';

export interface NpcSecretWrite {
  npc_id: number;
  mode: NpcSecretMode;
  /** mode `quest`: he learns the quest once the character reaches one of these; [] = never */
  learns_at_stage_ids?: number[];
  /** mode `stages` */
  hidden_stage_ids?: number[];
}

export interface NpcSecretRead {
  npc_id: number;
  /** null = the NPC was deleted */
  npc_name: string | null;
  mode: NpcSecretMode;
  learns_at_stage_ids: number[];
  hidden_stage_ids: number[];
}

/** An NPC taking part in the saved quest */
export interface NpcSecretCandidate {
  npc_id: number;
  npc_name: string | null;
  is_giver: boolean;
}

export const NPC_SECRETS_MAX = 10;

export const NPC_FATES_MAX = 5;
export const NPC_FATE_BIO_MAX = 500;
export const NPC_PINNED_FACT_MAX = 300;

export type NpcFateStatus = 'pending' | 'queued' | 'applying' | 'applied' | 'rejected' | 'failed';
export type NpcFateFilter = 'pending' | 'failed' | 'done' | 'all';

/** A fired fate in the admin queue (`GET /locations/admin/npc-fates`) */
export interface NpcFateEvent {
  id: number;
  quest_id: number | null;
  quest_title: string;
  stage_id: number | null;
  ending_title: string | null;
  character_id: number | null;
  character_name: string | null;
  npc_id: number;
  npc_name: string | null;
  npc_avatar: string | null;
  npc_status: 'alive' | 'dead' | null;
  npc_exists: boolean;
  npc_location_id: number | null;
  npc_location_name: string | null;
  rule: NpcFateRule;
  mode: NpcFateMode;
  status: NpcFateStatus;
  attempts: number;
  last_error: string | null;
  /** «что изменится» */
  preview: string[];
  /** the NPC before the fate (for a manual undo) */
  before_state: { npc_status?: string; location_id?: number | null; npc_role?: string | null; bio_len?: number } | null;
  before_location_name: string | null;
  decided_by: string | null;
  decision_note: string | null;
  created_at: string | null;
  decided_at: string | null;
  applied_at: string | null;
}

export interface NpcFatePage {
  items: NpcFateEvent[];
  total: number;
  page: number;
  page_size: number;
}

export interface NpcFateCounts {
  pending: number;
  failed: number;
}
