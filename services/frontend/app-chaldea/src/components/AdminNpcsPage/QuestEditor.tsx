import { useEffect, useState, useCallback, useRef } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../api/api';
import useDebounce from '../../hooks/useDebounce';
import { useCurrency } from '../../hooks/useCurrency';
import ReputationTierSelect from '../Admin/ReputationPage/ReputationTierSelect';
import { DEFAULT_QUEST_REPUTATION } from '../../api/reputationAdmin';
import { QUEST_FAME_REWARD_DEFAULT, QUEST_FAME_REWARD_MAX, QUEST_SHADOW_REWARD_MAX } from '../../api/shadowAdmin';
import { useFameTierOptions } from '../Admin/ReputationPage/useShadowRefs';
import { EntityListPicker, EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { TitleSelect, useFactionOptions } from '../Admin/FactionsPage/adminShared';
import { useDirtyReport, useOpenSnapshotDirty } from '../Admin/ExpandableList/useDirtyReport';
import { FACTION_LIMITS, adminGetFaction, type FactionRankAdmin } from '../../api/factions';
import { apiErrorMessage } from '../../api/errors';
import { useAppSelector } from '../../redux/store';
import { selectPermissions } from '../../redux/slices/userSlice';
import { hasPermission } from '../../utils/permissions';
import QuestProgressPanel from './QuestProgressPanel';
import AssignQuestDialog from './AssignQuestDialog';
import QuestAssignmentsPanel from './QuestAssignmentsPanel';
import { adminSaveErrorMessage, describeListLoc, validationEntries } from './validationErrors';
import ObjectiveParamsEditor, {
  cleanObjectiveParams,
  defaultObjectiveParams,
  hasObjectiveParams,
  objectiveParamsProblem,
  KILL_OBJECTIVE_TYPES,
} from './ObjectiveParamsEditor';
import QuestRewardOptionsEditor, {
  buildRewardOptionsPayload,
  rewardOptionFromRead,
  type RewardOptionForm,
} from './QuestRewardOptionsEditor';
import QuestStagesEditor, {
  buildStagesPayload,
  newStage,
  savedStageUid,
  stageLabel,
  stagesFromRead,
  type StageForm,
} from './QuestStagesEditor';
import QuestCourierSection, {
  EMPTY_COURIER,
  courierFromRead,
  courierPayload,
  courierProblem,
  courierRuleWarnings,
  type QuestCourierForm,
} from './QuestCourierSection';
import QuestTimeFailSection, {
  EMPTY_TIME_FAIL,
  NO_TIME_FAIL_ERRORS,
  durationMinutes,
  formatMinutesShort,
  timeFailFromRead,
  timeFailPayload,
  timeFailProblem,
  type QuestTimeFailForm,
  type TimeFailErrors,
} from './QuestTimeFailSection';
import QuestConditionListEditor, {
  cleanCondition,
  conditionListProblem,
  conditionsFromRead,
  invalidateQuestStagesCache,
} from './QuestConditionListEditor';
import WorldStateChip, { worldStateText } from '../Admin/WorldPage/WorldStateChip';
import BoardPicker from '../AdminLocationsPage/EditForms/EditLocationForm/QuestBoardsEditor/BoardPicker';
import QuestSourceItemsField from './QuestSourceItemsField';
import NpcFateEditor, { fatesFromRead, fatesPayload, type NpcFateForm } from './NpcFateEditor';
import QuestNpcSecretsEditor, { secretsFromRead, secretsPayload, type NpcSecretForm } from './QuestNpcSecretsEditor';
import QuestPoolPanel from './QuestPoolPanel';
import QuestLeadContentSection, {
  EMPTY_LEAD_CONTENT,
  leadContentAllowed,
  leadContentFromRead,
  leadContentPayload,
  type LeadContentForm,
} from './QuestLeadContentSection';
import {
  DIALOGUE_CONDITION_KIND_LABELS,
  QUEST_TAKE_CONDITIONS_MAX,
  WORLD_CONDITION_HINTS,
  type DialogueCondition,
  type QuestWorldState,
  NOTICE_STYLE_LABELS,
  QUEST_CUSTOMER_TEXT_MAX,
  QUEST_DISCOVERY_TEXT_MAX,
  QUEST_PREREQUISITES_MAX,
  QUEST_SEAL_COLORS,
  QUEST_SOURCE_ITEMS_MAX,
  type QuestSourceItemAdmin,
  type NoticeStyle,
  type NpcSecretCandidate,
  type QuestSourceType,
  type SealColor,
  type QuestObjectiveParams,
  type QuestStage,
  type QuestStageWrite,
  type QuestTurnInMode,
  type RewardOption,
} from '../../types/quests';

/* ── Types ── */

interface QuestObjectiveForm {
  /** FEAT-218: id of a saved objective — sent back so players keep their progress on save */
  id: number | null;
  description: string;
  objective_type: string;
  target_count: number;
  target_id: number | null;
  /** FEAT-218: `deliver` — who takes the item (null = the quest giver) */
  target_npc_id: number | null;
  /** FEAT-219: per-type filters (location / region, post intent, profession …) */
  params: QuestObjectiveParams;
  /** FEAT-220: uid of the stage (`StageForm.uid`) the objective belongs to; null = stageless quest */
  stage_uid: string | null;
}

interface QuestRewardItemForm {
  item_id: number | null;
  item_name: string;
  quantity: number;
}

interface QuestFormData {
  title: string;
  description: string;
  quest_type: string;
  min_level: number;
  reward_currency: number;
  reward_exp: number;
  reward_items: QuestRewardItemForm[];
  objectives: QuestObjectiveForm[];
  is_active: boolean;
  /** FEAT-197: typed text; '' = the default weight (action «Выполнено задание») */
  reputation_reward: string;
  /** FEAT-197: tier gate code, null = none */
  min_reputation_tier: string | null;
  /** FEAT-199: typed text; '' = the default fame (shadow settings «за задание по умолчанию») */
  fame_reward: string;
  /** FEAT-228: typed text; '' / 0 = no shadow («тень», the hidden infamy scale) */
  shadow_reward: string;
  /** FEAT-233: a title (character-service) for completing; null = none */
  reward_title_id: number | null;
  /** FEAT-199: fame tier gate code, null = none */
  min_fame_tier: string | null;
  /** FEAT-205: members-only quest of this faction (null = anyone) */
  faction_id: number | null;
  /** FEAT-205: the rank needed inside `faction_id` (null = any member) */
  min_faction_rank_id: number | null;
  /** FEAT-205: faction points for completing; points typed as text (±) */
  faction_points_rewards: { faction_id: number | null; points: string }[];
  /** FEAT-219: every one of these quests must be completed first */
  prerequisite_quest_ids: number[];
  /** FEAT-219: from the journal or only at an NPC */
  turn_in_mode: QuestTurnInMode;
  /** FEAT-219: NPC mode only; null = the quest giver */
  turn_in_npc_id: number | null;
  /** FEAT-219: 0 or 2..6 variants, the player picks one */
  reward_options: RewardOptionForm[];
  /** FEAT-220: «Задание из нескольких этапов» */
  staged: boolean;
  /** FEAT-220: stages in their order (sort_order = index) */
  stages: StageForm[];
  /** FEAT-221: time limit, retake after a failure, quest-level fail conditions */
  time_fail: QuestTimeFailForm;
  /** FEAT-221: taken by a party leader, shared progress, full reward to every participant */
  is_party: boolean;
  /** FEAT-222: who gives the quest — an NPC or a notice board */
  source_type: QuestSourceType;
  /** FEAT-222: the giver NPC (source 'npc') */
  npc_id: number | null;
  /** FEAT-222: the board (source 'board') and its location (UI only — the board picker lists its boards) */
  board_id: number | null;
  board_location_id: number | null;
  /** FEAT-222: signature on the note + an optional real NPC (link only) */
  customer_text: string;
  customer_npc_id: number | null;
  /** FEAT-222: '' = automatic look */
  notice_style: NoticeStyle | '';
  seal_color: SealColor | null;
  /** FEAT-223: the notes that open the quest (source 'item') and whether reading takes the note away */
  source_item_ids: number[];
  consume_source_item: boolean;
  /** FEAT-223: the location of the «находка» (source 'place'), its scene text, hidden until requirements are met */
  place_location_id: number | null;
  discovery_text: string;
  discovery_hidden_until_met: boolean;
  /** FEAT-223: turn-in board for mode 'board' (null on a board quest = its own board) + its location (UI only) */
  turn_in_board_id: number | null;
  turn_in_board_location_id: number | null;
  /** FEAT-227: «Мировое событие» — one in the world, the first to turn it in wins (standard type only) */
  is_world: boolean;
  /** FEAT-258: «Показывать этапы заранее» — follows `is_world` (the opposite), can be changed by hand */
  show_stages: boolean;
  /** FEAT-227: all-of conditions to take the quest (world events, dialogue kinds) */
  take_conditions: DialogueCondition[];
  /** FEAT-229: items issued at accept, their stolen versions and the failure penalty */
  courier: QuestCourierForm;
  /** FEAT-230: «Всегда на доске» — shown every day outside the source's rotating pool (daily / weekly only) */
  pool_pinned: boolean;
  /** FEAT-245: «Скрыть, где берут это задание» — no «Где взять: …» in other quests' requirement lines */
  hide_source_hint: boolean;
  /** FEAT-252: «судьба жителя» on any completion of the quest */
  npc_fates: NpcFateForm[];
  /** FEAT-260: «Кто не знает о задании» */
  npc_secrets: NpcSecretForm[];
  /** FEAT-249 stage 3: «Намёк», «Письмо-зазывалка» + trigger, «После сдачи даёт зацепки» */
  lead_content: LeadContentForm;
}

interface QuestListItem {
  id: number;
  title: string;
  quest_type: string;
  min_level: number;
  is_active: boolean;
  objectives_count?: number;
  /** FEAT-219: admin hints (dead / deleted turn-in NPC, inactive previous quest) */
  warnings?: string[];
  /** FEAT-220: 0 = stageless */
  stages_count?: number;
  /** FEAT-221 */
  time_limit_minutes?: number | null;
  is_party?: boolean;
  /** FEAT-222 */
  source_type?: QuestSourceType;
  board_name?: string | null;
  customer_text?: string | null;
  /** FEAT-223 */
  source_items_count?: number;
  place_location_name?: string | null;
  turn_in_board_id?: number | null;
  /** FEAT-224: open GM offers / all GM assignments of the quest */
  open_offers_count?: number;
  assignments_count?: number;
  /** FEAT-227 */
  is_world?: boolean;
  /** FEAT-258 */
  show_stages?: boolean;
  world_state?: QuestWorldState | null;
  /** FEAT-230 */
  pool_pinned?: boolean;
}

interface GameItem {
  id: number;
  name: string;
  image: string | null;
  item_rarity: string;
  item_type: string;
}

/** FEAT-222: whose quests the editor lists and creates — an NPC's or a board's (FEAT-223: an item's or a place's) */
export type QuestEditorSource =
  | { kind: 'npc'; npcId: number; npcName: string }
  | { kind: 'board'; boardId: number; boardName: string; locationId: number }
  | { kind: 'item'; itemId: number; itemName: string }
  | { kind: 'place'; locationId: number; locationName: string }
  /** FEAT-224: personal quests — hang nowhere, only a GM gives them */
  | { kind: 'personal' };

/** FEAT-223: the id the source list is filtered by */
const sourceKey = (source: QuestEditorSource): number => {
  switch (source.kind) {
    case 'npc':
      return source.npcId;
    case 'board':
      return source.boardId;
    case 'item':
      return source.itemId;
    case 'place':
      return source.locationId;
    case 'personal':
      return 0;
  }
};

/** FEAT-223: `GET /locations/admin/quests` filter of the source */
const sourceListParams = (source: QuestEditorSource): Record<string, string | number> => {
  switch (source.kind) {
    case 'npc':
      return { npc_id: source.npcId };
    case 'board':
      return { board_id: source.boardId };
    case 'item':
      return { item_id: source.itemId };
    case 'place':
      return { place_location_id: source.locationId };
    case 'personal':
      return { source: 'personal' };
  }
};

const SOURCE_LABELS: Record<QuestSourceType, string> = {
  npc: 'Житель (НПС)',
  board: 'Доска объявлений',
  item: 'Предмет (записка)',
  place: 'Место (находка)',
  personal: 'Персональное (от ГМа)',
};

const QUEST_SOURCE_TYPES: QuestSourceType[] = ['npc', 'board', 'item', 'place', 'personal'];

const isQuestSourceType = (value: unknown): value is QuestSourceType =>
  typeof value === 'string' && (QUEST_SOURCE_TYPES as string[]).includes(value);

interface QuestEditorProps {
  source: QuestEditorSource;
  onClose?: () => void;
  /** FEAT-208: rendered inside the NPC panel — no own title / back link */
  embedded?: boolean;
  /** FEAT-208: reports an open quest form with unsaved changes */
  onDirtyChange?: (dirty: boolean) => void;
  /** FEAT-231: open this quest's form right away (the «Квесты краёв» page edits one quest of the source) */
  initialQuestId?: number;
}

const BASE_FORM: QuestFormData = {
  title: '',
  description: '',
  quest_type: 'standard',
  min_level: 1,
  reward_currency: 0,
  reward_exp: 0,
  reward_items: [],
  objectives: [],
  is_active: true,
  reputation_reward: '',
  min_reputation_tier: null,
  fame_reward: '',
  shadow_reward: '',
  reward_title_id: null,
  min_fame_tier: null,
  faction_id: null,
  min_faction_rank_id: null,
  faction_points_rewards: [],
  prerequisite_quest_ids: [],
  turn_in_mode: 'journal',
  turn_in_npc_id: null,
  reward_options: [],
  staged: false,
  stages: [],
  time_fail: EMPTY_TIME_FAIL,
  is_party: false,
  source_type: 'npc',
  npc_id: null,
  board_id: null,
  board_location_id: null,
  customer_text: '',
  customer_npc_id: null,
  notice_style: '',
  seal_color: null,
  source_item_ids: [],
  consume_source_item: true,
  place_location_id: null,
  discovery_text: '',
  discovery_hidden_until_met: true,
  turn_in_board_id: null,
  turn_in_board_location_id: null,
  is_world: false,
  show_stages: true,
  take_conditions: [],
  courier: EMPTY_COURIER,
  pool_pinned: false,
  hide_source_hint: false,
  npc_fates: [],
  npc_secrets: [],
  lead_content: EMPTY_LEAD_CONTENT,
};

/** FEAT-222: an empty form of a new quest of this source */
const initialForm = (source: QuestEditorSource): QuestFormData => {
  switch (source.kind) {
    case 'npc':
      return { ...BASE_FORM, source_type: 'npc', npc_id: source.npcId };
    case 'board':
      return { ...BASE_FORM, source_type: 'board', board_id: source.boardId, board_location_id: source.locationId };
    case 'item':
      return { ...BASE_FORM, source_type: 'item', source_item_ids: [source.itemId] };
    case 'place':
      return { ...BASE_FORM, source_type: 'place', place_location_id: source.locationId };
    case 'personal':
      return { ...BASE_FORM, source_type: 'personal' };
  }
};

/** FEAT-222: seal colour → swatch class (whitelist, never interpolated) */
const SEAL_SWATCH: Record<SealColor, string> = {
  red: 'bg-[#8b1e1e]',
  black: 'bg-[#1c1a1a]',
  green: 'bg-[#2f5d34]',
  blue: 'bg-[#23436e]',
  gold: 'bg-[#b8862b]',
  purple: 'bg-[#5b2a6e]',
};

const NOTICE_STYLE_HINTS: Record<NoticeStyle, string> = {
  plain: 'Простая записка на гвозде',
  wanted: 'Плакат «Разыскивается» с портретом моба (первая задача — «Убить моба (конкретного)») и суммой награды',
  seal: 'Записка с восковой печатью выбранного цвета — фракции, лорные структуры',
};

const UNSIGNED_INT_RE = /^\d*$/;

const REPUTATION_REWARD_LIMIT = 1000;
const SIGNED_INT_RE = /^-?\d*$/;

const QUEST_TYPES = [
  { value: 'standard', label: 'Обычный' },
  { value: 'daily', label: 'Ежедневный' },
  { value: 'repeatable', label: 'Повторяемый' },
  // FEAT-227: resets on Monday 03:00 MSK
  { value: 'weekly', label: 'Еженедельный' },
];

/** FEAT-227: only an ordinary quest may be a world one (the server answers 422 otherwise) */
const WORLD_QUEST_TYPE = 'standard';
const TAKE_CONDITION_KINDS = DIALOGUE_CONDITION_KIND_LABELS.map((k) => k.value);

// FEAT-218: the untracked «Убить» (`kill`) is gone — old rows were migrated to kill_mob / kill_mob_any.
const OBJECTIVE_TYPES = [
  { value: 'kill_mob', label: 'Убить моба (конкретного)' },
  { value: 'kill_mob_any', label: 'Убить любого моба' },
  { value: 'kill_mob_tier', label: 'Убить моба тира' },
  { value: 'defeat_npc', label: 'Победить НПС' },
  { value: 'defeat_any', label: 'Победить любого противника' },
  { value: 'collect', label: 'Собрать' },
  { value: 'talk_to', label: 'Поговорить' },
  { value: 'visit_location', label: 'Посетить локацию' },
  { value: 'write_posts', label: 'Написать посты' },
  { value: 'write_post_in_location', label: 'Написать пост в локации' },
  { value: 'write_chars', label: 'Написать символов (суммарно)' },
  { value: 'write_chars_in_location', label: 'Написать символов в локации' },
  { value: 'complete_quest', label: 'Завершить квест' },
  { value: 'deliver', label: 'Доставить' },
  { value: 'custom', label: 'Особое' },
  // FEAT-219
  { value: 'rp_post', label: 'Отыграть пост' },
  { value: 'craft_item', label: 'Скрафтить предмет' },
  { value: 'gather_resource', label: 'Собрать ресурс (добыча)' },
  { value: 'complete_dungeon', label: 'Пройти подземелье' },
  { value: 'escort_caravan', label: 'Сопроводить караван' },
  { value: 'deliver_cargo', label: 'Довезти груз (свой корабль)' },
  // FEAT-225
  { value: 'riddle', label: 'Ответить на загадку' },
  // FEAT-253
  { value: 'escort_npc', label: 'Сопроводить жителя' },
];

const DEFAULT_OBJECTIVE_TYPE = 'kill_mob';
/** FEAT-221 decision 15: the bag is per character — no «Собрать» in a party quest («Доставить» instead) */
const PARTY_FORBIDDEN_OBJECTIVE = 'collect';
const TARGET_COUNT_MAX = 100_000;
/** FEAT-225: a riddle is solved or not — the server forces target_count = 1 */
const RIDDLE_OBJECTIVE = 'riddle';
/** FEAT-253: «Сопроводить жителя» — the NPC (target_npc_id) to a location (target_id); always 1 */
const ESCORT_OBJECTIVE = 'escort_npc';
/** objective types without a counter (the server forces target_count = 1) */
const SINGLE_COUNT_OBJECTIVES = new Set([RIDDLE_OBJECTIVE, ESCORT_OBJECTIVE]);

/** FEAT-218: how the server counts each objective type — shown under the row. */
const OBJECTIVE_HINTS: Record<string, string> = {
  kill_mob: 'Победа над этим мобом в любом бою (локация, подземелье, море, караван). Засчитывается всем игрокам победившей стороны, и павшим тоже.',
  kill_mob_any: 'Любой моб в любом бою с мобами. Засчитывается всей победившей стороне.',
  kill_mob_tier: 'Любой моб выбранного тира. Засчитывается всей победившей стороне.',
  defeat_npc: 'Победа над НПС (не мобом) в бою. Без цели — любой НПС.',
  defeat_any: 'Любой побеждённый противник: моб, НПС или игрок в PvP. Один противник — +1.',
  collect: 'Считаются предметы в сумке (надетое, рюкзак, дом и аукцион не в счёт). При сдаче предметы забираются.',
  talk_to: 'Засчитывается, когда игрок открыл диалог с этим НПС (после поста «Диалог с НПС»).',
  visit_location: 'Любой способ попасть в локацию: переход, быстрый переход, корабль, караван, группа, телепорт. Без цели — любая локация.',
  write_posts: 'Пост в любой локации, в котором игрок отметил это задание (+300 к минимуму поста). Один пост — +1. Посты в домах не считаются.',
  write_post_in_location: 'Пост в выбранной локации, в котором игрок отметил это задание (+300 к минимуму поста). Один пост — +1.',
  write_chars: 'Символы постов, в которых игрок отметил это задание (+300 к минимуму поста). Засчитываются символы сверх минимумов действий и других заданий; несколько таких отметок делят их поровну.',
  write_chars_in_location: 'Как «символы», но только посты в выбранной локации с отметкой этого задания.',
  complete_quest: 'Сдача выбранного квеста, пока этот квест уже взят (заранее выполненное не засчитывается).',
  deliver: 'Игрок приносит предметы НПС: в диалоге с ним кнопка «Передать» забирает их из сумки.',
  custom: 'Без трекера: отмечает модератор в панели «Игроки с заданием» ниже.',
  // FEAT-219
  rp_post:
    'Ролевой пост в выбранной локации (без локации — в любой) не короче указанной длины. С намерением — только пост с этим намерением (и этой целью, если она указана). Один пост — +1.',
  craft_item:
    'Крафт или переработка предмета (без предмета — любого). Засчитывается количество созданного; можно ограничить профессией.',
  gather_resource:
    'Добыча профессией: засчитываются реально полученные единицы ресурса (без предмета — любого). Можно ограничить профессией добычи.',
  complete_dungeon: 'Открыт сундук босса подземелья (без цели — любого). Засчитывается каждому участнику забега.',
  escort_caravan:
    'Караван, который персонаж охранял, дошёл до места (обычный или контрабандный). Можно ограничить регионами отправления и назначения.',
  deliver_cargo:
    'Капитан на своём корабле доставил груз каравана и выгрузил его в порту. Можно ограничить регионом назначения.',
  // FEAT-225
  escort_npc:
    'Игрок приходит к жителю и в журнале жмёт «Взять с собой»: житель идёт за ним (в групповом задании — за лидером отряда) при каждом переходе, телепорте, корабле и караване. Цель — место назначения; засчитывается, когда игрок пришёл туда вместе с жителем. Время на дорогу обязательно. Вышло время, тюрьма или смена этапа — житель возвращается домой, задание не проваливается, можно начать снова. Задание проваливается только при смерти жителя. Стражника и моба сопровождать нельзя; пока житель в пути, напасть на него нельзя, а его лавка и услуги — там, где он стоит.',
  riddle:
    'Игрок вводит ответ в журнале (или в записке, если задание из неё). Ответ сравнивается без учёта регистра, ё/е, лишних пробелов и знаков по краям. Ответы игрокам не показываются. Модератор может отметить загадку вручную в панели «Игроки с заданием».',
};

/** FEAT-219: the target of these types may stay empty («любая») — shown as the picker's tooltip. */
const TARGET_OPTIONAL_HINT: Record<string, string> = {
  rp_post: 'Без локации — пост в любой локации',
  escort_npc: 'Место назначения',
  craft_item: 'Без предмета — любой созданный предмет',
  gather_resource: 'Без предмета — любой добытый ресурс',
  complete_dungeon: 'Без подземелья — любое',
  visit_location: 'Без локации — любая',
  defeat_npc: 'Без НПС — любой',
};

/** FEAT-219: the location / region filter of kill objectives — appended to their hints. */
const KILL_FILTER_HINT = ' Можно ограничить локацией или регионом боя.';

/** Types whose target the server requires (FEAT-218 §3.1 R9). */
const TARGET_REQUIRED = new Set([
  'kill_mob',
  'kill_mob_tier',
  'collect',
  'deliver',
  'talk_to',
  'complete_quest',
  'write_post_in_location',
  'write_chars_in_location',
  'escort_npc',
]);

/** Why this objective cannot be saved yet (Russian), or null. */
const objectiveProblem = (obj: QuestObjectiveForm): string | null => {
  if (!OBJECTIVE_TYPES.some((t) => t.value === obj.objective_type)) return 'выберите тип задачи';
  if (obj.objective_type === ESCORT_OBJECTIVE && !obj.target_npc_id) return 'выберите жителя для сопровождения';
  if (TARGET_REQUIRED.has(obj.objective_type) && !obj.target_id) {
    return obj.objective_type === 'kill_mob_tier'
      ? 'выберите тир'
      : obj.objective_type === ESCORT_OBJECTIVE
        ? 'выберите место назначения'
        : 'выберите цель';
  }
  if (!Number.isInteger(obj.target_count) || obj.target_count < 1 || obj.target_count > TARGET_COUNT_MAX) {
    return `количество — от 1 до ${TARGET_COUNT_MAX.toLocaleString('ru-RU')}`;
  }
  return objectiveParamsProblem(obj.objective_type, obj.params);
};

type TargetKind = 'mob' | 'npc' | 'location' | 'quest' | 'item' | 'dungeon';

/** Which picker an objective type needs for its target (null = no target or a fixed list). */
const targetKind = (objectiveType: string): TargetKind | null => {
  switch (objectiveType) {
    case 'kill_mob':
      return 'mob';
    case 'defeat_npc':
    case 'talk_to':
      return 'npc';
    case 'visit_location':
    case 'write_post_in_location':
    case 'write_chars_in_location':
    case 'rp_post':
    case 'escort_npc':
      return 'location';
    case 'complete_quest':
      return 'quest';
    case 'collect':
    case 'deliver':
    case 'craft_item':
    case 'gather_resource':
      return 'item';
    case 'complete_dungeon':
      return 'dungeon';
    default:
      return null;
  }
};

/** FEAT-220: inline errors of the last save (422 `loc` → the stage / objective card). */
interface QuestFieldErrors {
  stages: Record<number, string>;
  objectives: Record<number, string>;
  stagesGeneral: string | null;
  /** FEAT-221: stage index → fail condition index → message */
  stageFail: Record<number, Record<number, string>>;
  /** FEAT-221: «Время и провал» */
  timeFail: TimeFailErrors;
  /** FEAT-227: «Условия взятия»: row index → message */
  takeConditions: Record<number, string>;
  /** FEAT-260: «Кто не знает о задании»: row index → message */
  npcSecrets: Record<number, string>;
  npcSecretsGeneral: string | null;
}

const NO_FIELD_ERRORS: QuestFieldErrors = {
  stages: {},
  objectives: {},
  stagesGeneral: null,
  stageFail: {},
  timeFail: NO_TIME_FAIL_ERRORS,
  takeConditions: {},
  npcSecrets: {},
  npcSecretsGeneral: null,
};

/** FEAT-220: 422 entries → per-card messages (indices are payload indices = form indices). */
const questFieldErrors = (err: unknown): QuestFieldErrors => {
  const out: QuestFieldErrors = {
    stages: {},
    objectives: {},
    stagesGeneral: null,
    stageFail: {},
    timeFail: { ...NO_TIME_FAIL_ERRORS, fail_conditions: {} },
    takeConditions: {},
    npcSecrets: {},
    npcSecretsGeneral: null,
  };
  const tf = out.timeFail;
  for (const { loc, msg } of validationEntries(err)) {
    // FEAT-227: «Условия взятия»
    const ti = loc.indexOf('take_conditions');
    if (ti >= 0) {
      const tk = loc[ti + 1];
      if (typeof tk === 'number') out.takeConditions[tk] = out.takeConditions[tk] ?? msg;
      continue;
    }
    // FEAT-260: «Кто не знает о задании»
    const ni = loc.indexOf('npc_secrets');
    if (ni >= 0) {
      const nk = loc[ni + 1];
      if (typeof nk === 'number') out.npcSecrets[nk] = out.npcSecrets[nk] ?? msg;
      else out.npcSecretsGeneral = out.npcSecretsGeneral ?? msg;
      continue;
    }
    const si = loc.indexOf('stages');
    const oi = loc.indexOf('objectives');
    const fi = loc.indexOf('fail_conditions');
    const fk = fi >= 0 ? loc[fi + 1] : undefined;
    if (si >= 0) {
      const index = loc[si + 1];
      if (typeof index === 'number' && typeof fk === 'number') {
        const row = (out.stageFail[index] = out.stageFail[index] ?? {});
        row[fk] = row[fk] ?? msg;
      } else if (typeof index === 'number') out.stages[index] = out.stages[index] ?? msg;
      else out.stagesGeneral = out.stagesGeneral ?? msg;
    } else if (fi >= 0) {
      if (typeof fk === 'number') tf.fail_conditions[fk] = tf.fail_conditions[fk] ?? msg;
      else tf.fail_conditions_general = tf.fail_conditions_general ?? msg;
    } else if (loc.includes('time_limit_minutes')) {
      tf.time_limit = tf.time_limit ?? msg;
    } else if (loc.includes('retry_cooldown_minutes') || loc.includes('fail_is_final')) {
      tf.retry_cooldown = tf.retry_cooldown ?? msg;
    } else if (oi >= 0 && typeof loc[oi + 1] === 'number') {
      const index = loc[oi + 1] as number;
      out.objectives[index] = out.objectives[index] ?? msg;
    }
  }
  return out;
};

/** FEAT-219: «Задача 2» / «Вариант награды 1» / «Предыдущие квесты» for a 422 location (+ FEAT-220 «Этап 2 «…»»). */
const describeQuestLoc = (stages: StageForm[]) => (loc: (string | number)[]): string | null =>
  (() => {
    const at = loc.indexOf('stages');
    if (at < 0) return null;
    const index = loc[at + 1];
    if (typeof index !== 'number') return 'Этапы';
    const fail = describeListLoc('fail_conditions', 'условие провала')(loc);
    return fail ? `${stageLabel(stages, index)}, ${fail}` : stageLabel(stages, index);
  })() ??
  // FEAT-227: «Условия взятия»
  describeListLoc('take_conditions', 'Условие взятия')(loc) ??
  (loc.includes('take_conditions') ? 'Условия взятия' : null) ??
  (loc.includes('is_world') ? 'Мировое событие' : null) ??
  // FEAT-252: «Судьба жителя» of the quest (a stage's fates are covered by the stage label above)
  describeListLoc('npc_fates', 'Судьба жителя')(loc) ??
  (loc.includes('npc_fates') ? 'Судьбы жителей' : null) ??
  // FEAT-260
  describeListLoc('npc_secrets', 'Кто не знает о задании, житель')(loc) ??
  (loc.includes('npc_secrets') ? 'Кто не знает о задании' : null) ??
  // FEAT-221: «Время и провал»
  describeListLoc('fail_conditions', 'Условие провала')(loc) ??
  (loc.includes('fail_conditions') ? 'Условия провала' : null) ??
  (loc.includes('time_limit_minutes') ? 'Лимит времени' : null) ??
  (loc.includes('retry_cooldown_minutes') ? 'Откат после провала' : null) ??
  describeListLoc('objectives', 'Задача')(loc) ??
  describeListLoc('reward_options', 'Вариант награды')(loc) ??
  (loc.includes('reward_options') ? 'Награда на выбор' : null) ??
  (loc.includes('prerequisite_quest_ids') ? 'Предыдущие квесты' : null) ??
  // FEAT-249 stage 3
  (loc.includes('lead_hint') ? 'Намёк' : null) ??
  (loc.includes('lead_letter_trigger') ? 'Когда придёт письмо' : null) ??
  (loc.includes('lead_letter') ? 'Письмо-зазывалка' : null) ??
  (loc.includes('after_lead_quest_ids') ? 'После сдачи даёт зацепки' : null);

/* ── Component ── */

const QuestEditor = ({ source, onClose, embedded = false, onDirtyChange, initialQuestId }: QuestEditorProps) => {
  const sourceId = sourceKey(source);
  const { forms } = useCurrency();
  const permissions = useAppSelector(selectPermissions);
  const canMarkProgress = hasPermission(permissions, 'quests:progress');
  /** FEAT-224: «Выдать персонажу» + the assignments panel */
  const canAssign = hasPermission(permissions, 'quests:assign');
  /** FEAT-224: the quest the assign dialog is open for */
  const [assignTarget, setAssignTarget] = useState<{ id: number; title: string; isParty: boolean } | null>(null);
  /** FEAT-224: bumped after an assignment — the open quest's assignments panel re-reads */
  const [assignSeq, setAssignSeq] = useState(0);
  const fameTiers = useFameTierOptions();
  // FEAT-205: faction fields (the list needs factions:read; without it the block explains why it is empty).
  const { factions, error: factionsError } = useFactionOptions();
  const [factionRanks, setFactionRanks] = useState<FactionRankAdmin[]>([]);
  const [quests, setQuests] = useState<QuestListItem[]>([]);
  const [loadingQuests, setLoadingQuests] = useState(true);

  // Editor state
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<QuestFormData>(() => initialForm(source));
  const [editorOpen, setEditorOpen] = useState(false);
  const [openSeq, setOpenSeq] = useState(0);
  const [saving, setSaving] = useState(false);
  /** FEAT-219: server warnings of the quest open in the editor */
  const [editWarnings, setEditWarnings] = useState<string[]>([]);
  /** FEAT-220: stages as saved on the server (the progress panel moves holders between them) */
  const [savedStages, setSavedStages] = useState<QuestStage[]>([]);
  /** FEAT-260: NPCs of the saved quest that may be marked in «Кто не знает о задании» */
  const [secretCandidates, setSecretCandidates] = useState<NpcSecretCandidate[]>([]);
  /** FEAT-220: per-card 422 messages of the last save */
  const [fieldErrors, setFieldErrors] = useState<QuestFieldErrors>(NO_FIELD_ERRORS);
  /** FEAT-222: the look the server would pick now («Авто») and the giver NPC name of the open quest */
  const [effectiveNotice, setEffectiveNotice] = useState<NoticeStyle | null>(null);
  /** FEAT-222: the source error of the last save (400 «Для задания с доски …») shown in the source block */
  const [sourceError, setSourceError] = useState<string | null>(null);
  /** FEAT-223: linked items of the open quest as the server sees them (name, read text, deleted) */
  const [sourceItemsInfo, setSourceItemsInfo] = useState<QuestSourceItemAdmin[]>([]);
  /** FEAT-223: the saved turn-in board name (its location is not in the quest read) */
  const [savedTurnInBoardName, setSavedTurnInBoardName] = useState<string | null>(null);
  /** FEAT-227: the world state of the open quest (null = not a world quest / a new one) */
  const [worldState, setWorldState] = useState<QuestWorldState | null>(null);

  useDirtyReport(useOpenSnapshotDirty(editorOpen, form, openSeq), onDirtyChange);

  // Item search for rewards
  const [itemSearchQuery, setItemSearchQuery] = useState('');
  const [itemSearchResults, setItemSearchResults] = useState<GameItem[]>([]);
  const [searchingItems, setSearchingItems] = useState(false);
  const debouncedItemQuery = useDebounce(itemSearchQuery);

  const fetchQuests = useCallback(async () => {
    setLoadingQuests(true);
    try {
      const res = await axios.get<QuestListItem[]>(
        `${BASE_URL}/locations/admin/quests`,
        { params: sourceListParams(source) },
      );
      setQuests(res.data);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось загрузить квесты'));
    } finally {
      setLoadingQuests(false);
    }
    // the source object is recreated on every parent render — its kind + id identify it
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source.kind, sourceId]);

  useEffect(() => {
    fetchQuests();
  }, [fetchQuests]);

  // Item search
  useEffect(() => {
    if (!debouncedItemQuery || debouncedItemQuery.length < 2) {
      setItemSearchResults([]);
      return;
    }
    const searchItems = async () => {
      setSearchingItems(true);
      try {
        const res = await axios.get<GameItem[]>(
          `${BASE_URL}/inventory/items`,
          { params: { q: debouncedItemQuery, page: 1, page_size: 10 } },
        );
        setItemSearchResults(res.data);
      } catch {
        setItemSearchResults([]);
      } finally {
        setSearchingItems(false);
      }
    };
    searchItems();
  }, [debouncedItemQuery]);

  // Ranks of the chosen faction for the «Мин. звание» select.
  useEffect(() => {
    if (!form.faction_id) {
      setFactionRanks([]);
      return;
    }
    let cancelled = false;
    adminGetFaction(form.faction_id)
      .then((d) => {
        if (!cancelled) setFactionRanks([...d.ranks].sort((a, b) => a.sort_order - b.sort_order));
      })
      .catch((e) => {
        if (!cancelled) toast.error(apiErrorMessage(e, 'Не удалось загрузить звания фракции'));
      });
    return () => {
      cancelled = true;
    };
  }, [form.faction_id]);

  const openCreateForm = () => {
    invalidateQuestStagesCache();
    setEditingId(null);
    setForm(initialForm(source));
    setEditWarnings([]);
    setEffectiveNotice(null);
    setSourceError(null);
    setSourceItemsInfo([]);
    setSavedTurnInBoardName(null);
    setWorldState(null);
    setSavedStages([]);
    setSecretCandidates([]);
    setFieldErrors(NO_FIELD_ERRORS);
    setEditorOpen(true);
    setOpenSeq((n) => n + 1);
  };

  const openEditForm = async (questId: number) => {
    try {
      const res = await axios.get(`${BASE_URL}/locations/admin/quests/${questId}`);
      const q = res.data;
      invalidateQuestStagesCache(); // condition pickers re-read the stages of the quests they name
      const stages: QuestStage[] = Array.isArray(q.stages) ? q.stages : [];
      // FEAT-218: the admin quest stores reward items as ids only — names come from the item catalogue.
      const rewardIds: number[] = (q.reward_items || [])
        .filter((ri: { item_id: number; item_name?: string }) => !ri.item_name)
        .map((ri: { item_id: number }) => ri.item_id);
      const rewardNames = new Map<number, string>();
      if (rewardIds.length) {
        try {
          const names = await axios.get<{ id: number; name: string }[]>(`${BASE_URL}/inventory/items/bulk`, {
            params: { ids: [...new Set(rewardIds)].join(',') },
          });
          (Array.isArray(names.data) ? names.data : []).forEach((it) => rewardNames.set(it.id, it.name));
        } catch (e) {
          toast.error(apiErrorMessage(e, 'Не удалось загрузить названия предметов-наград'));
        }
      }
      setForm({
        title: q.title || '',
        description: q.description || '',
        quest_type: q.quest_type || 'standard',
        min_level: q.min_level || 1,
        reward_currency: q.reward_currency || 0,
        reward_exp: q.reward_exp || 0,
        reward_items: (q.reward_items || []).map((ri: { item_id: number; item_name: string; quantity: number }) => ({
          item_id: ri.item_id,
          item_name: ri.item_name || rewardNames.get(ri.item_id) || `Предмет #${ri.item_id}`,
          quantity: ri.quantity || 1,
        })),
        objectives: (q.objectives || []).map(
          (obj: {
            id?: number;
            description: string;
            objective_type: string;
            target_count: number;
            target_id?: number | null;
            target_npc_id?: number | null;
            params?: QuestObjectiveParams | null;
            stage_id?: number | null;
          }) => ({
            id: obj.id ?? null,
            description: obj.description || '',
            objective_type: obj.objective_type || 'custom',
            target_count: obj.target_count || 1,
            target_id: obj.target_id ?? null,
            target_npc_id: obj.target_npc_id ?? null,
            params: obj.params ?? {},
            stage_uid: obj.stage_id != null && stages.length ? savedStageUid(obj.stage_id) : null,
          }),
        ),
        is_active: q.is_active !== false,
        reputation_reward: q.reputation_reward == null ? '' : String(q.reputation_reward),
        min_reputation_tier: q.min_reputation_tier ?? null,
        fame_reward: q.fame_reward == null ? '' : String(q.fame_reward),
        shadow_reward: q.shadow_reward == null ? '' : String(q.shadow_reward),
        reward_title_id: q.reward_title_id ?? null,
        min_fame_tier: q.min_fame_tier ?? null,
        faction_id: q.faction_id ?? null,
        min_faction_rank_id: q.min_faction_rank_id ?? null,
        faction_points_rewards: (q.faction_points_rewards || []).map((r: { faction_id: number; points: number }) => ({
          faction_id: r.faction_id,
          points: String(r.points),
        })),
        prerequisite_quest_ids: Array.isArray(q.prerequisite_quest_ids) ? q.prerequisite_quest_ids : [],
        turn_in_mode: q.turn_in_mode === 'npc' || q.turn_in_mode === 'board' ? q.turn_in_mode : 'journal',
        turn_in_npc_id: q.turn_in_npc_id ?? null,
        reward_options: (Array.isArray(q.reward_options) ? (q.reward_options as RewardOption[]) : [])
          .slice()
          .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
          .map(rewardOptionFromRead),
        staged: stages.length > 0,
        stages: stagesFromRead(stages),
        time_fail: timeFailFromRead(q),
        is_party: !!q.is_party,
        // FEAT-222 (+ FEAT-223 item / place)
        source_type: isQuestSourceType(q.source_type) ? q.source_type : 'npc',
        npc_id: q.npc_id ?? null,
        board_id: q.board_id ?? null,
        board_location_id:
          q.source_type === 'board' && source.kind === 'board' && q.board_id === source.boardId ? source.locationId : null,
        customer_text: q.customer_text ?? '',
        customer_npc_id: q.customer_npc_id ?? null,
        notice_style: q.notice_style === 'plain' || q.notice_style === 'wanted' || q.notice_style === 'seal' ? q.notice_style : '',
        seal_color: QUEST_SEAL_COLORS.some((c) => c.value === q.seal_color) ? (q.seal_color as SealColor) : null,
        // FEAT-223
        source_item_ids: Array.isArray(q.source_items)
          ? (q.source_items as QuestSourceItemAdmin[]).map((si) => si.item_id)
          : [],
        consume_source_item: q.consume_source_item !== false,
        place_location_id: q.place_location_id ?? null,
        discovery_text: q.discovery_text ?? '',
        discovery_hidden_until_met: q.discovery_hidden_until_met !== false,
        turn_in_board_id: q.turn_in_board_id ?? null,
        turn_in_board_location_id: null,
        // FEAT-227
        is_world: !!q.is_world,
        show_stages: q.show_stages ?? !q.is_world, // FEAT-258
        take_conditions: conditionsFromRead(q.take_conditions),
        // FEAT-229
        courier: courierFromRead(q),
        pool_pinned: !!q.pool_pinned, // FEAT-230
        hide_source_hint: !!q.hide_source_hint, // FEAT-245
        npc_fates: fatesFromRead(q.npc_fates), // FEAT-252
        npc_secrets: secretsFromRead(q.npc_secrets), // FEAT-260
        lead_content: leadContentFromRead(q), // FEAT-249 stage 3
      });
      setWorldState(q.world_state ?? null);
      setSourceItemsInfo(Array.isArray(q.source_items) ? q.source_items : []);
      setSavedTurnInBoardName(q.turn_in_board_id ? q.turn_in_board_name ?? `Доска #${q.turn_in_board_id}` : null);
      setEffectiveNotice(
        q.effective_notice_style === 'plain' || q.effective_notice_style === 'wanted' || q.effective_notice_style === 'seal'
          ? q.effective_notice_style
          : null,
      );
      setSourceError(null);
      setEditWarnings([
        ...(Array.isArray(q.warnings) ? q.warnings : []),
        ...(Array.isArray(q.npc_fate_warnings) ? q.npc_fate_warnings : []), // FEAT-252
      ]);
      setSavedStages(stages);
      setSecretCandidates(Array.isArray(q.npc_secret_candidates) ? q.npc_secret_candidates : []);
      setFieldErrors(NO_FIELD_ERRORS);
      setEditingId(questId);
      setEditorOpen(true);
      setOpenSeq((n) => n + 1);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось загрузить данные квеста'));
    }
  };

  // FEAT-231: opened for one quest — its form, once per quest id
  const openedInitialRef = useRef<number | null>(null);
  useEffect(() => {
    if (!initialQuestId || openedInitialRef.current === initialQuestId) return;
    openedInitialRef.current = initialQuestId;
    void openEditForm(initialQuestId);
    // openEditForm is recreated every render; the quest id is what matters
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialQuestId]);

  const handleDeleteQuest = async (questId: number) => {
    if (!window.confirm('Удалить квест? Это действие нельзя отменить.')) return;
    try {
      await axios.delete(`${BASE_URL}/locations/admin/quests/${questId}`);
      toast.success('Квест удалён');
      setQuests((prev) => prev.filter((q) => q.id !== questId));
      if (editingId === questId) {
        setEditorOpen(false);
        setEditingId(null);
      }
    } catch (e) {
      // FEAT-219: 409 «Квест нужен для цепочки: «A», «B»» — the server says which quests depend on it
      toast.error(apiErrorMessage(e, 'Не удалось удалить квест'));
    }
  };

  /* ── Form handlers ── */

  const handleChange = (
    e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>,
  ) => {
    const { name, value, type } = e.target;
    if (type === 'checkbox') {
      setForm((prev) => ({
        ...prev,
        [name]: (e.target as HTMLInputElement).checked,
      }));
    } else {
      setForm((prev) => ({
        ...prev,
        [name]: type === 'number' ? (value === '' ? 0 : Number(value)) : value,
      }));
    }
  };

  /* ── Objectives ── */

  const setObjectiveTarget = (index: number, id: number | null) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.map((obj, i) => (i === index ? { ...obj, target_id: id } : obj)),
    }));
  };

  const setObjectiveTargetNpc = (index: number, id: number | null) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.map((obj, i) => (i === index ? { ...obj, target_npc_id: id } : obj)),
    }));
  };

  const addObjective = (stageUid: string | null = null) => {
    setForm((prev) => ({
      ...prev,
      objectives: [
        ...prev.objectives,
        {
          id: null,
          description: '',
          objective_type: DEFAULT_OBJECTIVE_TYPE,
          target_count: 1,
          target_id: null,
          target_npc_id: null,
          params: defaultObjectiveParams(DEFAULT_OBJECTIVE_TYPE),
          stage_uid: prev.staged ? stageUid : null,
        },
      ],
    }));
  };

  /* ── Stages (FEAT-220) ── */

  const setStaged = (on: boolean) => {
    if (on) {
      setForm((prev) => {
        // the first stage takes every existing objective; one stage must be an ending
        const stages = prev.stages.length ? prev.stages : [{ ...newStage('Начало'), is_ending: true }];
        return {
          ...prev,
          staged: true,
          stages,
          objectives: prev.objectives.map((o) => ({ ...o, stage_uid: o.stage_uid ?? stages[0].uid })),
        };
      });
      return;
    }
    if (
      form.stages.length > 0 &&
      !window.confirm('Убрать этапы? Задачи останутся у задания и будут считаться все сразу; ветки и концовки пропадут.')
    ) {
      return;
    }
    setForm((prev) => ({
      ...prev,
      staged: false,
      stages: [],
      objectives: prev.objectives.map((o) => ({ ...o, stage_uid: null })),
    }));
  };

  const removeStage = (uid: string) => {
    setForm((prev) => ({
      ...prev,
      stages: prev.stages
        .filter((s) => s.uid !== uid)
        .map((s) => (s.next_uid === uid ? { ...s, next_uid: null } : s)),
      objectives: prev.objectives.filter((o) => o.stage_uid !== uid),
    }));
  };

  const setObjectiveStage = (index: number, uid: string) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.map((obj, i) => (i === index ? { ...obj, stage_uid: uid } : obj)),
    }));
  };

  const objectiveCount = (uid: string): number => form.objectives.filter((o) => o.stage_uid === uid).length;

  /** the objective points at an existing stage of the form */
  const isStagedObjective = (o: QuestObjectiveForm): boolean =>
    o.stage_uid !== null && form.stages.some((st) => st.uid === o.stage_uid);

  const removeObjective = (index: number) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.filter((_, i) => i !== index),
    }));
  };

  const updateObjective = (index: number, field: keyof QuestObjectiveForm, value: string | number) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.map((obj, i) =>
        i !== index
          ? obj
          // a new type means a different kind of target: the old id would point at the wrong thing
          : field === 'objective_type' && value !== obj.objective_type
            ? {
                ...obj,
                objective_type: String(value),
                target_id: null,
                target_npc_id: null,
                params: defaultObjectiveParams(String(value)),
                ...(SINGLE_COUNT_OBJECTIVES.has(String(value)) ? { target_count: 1 } : {}),
              }
            : { ...obj, [field]: value },
      ),
    }));
  };

  const setObjectiveParams = (index: number, params: QuestObjectiveParams) => {
    setForm((prev) => ({
      ...prev,
      objectives: prev.objectives.map((obj, i) => (i === index ? { ...obj, params } : obj)),
    }));
  };

  /* ── Reward items ── */

  const addRewardItem = (item: GameItem) => {
    if (form.reward_items.some((ri) => ri.item_id === item.id)) {
      toast.error('Предмет уже добавлен');
      return;
    }
    setForm((prev) => ({
      ...prev,
      reward_items: [...prev.reward_items, { item_id: item.id, item_name: item.name, quantity: 1 }],
    }));
    setItemSearchQuery('');
    setItemSearchResults([]);
  };

  const removeRewardItem = (index: number) => {
    setForm((prev) => ({
      ...prev,
      reward_items: prev.reward_items.filter((_, i) => i !== index),
    }));
  };

  const updateRewardItemQuantity = (index: number, quantity: number) => {
    setForm((prev) => ({
      ...prev,
      reward_items: prev.reward_items.map((ri, i) =>
        i === index ? { ...ri, quantity: Math.max(1, quantity) } : ri,
      ),
    }));
  };

  /* ── Save ── */

  const handleSave = async () => {
    if (!form.title.trim()) {
      toast.error('Название квеста обязательно');
      return;
    }
    const reputationText = form.reputation_reward.trim();
    const reputationReward = reputationText === '' ? null : Number(reputationText);
    if (
      reputationReward !== null &&
      (!Number.isInteger(reputationReward) || Math.abs(reputationReward) > REPUTATION_REWARD_LIMIT)
    ) {
      toast.error(`Репутация за задание — целое число от −${REPUTATION_REWARD_LIMIT} до ${REPUTATION_REWARD_LIMIT}`);
      return;
    }
    const fameText = form.fame_reward.trim();
    const fameReward = fameText === '' ? null : Number(fameText);
    if (fameReward !== null && (!Number.isInteger(fameReward) || fameReward < 0 || fameReward > QUEST_FAME_REWARD_MAX)) {
      toast.error(`Слава за задание — целое число от 0 до ${QUEST_FAME_REWARD_MAX}`);
      return;
    }
    const shadowText = form.shadow_reward.trim();
    const shadowReward = shadowText === '' ? null : Number(shadowText);
    if (shadowReward !== null && (!Number.isInteger(shadowReward) || shadowReward < 0 || shadowReward > QUEST_SHADOW_REWARD_MAX)) {
      toast.error(`Тень за задание — целое число от 0 до ${QUEST_SHADOW_REWARD_MAX}`);
      return;
    }

    for (let i = 0; i < form.objectives.length; i += 1) {
      const problem = objectiveProblem(form.objectives[i]);
      if (problem) {
        toast.error(`Задача ${i + 1}: ${problem}`);
        return;
      }
      if (form.is_party && form.objectives[i].objective_type === PARTY_FORBIDDEN_OBJECTIVE) {
        toast.error(`Задача ${i + 1}: в групповом задании вместо «Собрать» используйте «Доставить»`);
        return;
      }
    }

    // FEAT-222 / FEAT-223: the source and what depends on it (the server re-checks everything)
    const isNpc = form.source_type === 'npc';
    const isBoard = form.source_type === 'board';
    const isItem = form.source_type === 'item';
    const isPlace = form.source_type === 'place';
    if (isNpc && !form.npc_id) {
      toast.error('Выберите жителя, который выдаёт задание');
      return;
    }
    if (isBoard && !form.board_id) {
      toast.error('Выберите доску, на которой висит задание');
      return;
    }
    if (isItem && form.source_item_ids.length === 0) {
      toast.error('Выберите хотя бы один предмет');
      return;
    }
    if (isItem && form.source_item_ids.length > QUEST_SOURCE_ITEMS_MAX) {
      toast.error(`Предметов — не больше ${QUEST_SOURCE_ITEMS_MAX}`);
      return;
    }
    if (isPlace && !form.place_location_id) {
      toast.error('Выберите локацию находки');
      return;
    }
    if (isPlace && !form.discovery_text.trim()) {
      toast.error('Опишите, что замечает персонаж');
      return;
    }
    if (isPlace && form.discovery_text.trim().length > QUEST_DISCOVERY_TEXT_MAX) {
      toast.error(`Текст находки — не длиннее ${QUEST_DISCOVERY_TEXT_MAX} символов`);
      return;
    }
    if (isBoard && form.customer_text.trim().length > QUEST_CUSTOMER_TEXT_MAX) {
      toast.error(`Заказчик — не длиннее ${QUEST_CUSTOMER_TEXT_MAX} символов`);
      return;
    }
    if (!isNpc && form.turn_in_mode === 'npc' && !form.turn_in_npc_id) {
      toast.error('У задания нет жителя-квестодателя: выберите, у кого сдавать');
      return;
    }
    if (!isBoard && form.turn_in_mode === 'board' && !form.turn_in_board_id) {
      toast.error('Выберите доску для сдачи');
      return;
    }
    if (!isNpc) {
      const noRecipient = form.objectives.findIndex((o) => o.objective_type === 'deliver' && !o.target_npc_id);
      if (noRecipient >= 0) {
        toast.error(`Задача ${noRecipient + 1}: для задания без жителя-источника укажите, кому доставить`);
        return;
      }
    }
    if (isBoard && form.notice_style === 'seal' && !form.seal_color) {
      toast.error('Выберите цвет печати');
      return;
    }

    // FEAT-227: world quest + take conditions
    if (form.is_world && form.quest_type !== WORLD_QUEST_TYPE) {
      toast.error('Мировым может быть только обычное задание (не ежедневное, не еженедельное, не повторяемое)');
      return;
    }
    const takeProblem = conditionListProblem(
      form.take_conditions,
      QUEST_TAKE_CONDITIONS_MAX,
      'Условие взятия',
      TAKE_CONDITION_KINDS,
    );
    if (takeProblem) {
      toast.error(takeProblem.startsWith('не больше') ? `Условия взятия: ${takeProblem}` : takeProblem);
      return;
    }

    // FEAT-221: time limit / retake / fail conditions
    const timeFailError = timeFailProblem(form.time_fail);
    if (timeFailError) {
      toast.error(timeFailError);
      return;
    }

    // FEAT-229: courier fields + the anti-farm rules (the server refuses the same with 422)
    const courierError = courierProblem(form.courier) ?? courierWarnings[0] ?? null;
    if (courierError) {
      toast.error(courierError, { duration: 7000 });
      return;
    }

    const factionPoints: { faction_id: number; points: number }[] = [];
    for (const row of form.faction_points_rewards) {
      if (row.faction_id == null) {
        toast.error('Очки фракции: выберите фракцию в каждой строке');
        return;
      }
      const pts = Number(row.points.trim());
      if (row.points.trim() === '' || !Number.isInteger(pts) || pts === 0 || Math.abs(pts) > FACTION_LIMITS.questPointsMax) {
        toast.error(`Очки фракции — целое число от −${FACTION_LIMITS.questPointsMax} до ${FACTION_LIMITS.questPointsMax}, не 0`);
        return;
      }
      if (factionPoints.some((fp) => fp.faction_id === row.faction_id)) {
        toast.error('Очки фракции: одна фракция указана дважды');
        return;
      }
      factionPoints.push({ faction_id: row.faction_id, points: pts });
    }

    // FEAT-219: chains, turn-in place, reward choice
    if (editingId && form.prerequisite_quest_ids.includes(editingId)) {
      toast.error('Квест не может требовать сам себя');
      return;
    }
    if (form.prerequisite_quest_ids.length > QUEST_PREREQUISITES_MAX) {
      toast.error(`Предыдущих квестов — не больше ${QUEST_PREREQUISITES_MAX}`);
      return;
    }
    // FEAT-249 stage 3: hint / letter / after-quest hints (sent every time; null / [] clear)
    const leadContent = leadContentPayload(form.lead_content, {
      editingId,
      allowed: leadContentAllowed(form.source_type, form.quest_type, form.hide_source_hint),
    });
    if (typeof leadContent === 'string') {
      toast.error(leadContent);
      return;
    }
    const rewardOptions = buildRewardOptionsPayload(form.reward_options);
    if (typeof rewardOptions === 'string') {
      toast.error(rewardOptions);
      return;
    }

    // FEAT-220: stages — every objective sits in a stage; the graph itself is checked by the server
    const stageIndex = new Map(form.stages.map((st, i) => [st.uid, i]));
    let stagesPayload: QuestStageWrite[] | undefined;
    if (form.staged) {
      const unassigned = form.objectives.findIndex((o) => o.stage_uid === null || !stageIndex.has(o.stage_uid));
      if (unassigned >= 0) {
        toast.error(`Задача ${unassigned + 1}: выберите этап`);
        return;
      }
      const built = buildStagesPayload(form.stages, objectiveCount);
      if (typeof built === 'string') {
        toast.error(built);
        return;
      }
      stagesPayload = built;
    } else if (savedStages.length > 0) {
      stagesPayload = []; // the toggle was switched off: make the quest stageless
    }
    // FEAT-252: quest-level «судьба жителя» (sent every time, [] clears)
    const questFates = fatesPayload(form.npc_fates, 'Судьба жителя задания');
    if (typeof questFates === 'string') {
      toast.error(questFates);
      return;
    }
    // FEAT-260: sent on every edit ([] clears); a new quest has nobody to choose from yet
    const npcSecrets = secretsPayload(
      form.npc_secrets,
      form.staged ? form.stages : [],
      form.source_type === 'npc' ? form.npc_id : null,
    );
    if (typeof npcSecrets === 'string') {
      toast.error(npcSecrets);
      return;
    }

    const payload = {
      // FEAT-222: the source — an NPC quest carries no board / customer, a board quest no giver NPC
      // (FEAT-223: item / place quests carry neither; their own fields are sent only for their source)
      source_type: form.source_type,
      npc_id: isNpc ? form.npc_id : null,
      board_id: isBoard ? form.board_id : null,
      customer_text: isBoard ? form.customer_text.trim() || null : null,
      customer_npc_id: isBoard ? form.customer_npc_id : null,
      ...(isBoard
        ? {
            notice_style: form.notice_style || null,
            seal_color: form.notice_style === 'seal' ? form.seal_color : null,
          }
        : {}),
      ...(isItem ? { source_item_ids: form.source_item_ids, consume_source_item: form.consume_source_item } : {}),
      ...(isPlace
        ? {
            place_location_id: form.place_location_id,
            discovery_text: form.discovery_text.trim(),
            discovery_hidden_until_met: form.discovery_hidden_until_met,
          }
        : {}),
      title: form.title.trim(),
      description: form.description.trim(),
      quest_type: form.quest_type,
      min_level: form.min_level,
      reward_currency: form.reward_currency,
      reward_exp: form.reward_exp,
      reward_items: form.reward_items
        .filter((ri) => ri.item_id !== null)
        .map((ri) => ({ item_id: ri.item_id, quantity: ri.quantity })),
      objectives: form.objectives.map((obj, idx) => ({
        // FEAT-218: a saved objective keeps its id → the server keeps the players' progress
        ...(obj.id ? { id: obj.id } : {}),
        description: obj.description,
        objective_type: obj.objective_type,
        target_count: obj.target_count,
        target_id: obj.target_id,
        target_npc_id:
          obj.objective_type === 'deliver' || obj.objective_type === ESCORT_OBJECTIVE ? obj.target_npc_id : null,
        sort_order: idx,
        params: cleanObjectiveParams(obj.objective_type, obj.params),
        ...(form.staged && obj.stage_uid !== null ? { stage_index: stageIndex.get(obj.stage_uid) ?? null } : {}),
      })),
      is_active: form.is_active,
      reputation_reward: reputationReward,
      min_reputation_tier: form.min_reputation_tier,
      fame_reward: fameReward,
      shadow_reward: shadowReward,
      reward_title_id: form.reward_title_id,
      min_fame_tier: form.min_fame_tier,
      faction_id: form.faction_id,
      min_faction_rank_id: form.faction_id ? form.min_faction_rank_id : null,
      faction_points_rewards: factionPoints.length ? factionPoints : null,
      // FEAT-219: full lists every time ([] clears); a journal quest has no turn-in NPC
      prerequisite_quest_ids: form.prerequisite_quest_ids,
      turn_in_mode: form.turn_in_mode,
      turn_in_npc_id: form.turn_in_mode === 'npc' ? form.turn_in_npc_id : null,
      // FEAT-223: «у доски» for any source; null on a board quest = its own board
      turn_in_board_id: form.turn_in_mode === 'board' ? form.turn_in_board_id : null,
      reward_options: rewardOptions,
      // FEAT-220: omitted = unchanged (stageless quest), [] = drop the stages
      ...(stagesPayload !== undefined ? { stages: stagesPayload } : {}),
      // FEAT-221: sent every time (null clears the limit / cooldown / conditions)
      ...timeFailPayload(form.time_fail),
      is_party: form.is_party,
      // FEAT-227: sent every time (null clears the take conditions)
      is_world: form.is_world,
      show_stages: form.show_stages, // FEAT-258: sent every time
      take_conditions: form.take_conditions.length ? form.take_conditions.map(cleanCondition) : null,
      // FEAT-229: sent every time ([] / null clear)
      ...courierPayload(form.courier),
      pool_pinned: form.pool_pinned, // FEAT-230
      hide_source_hint: form.hide_source_hint, // FEAT-245
      npc_fates: questFates, // FEAT-252
      ...(editingId ? { npc_secrets: npcSecrets } : {}), // FEAT-260
      ...leadContent, // FEAT-249 stage 3
    };

    setSaving(true);
    setFieldErrors(NO_FIELD_ERRORS);
    setSourceError(null);
    try {
      const res = editingId
        ? await axios.put<{ warnings?: string[] }>(`${BASE_URL}/locations/admin/quests/${editingId}`, payload)
        : await axios.post<{ warnings?: string[] }>(`${BASE_URL}/locations/admin/quests`, payload);
      toast.success(editingId ? 'Квест обновлён' : 'Квест создан');
      const savedWarnings = Array.isArray(res.data?.warnings) ? res.data.warnings : [];
      if (savedWarnings.length) toast(`Внимание: ${savedWarnings.join('; ')}`, { duration: 8000 });
      const moved =
        (source.kind === 'npc' && (form.source_type !== 'npc' || form.npc_id !== source.npcId)) ||
        (source.kind === 'board' && (form.source_type !== 'board' || form.board_id !== source.boardId)) ||
        (source.kind === 'item' && (form.source_type !== 'item' || !form.source_item_ids.includes(source.itemId))) ||
        (source.kind === 'place' && (form.source_type !== 'place' || form.place_location_id !== source.locationId)) ||
        (source.kind === 'personal' && form.source_type !== 'personal');
      if (moved) toast('Задание перенесено — теперь оно в списке нового источника', { duration: 6000 });
      setEditorOpen(false);
      setEditingId(null);
      fetchQuests();
    } catch (err) {
      // 422 validation comes as a list — each message is prefixed with the objective / stage / fail condition
      // it is about and also shown on that card; 409 (a stage used by a dialogue or by another quest's fail
      // conditions) and some 422s (a party quest with «Собрать» in its saved objectives) are plain strings.
      toast.error(adminSaveErrorMessage(err, 'Не удалось сохранить квест', describeQuestLoc(form.stages)));
      setFieldErrors(questFieldErrors(err));
      // FEAT-222: 400 of the source checks (board / NPC / customer / turn-in / delivery) — also shown in place
      if (axios.isAxiosError(err) && err.response?.status === 400) {
        setSourceError(apiErrorMessage(err, 'Не удалось сохранить квест'));
      }
    } finally {
      setSaving(false);
    }
  };

  /** One objective row (FEAT-220: + its stage select and the inline 422 message). */
  const renderObjective = (obj: QuestObjectiveForm, idx: number) => {
    const knownType = OBJECTIVE_TYPES.some((t) => t.value === obj.objective_type);
    const kind = targetKind(obj.objective_type);
    return (
      <div key={obj.id ?? `new-${idx}`} className="flex flex-col gap-2 bg-white/[0.03] rounded-card p-3">
        <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
          {/* Description */}
          <input
            value={obj.description}
            onChange={(e) => updateObjective(idx, 'description', e.target.value)}
            className="input-underline !text-sm flex-1 min-w-0"
            placeholder="Описание задачи..."
          />

          {/* Type */}
          <select
            value={obj.objective_type}
            onChange={(e) => updateObjective(idx, 'objective_type', e.target.value)}
            className="input-underline !text-sm sm:max-w-[200px]"
          >
            {!knownType && (
              <option value={obj.objective_type} className="bg-site-dark text-white">
                {obj.objective_type} (устаревший тип — выберите другой)
              </option>
            )}
            {OBJECTIVE_TYPES.filter(
              (t) => !(form.is_party && t.value === PARTY_FORBIDDEN_OBJECTIVE && obj.objective_type !== t.value),
            ).map((t) => (
              <option key={t.value} value={t.value} className="bg-site-dark text-white">
                {form.is_party && t.value === PARTY_FORBIDDEN_OBJECTIVE ? `${t.label} (нельзя в групповом)` : t.label}
              </option>
            ))}
          </select>

          {/* Target (contextual by type): searched by name or id */}
          {obj.objective_type === 'kill_mob_tier' && (
            <select
              value={obj.target_id ?? ''}
              onChange={(e) => setObjectiveTarget(idx, e.target.value ? Number(e.target.value) : null)}
              className="input-underline !text-sm sm:max-w-[160px]"
            >
              <option value="" className="bg-site-dark text-white">— Тир —</option>
              <option value={1} className="bg-site-dark text-white">Обычный (normal)</option>
              <option value={2} className="bg-site-dark text-white">Элитный (elite)</option>
              <option value={3} className="bg-site-dark text-white">Босс (boss)</option>
            </select>
          )}

          {kind && (
            <div className="w-full sm:w-[220px] sm:shrink-0 min-w-0" title={TARGET_OPTIONAL_HINT[obj.objective_type]}>
              <EntityPicker
                key={obj.objective_type}
                kind={kind}
                value={obj.target_id}
                onChange={(id) => setObjectiveTarget(idx, id)}
              />
            </div>
          )}

          {/* Target count (FEAT-225: a riddle is always 1; FEAT-253: an escort too) */}
          {!SINGLE_COUNT_OBJECTIVES.has(obj.objective_type) && (
            <input
              type="number"
              value={obj.target_count}
              onChange={(e) =>
                updateObjective(idx, 'target_count', Math.min(TARGET_COUNT_MAX, Number(e.target.value) || 1))
              }
              min={1}
              max={TARGET_COUNT_MAX}
              className="input-underline !text-sm sm:max-w-[80px]"
              title="Количество"
            />
          )}

          {/* Remove */}
          <button
            onClick={() => removeObjective(idx)}
            className="text-site-red hover:text-white transition-colors p-1 shrink-0 self-end sm:self-center"
            title="Удалить задачу"
          >
            <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* FEAT-220: the stage of the objective */}
      {form.staged && (
        <label className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-2 min-w-0">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">Этап задачи</span>
          <select
            value={obj.stage_uid ?? ''}
            onChange={(e) => e.target.value && setObjectiveStage(idx, e.target.value)}
            className="input-underline !text-sm w-full sm:w-auto sm:min-w-[220px] min-w-0"
          >
            {(obj.stage_uid === null || !form.stages.some((st) => st.uid === obj.stage_uid)) && (
              <option value={obj.stage_uid ?? ''} className="bg-site-dark text-white">— Выберите этап —</option>
            )}
            {form.stages.map((st, si) => (
              <option key={st.uid} value={st.uid} className="bg-site-dark text-white">
                {stageLabel(form.stages, si)}
              </option>
            ))}
          </select>
        </label>
      )}

      {/* FEAT-218: deliver — who takes the item */}
        {obj.objective_type === 'deliver' && (
          <div className="flex flex-col sm:flex-row sm:items-center gap-2">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">
              Кому доставить
            </span>
            <div className="w-full sm:w-[260px] min-w-0">
              <EntityPicker
                kind="npc"
                value={obj.target_npc_id}
                onChange={(id) => setObjectiveTargetNpc(idx, id)}
              />
            </div>
            {!obj.target_npc_id &&
              (form.source_type !== 'npc' ? (
                <span className="text-site-red text-xs">У задания без жителя-источника нет квестодателя — укажите получателя</span>
              ) : (
                <span className="text-white/55 text-xs">По умолчанию — квестодатель ({giverLabel})</span>
              ))}
          </div>
        )}

        {/* FEAT-253: escort_npc — whom to escort (the picker above is the destination) */}
        {obj.objective_type === ESCORT_OBJECTIVE && (
          <div className="flex flex-col sm:flex-row sm:items-center gap-2">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">
              Кого сопроводить
            </span>
            <div className="w-full sm:w-[260px] min-w-0">
              <EntityPicker
                kind="npc"
                value={obj.target_npc_id}
                onChange={(id) => setObjectiveTargetNpc(idx, id)}
              />
            </div>
            {!obj.target_npc_id && <span className="text-site-red text-xs">Выберите жителя</span>}
            <span className="text-white/55 text-xs">Место назначения — в поле цели выше</span>
          </div>
        )}

        {/* FEAT-219: per-type filters */}
        {hasObjectiveParams(obj.objective_type) && (
          <div className="flex flex-col gap-2 border-l border-white/10 pl-3">
            <ObjectiveParamsEditor
              key={obj.objective_type}
              objectiveType={obj.objective_type}
              params={obj.params}
              onChange={(params) => setObjectiveParams(idx, params)}
            />
          </div>
        )}

        {/* FEAT-218: how this type is counted */}
        {OBJECTIVE_HINTS[obj.objective_type] && (
          <span className="text-white/55 text-xs leading-snug">
            {OBJECTIVE_HINTS[obj.objective_type]}
            {KILL_OBJECTIVE_TYPES.has(obj.objective_type) && KILL_FILTER_HINT}
            {obj.id &&
              (obj.objective_type === RIDDLE_OBJECTIVE
                ? ' Правка вопроса, ответов и лимитов не сбрасывает уже разгаданные загадки и потраченные попытки; смена типа — обнуляет.'
                : ' Смена типа, цели или параметров обнуляет прогресс этой задачи у игроков.')}
          </span>
        )}
        {form.is_party && obj.objective_type === PARTY_FORBIDDEN_OBJECTIVE && (
          <span className="text-site-red text-xs leading-snug">
            В групповом задании «Собрать» недоступно (сумка у каждого своя) — выберите «Доставить»: доставка любого
            участника засчитывается всем.
          </span>
        )}
      {fieldErrors.objectives[idx] && <span className="text-site-red text-xs">{fieldErrors.objectives[idx]}</span>}
      </div>
    );
  };

  /** FEAT-222: how the default recipient / turn-in NPC is named in hints */
  const giverLabel =
    source.kind === 'npc' && form.npc_id === source.npcId ? source.npcName : 'выбранный житель-квестодатель';

  /**
   * FEAT-222 / FEAT-223: switch the source. «У доски» exists for every source; leaving a board quest whose
   * turn-in board was «its own» pins that board explicitly so the turn-in place does not change silently.
   */
  const setSourceType = (next: QuestSourceType) =>
    setForm((prev) => {
      if (prev.source_type === next) return prev;
      const pinOwnBoard =
        prev.source_type === 'board' && prev.turn_in_mode === 'board' && !prev.turn_in_board_id && prev.board_id;
      const base: QuestFormData = pinOwnBoard
        ? { ...prev, turn_in_board_id: prev.board_id, turn_in_board_location_id: prev.board_location_id }
        : prev;
      switch (next) {
        case 'npc':
          return { ...base, source_type: 'npc', npc_id: prev.npc_id ?? (source.kind === 'npc' ? source.npcId : null) };
        case 'board':
          return {
            ...base,
            source_type: 'board',
            board_id: prev.board_id ?? (source.kind === 'board' ? source.boardId : null),
            board_location_id: prev.board_location_id ?? (source.kind === 'board' ? source.locationId : null),
          };
        case 'item':
          return {
            ...base,
            source_type: 'item',
            source_item_ids:
              prev.source_item_ids.length || source.kind !== 'item' ? prev.source_item_ids : [source.itemId],
          };
        case 'place':
          return {
            ...base,
            source_type: 'place',
            place_location_id: prev.place_location_id ?? (source.kind === 'place' ? source.locationId : null),
          };
        case 'personal':
          // FEAT-224: no source fields — the server clears the other sources' fields on save
          return { ...base, source_type: 'personal' };
      }
    });

  /** FEAT-222: «Авто» resolves to «Розыск» when the first objective is «Убить моба (конкретного)» */
  const autoNoticeStyle: NoticeStyle = (() => {
    const first = form.staged
      ? form.objectives.find((o) => o.stage_uid === form.stages[0]?.uid)
      : form.objectives[0];
    return first?.objective_type === 'kill_mob' && first.target_id ? 'wanted' : 'plain';
  })();

  /** FEAT-221: 1-based numbers of «Собрать» objectives (forbidden in a party quest) */
  // FEAT-229: the anti-farm rules, live
  const courierWarnings = courierRuleWarnings(form.courier, {
    questType: form.quest_type,
    failIsFinal: form.time_fail.fail_is_final,
    cooldownMinutes: durationMinutes(form.time_fail.retry_cooldown),
    isParty: form.is_party,
    isWorld: form.is_world,
  });

  const partyCollectRows = form.objectives
    .map((o, i) => (o.objective_type === PARTY_FORBIDDEN_OBJECTIVE ? i + 1 : 0))
    .filter((n) => n > 0);

  /* ── Render ── */

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
        {!embedded && (
          <>
            <button
              onClick={onClose}
              className="text-white/50 hover:text-white transition-colors flex items-center gap-1 text-sm"
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M15 19l-7-7 7-7" />
              </svg>
              {source.kind === 'npc' ? 'Назад к НПС' : 'Назад'}
            </button>
            <h2 className="gold-text text-xl sm:text-2xl font-medium uppercase tracking-[0.06em]">
              {source.kind === 'npc'
                ? `Квесты: ${source.npcName}`
                : source.kind === 'board'
                  ? `Задания доски: ${source.boardName}`
                  : source.kind === 'item'
                    ? `Задания предмета: ${source.itemName}`
                    : source.kind === 'place'
                      ? `Находки: ${source.locationName}`
                      : 'Персональные задания'}
            </h2>
          </>
        )}
        <button type="button" className="btn-blue !text-sm !px-5 !py-2 sm:ml-auto" onClick={openCreateForm}>
          Создать квест
        </button>
      </div>

      {/* FEAT-230: the rotating pool of a board / an NPC */}
      {!editorOpen && (source.kind === 'npc' || source.kind === 'board') && (
        <QuestPoolPanel kind={source.kind} sourceId={sourceId} reloadToken={quests} />
      )}

      {/* Quests list */}
      {!editorOpen && (
        <div className="gray-bg p-4 sm:p-6">
          {loadingQuests ? (
            <div className="flex items-center justify-center py-8">
              <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
            </div>
          ) : quests.length === 0 ? (
            <p className="text-center text-white/50 text-sm py-6">Квесты не найдены</p>
          ) : (
            <div className="flex flex-col gap-3">
              {quests.map((quest) => (
                <div
                  key={quest.id}
                  className="flex flex-col sm:flex-row items-start sm:items-center gap-3 bg-white/[0.03] rounded-card p-4"
                >
                  <div className="flex flex-col gap-1 min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-white text-sm font-medium">{quest.title}</span>
                      <span className="px-2 py-0.5 rounded-full bg-gold/20 text-gold text-[10px] font-medium uppercase">
                        {QUEST_TYPES.find((t) => t.value === quest.quest_type)?.label || quest.quest_type}
                      </span>
                      {!quest.is_active && (
                        <span className="px-2 py-0.5 rounded-full bg-site-red/20 text-site-red text-[10px] font-medium uppercase">
                          Неактивен
                        </span>
                      )}
                      {/* FEAT-227: world quest + its state (open / closed: by whom, when) */}
                      {quest.is_world && <WorldStateChip state={quest.world_state ?? null} />}
                      {/* FEAT-230: always shown, outside the source's pool */}
                      {quest.pool_pinned && (quest.quest_type === 'daily' || quest.quest_type === 'weekly') && (
                        <span
                          className="px-2 py-0.5 rounded-full bg-gold/10 text-gold/80 text-[10px] font-medium uppercase"
                          title="Видно каждый день, вне пула"
                        >
                          Вне пула
                        </span>
                      )}
                      {/* FEAT-221: time limit / party quest */}
                      {quest.time_limit_minutes != null && quest.time_limit_minutes > 0 && (
                        <span
                          className="px-2 py-0.5 rounded-full bg-site-blue/20 text-site-blue text-[10px] font-medium uppercase"
                          title="Лимит времени на выполнение"
                        >
                          Таймер: {formatMinutesShort(quest.time_limit_minutes)}
                        </span>
                      )}
                      {quest.is_party && (
                        <span
                          className="px-2 py-0.5 rounded-full bg-stat-energy/20 text-stat-energy text-[10px] font-medium uppercase"
                          title="Групповое задание: берёт лидер отряда"
                        >
                          Отряд
                        </span>
                      )}
                      {/* FEAT-222: the customer signature of a board note */}
                      {quest.source_type === 'board' && quest.customer_text && (
                        <span className="px-2 py-0.5 rounded-full bg-white/10 text-white/70 text-[10px] font-medium">
                          Заказчик: {quest.customer_text}
                        </span>
                      )}
                      {/* FEAT-219: admin warnings (turn-in NPC, inactive previous quest) */}
                      {quest.warnings && quest.warnings.length > 0 && (
                        <span
                          className="px-2 py-0.5 rounded-full bg-gold/15 text-gold text-[10px] font-medium uppercase"
                          title={quest.warnings.join('\n')}
                        >
                          Внимание: {quest.warnings.length}
                        </span>
                      )}
                    </div>
                    {quest.warnings && quest.warnings.length > 0 && (
                      <span className="text-gold/80 text-xs leading-snug">{quest.warnings.join(' · ')}</span>
                    )}
                    {quest.is_world && quest.world_state?.status === 'closed' && (
                      <span className="text-site-red/80 text-xs leading-snug break-words">
                        {worldStateText(quest.world_state)}
                      </span>
                    )}
                    <span className="text-white/40 text-xs">
                      ID: {quest.id} | Мин. уровень: {quest.min_level}
                      {quest.objectives_count != null && ` | Задач: ${quest.objectives_count}`}
                      {/* FEAT-223: how many notes open the quest */}
                      {quest.source_type === 'item' && ` | Предметов: ${quest.source_items_count ?? 0}`}
                      {/* FEAT-224: GM assignments */}
                      {canAssign && (quest.assignments_count ?? 0) > 0 &&
                        ` | Выдач: ${quest.assignments_count}${
                          quest.open_offers_count ? ` (ждут ответа: ${quest.open_offers_count})` : ''
                        }`}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 shrink-0">
                    {canAssign && (
                      <button
                        type="button"
                        onClick={() =>
                          setAssignTarget({ id: quest.id, title: quest.title, isParty: !!quest.is_party })
                        }
                        className="text-sm text-gold hover:text-white transition-colors"
                      >
                        Выдать персонажу
                      </button>
                    )}
                    <button
                      onClick={() => openEditForm(quest.id)}
                      className="text-sm text-white hover:text-site-blue transition-colors"
                    >
                      Редактировать
                    </button>
                    <button
                      onClick={() => handleDeleteQuest(quest.id)}
                      className="text-sm text-site-red hover:text-white transition-colors"
                    >
                      Удалить
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Editor form */}
      {editorOpen && (
        <div className="gray-bg p-4 sm:p-6 flex flex-col gap-5">
          <h3 className="gold-text text-lg sm:text-xl font-medium uppercase tracking-[0.06em]">
            {editingId ? 'Редактирование квеста' : 'Новый квест'}
          </h3>

          {/* FEAT-219: server warnings of the saved quest */}
          {editWarnings.length > 0 && (
            <div className="flex flex-col gap-1 rounded-card border border-gold/40 bg-gold/10 px-3 py-2.5">
              <span className="text-gold text-xs font-medium uppercase tracking-[0.06em]">Внимание</span>
              <ul className="flex flex-col gap-0.5 list-disc pl-4">
                {editWarnings.map((w) => (
                  <li key={w} className="text-gold/90 text-sm leading-snug">{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* FEAT-222: «Источник и объявление» — an NPC or a board; the note look of a board quest */}
          <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Источник задания</span>
            <div className="flex flex-col sm:flex-row sm:flex-wrap gap-2 sm:gap-x-6">
              {QUEST_SOURCE_TYPES.map((st) => (
                <label key={st} className="flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="radio"
                    name="quest_source_type"
                    checked={form.source_type === st}
                    onChange={() => setSourceType(st)}
                    className="w-4 h-4 accent-gold"
                  />
                  <span className="text-white/80 text-sm">{SOURCE_LABELS[st]}</span>
                </label>
              ))}
            </div>

            {/* FEAT-223: a note item — reading it in the inventory offers the quest */}
            {form.source_type === 'item' && (
              <>
                <QuestSourceItemsField
                  ids={form.source_item_ids}
                  info={sourceItemsInfo}
                  onChange={(ids) => setForm((prev) => ({ ...prev, source_item_ids: ids.slice(0, QUEST_SOURCE_ITEMS_MAX) }))}
                />
                {editingId && form.source_item_ids.length === 0 && (
                  <span className="text-gold/90 text-xs">
                    Ни один предмет не привязан — задание без источника. Выберите предмет.
                  </span>
                )}
                <label className="flex items-start gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={form.consume_source_item}
                    onChange={(e) => setForm((prev) => ({ ...prev, consume_source_item: e.target.checked }))}
                    className="w-4 h-4 mt-0.5 accent-gold shrink-0"
                  />
                  <span className="text-white/80 text-sm">Забирать предмет при взятии (записка «уходит» в задание)</span>
                </label>
                <span className="text-white/40 text-xs leading-snug">
                  Игрок нажимает у предмета «Прочитать» и видит текст записки и задание. Один предмет открывает одно
                  задание; до {QUEST_SOURCE_ITEMS_MAX} предметов на задание. Если предмет не забирать — он остаётся, а
                  повторно взять задание можно по обычным правилам. Регион задания: при сдаче у жителя или у доски — их
                  локация, при сдаче из журнала — где был персонаж, когда взял задание. Выдать в диалоге жителя нельзя.
                </span>
              </>
            )}

            {/* FEAT-223: a place — «Вы замечаете…» on the location page */}
            {form.source_type === 'place' && (
              <>
                <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">Локация</span>
                  <div className="w-full sm:w-[280px] min-w-0">
                    <EntityPicker
                      kind="location"
                      value={form.place_location_id}
                      onChange={(id) => setForm((prev) => ({ ...prev, place_location_id: id }))}
                    />
                  </div>
                </div>
                {editingId && form.place_location_id === null && (
                  <span className="text-gold/90 text-xs">Локация удалена — задание без источника. Выберите новую.</span>
                )}
                <label className="flex flex-col gap-1 min-w-0">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                    Что замечает персонаж ({form.discovery_text.length}/{QUEST_DISCOVERY_TEXT_MAX})
                  </span>
                  <textarea
                    value={form.discovery_text}
                    maxLength={QUEST_DISCOVERY_TEXT_MAX}
                    onChange={(e) => setForm((prev) => ({ ...prev, discovery_text: e.target.value }))}
                    rows={4}
                    placeholder="У колодца вы замечаете свежие следы, уходящие в сторону леса…"
                    className="textarea-bordered w-full"
                  />
                </label>
                <label className="flex items-start gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={form.discovery_hidden_until_met}
                    onChange={(e) => setForm((prev) => ({ ...prev, discovery_hidden_until_met: e.target.checked }))}
                    className="w-4 h-4 mt-0.5 accent-gold shrink-0"
                  />
                  <span className="text-white/80 text-sm">Показывать, только когда требования выполнены</span>
                </label>
                <span className="text-white/40 text-xs leading-snug">
                  {form.discovery_hidden_until_met
                    ? 'Пока требования не выполнены, находки не видно совсем — тайна не светится замком.'
                    : 'Находку видно и с невыполненными требованиями — с замком и «Нужно: …».'}{' '}
                  Блок «Вы замечаете…» появляется на странице локации, когда персонаж там и задание ему доступно; в
                  первый раз приходит уведомление. «Пройти мимо» скрывает находку до следующего прихода. Регион
                  задания — регион этой локации. Выдать в диалоге жителя нельзя.
                </span>
              </>
            )}

            {/* FEAT-224: a personal quest — only a GM gives it */}
            {form.source_type === 'personal' && (
              <span className="text-white/40 text-xs leading-snug">
                Такое задание нигде не висит — ни у жителя, ни на доске, ни в записке. Его выдаёт ГМ кнопкой
                «Выдать персонажу» (после сохранения). Игрок видит подпись «Летописец». Регион задания: при сдаче у
                жителя или у доски — их локация, при сдаче из журнала — где был персонаж, когда принял задание.
              </span>
            )}

            {form.source_type === 'npc' && (
              <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">Кто выдаёт</span>
                <div className="w-full sm:w-[280px] min-w-0">
                  <EntityPicker
                    kind="npc"
                    value={form.npc_id}
                    onChange={(id) => setForm((prev) => ({ ...prev, npc_id: id }))}
                  />
                </div>
              </div>
            )}
            {form.source_type === 'board' && (
              <>
                <div className="flex flex-col gap-1.5 min-w-0">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Доска</span>
                  <BoardPicker
                    locationId={form.board_location_id}
                    boardId={form.board_id}
                    onLocationChange={(id) => setForm((prev) => ({ ...prev, board_location_id: id }))}
                    onBoardChange={(id) => setForm((prev) => ({ ...prev, board_id: id }))}
                  />
                  {editingId && form.board_id === null && (
                    <span className="text-gold/90 text-xs">Доска удалена — задание без источника. Выберите новую доску.</span>
                  )}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                      Заказчик ({form.customer_text.length}/{QUEST_CUSTOMER_TEXT_MAX})
                    </span>
                    <input
                      value={form.customer_text}
                      maxLength={QUEST_CUSTOMER_TEXT_MAX}
                      onChange={(e) => setForm((prev) => ({ ...prev, customer_text: e.target.value }))}
                      placeholder="Староста Холма Эха, Орден охотников, Жители…"
                      className="input-underline w-full"
                    />
                    <span className="text-white/40 text-xs">Подпись на объявлении; пусто — имя жителя-заказчика или название доски</span>
                  </label>
                  <div className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Житель-заказчик (необязательно)</span>
                    <EntityPicker
                      kind="npc"
                      value={form.customer_npc_id}
                      onChange={(id) => setForm((prev) => ({ ...prev, customer_npc_id: id }))}
                    />
                    <span className="text-white/40 text-xs">Только ссылка: задание он не выдаёт и сдача у него не включается сама</span>
                  </div>
                </div>

                <div className="flex flex-col gap-2 min-w-0">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Вид объявления</span>
                  <div className="flex flex-wrap gap-2">
                    {(['', 'plain', 'wanted', 'seal'] as const).map((style) => (
                      <button
                        key={style || 'auto'}
                        type="button"
                        onClick={() =>
                          setForm((prev) => ({
                            ...prev,
                            notice_style: style,
                            seal_color: style === 'seal' ? prev.seal_color ?? 'red' : prev.seal_color,
                          }))
                        }
                        className={`px-3 py-1.5 rounded-full text-xs transition-colors border ${
                          form.notice_style === style
                            ? 'border-gold text-gold bg-gold/10'
                            : 'border-white/20 text-white/70 hover:text-white hover:border-white/40'
                        }`}
                      >
                        {style === '' ? `Авто (${NOTICE_STYLE_LABELS[autoNoticeStyle].toLowerCase()})` : NOTICE_STYLE_LABELS[style]}
                      </button>
                    ))}
                  </div>
                  <span className="text-white/40 text-xs leading-snug">
                    {form.notice_style === ''
                      ? 'Авто: «Розыск», если первая задача — «Убить моба (конкретного)», иначе записка.' +
                        (effectiveNotice && editingId ? ` Сохранённое задание сейчас: «${NOTICE_STYLE_LABELS[effectiveNotice]}».` : '')
                      : NOTICE_STYLE_HINTS[form.notice_style]}
                  </span>
                  {form.notice_style === 'seal' && (
                    <div className="flex flex-wrap items-center gap-2" role="radiogroup" aria-label="Цвет печати">
                      {QUEST_SEAL_COLORS.map((c) => (
                        <button
                          key={c.value}
                          type="button"
                          role="radio"
                          aria-checked={form.seal_color === c.value}
                          title={c.label}
                          onClick={() => setForm((prev) => ({ ...prev, seal_color: c.value }))}
                          className={`w-8 h-8 rounded-full border-2 transition-transform ${SEAL_SWATCH[c.value]} ${
                            form.seal_color === c.value ? 'border-gold scale-110' : 'border-white/20 hover:border-white/50'
                          }`}
                        >
                          <span className="sr-only">{c.label}</span>
                        </button>
                      ))}
                      <span className="text-white/60 text-xs">
                        {QUEST_SEAL_COLORS.find((c) => c.value === form.seal_color)?.label ?? 'Цвет не выбран'}
                      </span>
                    </div>
                  )}
                </div>
                <span className="text-white/40 text-xs leading-snug">
                  Берут задание на доске после поста «Изучить доску» в этой локации. Регион задания (репутация, казна
                  для награды) — регион локации доски. Выдать такое задание в диалоге жителя нельзя.
                </span>
              </>
            )}
            {sourceError && <span className="text-site-red text-xs">{sourceError}</span>}
          </div>

          {/* Basic fields */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 sm:gap-5">
            {/* Title */}
            <label className="flex flex-col gap-1 sm:col-span-2 lg:col-span-2">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Название</span>
              <input
                name="title"
                value={form.title}
                onChange={handleChange}
                required
                className="input-underline"
                placeholder="Название квеста..."
              />
            </label>

            {/* Quest type */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Тип квеста</span>
              <select
                name="quest_type"
                value={form.quest_type}
                onChange={(e) => {
                  const next = e.target.value;
                  if (form.is_world && next !== WORLD_QUEST_TYPE) {
                    toast('Мировым может быть только обычное задание — флаг «Мировое событие» снят', { duration: 6000 });
                  }
                  setForm((prev) => ({
                    ...prev,
                    quest_type: next,
                    is_world: next === WORLD_QUEST_TYPE ? prev.is_world : false,
                    // FEAT-258: losing the world flag opens the path again
                    show_stages: prev.is_world && next !== WORLD_QUEST_TYPE ? true : prev.show_stages,
                  }));
                }}
                className="input-underline"
              >
                {QUEST_TYPES.map((t) => (
                  <option key={t.value} value={t.value} className="bg-site-dark text-white">{t.label}</option>
                ))}
              </select>
              {form.quest_type === 'daily' && (
                <span className="text-white/40 text-xs">Можно взять снова на следующий день после 03:00 МСК</span>
              )}
              {form.quest_type === 'weekly' && (
                <span className="text-white/40 text-xs">Можно взять снова в понедельник после 03:00 МСК</span>
              )}
            </label>

            {/* Reward currency */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Награда ({forms.name.toLowerCase()})</span>
              <input type="number" name="reward_currency" value={form.reward_currency} onChange={handleChange} min={0} className="input-underline" />
            </label>

            {/* Reward exp */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Награда (опыт)</span>
              <input type="number" name="reward_exp" value={form.reward_exp} onChange={handleChange} min={0} className="input-underline" />
            </label>

            {/* FEAT-197: reputation weight + tier gate */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Репутация за задание</span>
              <input
                inputMode="numeric"
                value={form.reputation_reward}
                onChange={(e) => {
                  const v = e.target.value;
                  if (SIGNED_INT_RE.test(v)) setForm((prev) => ({ ...prev, reputation_reward: v }));
                }}
                placeholder={`по умолчанию: ${DEFAULT_QUEST_REPUTATION}`}
                className="input-underline"
              />
              <span className="text-white/40 text-xs">В регионе квестодателя; пусто — вес по умолчанию</span>
            </label>

            {/* FEAT-199: fame reward + fame tier gate */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Слава за задание</span>
              <input
                inputMode="numeric"
                value={form.fame_reward}
                onChange={(e) => {
                  const v = e.target.value;
                  if (UNSIGNED_INT_RE.test(v)) setForm((prev) => ({ ...prev, fame_reward: v }));
                }}
                placeholder={`по умолчанию: ${QUEST_FAME_REWARD_DEFAULT}`}
                className="input-underline"
              />
              <span className="text-white/40 text-xs">Пусто — значение по умолчанию; 0 — без славы</span>
            </label>

            {/* FEAT-228: shadow («тень» — the hidden infamy scale) for completing */}
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Тень за задание</span>
              <input
                inputMode="numeric"
                value={form.shadow_reward}
                onChange={(e) => {
                  const v = e.target.value;
                  if (UNSIGNED_INT_RE.test(v)) setForm((prev) => ({ ...prev, shadow_reward: v }));
                }}
                placeholder="без тени"
                className="input-underline"
              />
              <span className="text-white/40 text-xs">
                Дурная слава в подполье, 0–{QUEST_SHADOW_REWARD_MAX}; пусто или 0 — без тени
              </span>
            </label>

            {/* FEAT-233: a title for completing (character-service titles) */}
            <TitleSelect
              value={form.reward_title_id}
              onChange={(id) => setForm((prev) => ({ ...prev, reward_title_id: id }))}
              label="Титул за задание"
              hint="Выдаётся при сдаче; у концовки можно задать свой титул — он добавится к этому"
              labelClassName="text-white/50 text-xs font-medium uppercase tracking-[0.06em]"
              fieldClassName="input-underline w-full"
            />
          </div>

          {/* FEAT-227: «Мировое событие» — one in the world, a race: the first to turn it in wins */}
          <div
            className={`flex flex-col gap-2 rounded-card p-3 sm:p-4 ${
              form.is_world ? 'border border-gold/40 bg-gold/[0.06]' : 'bg-white/[0.03]'
            }`}
          >
            <label
              className={`flex items-start gap-2 select-none ${
                form.quest_type === WORLD_QUEST_TYPE ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
              }`}
            >
              <input
                type="checkbox"
                checked={form.is_world}
                disabled={form.quest_type !== WORLD_QUEST_TYPE}
                onChange={(e) => {
                  const isWorld = e.target.checked;
                  setForm((prev) => ({ ...prev, is_world: isWorld, show_stages: !isWorld }));
                }}
                className="w-4 h-4 mt-0.5 accent-gold shrink-0"
              />
              <span className="text-white/90 text-sm">Мировое событие — единственное в мире</span>
            </label>
            {form.quest_type !== WORLD_QUEST_TYPE ? (
              <span className="text-white/40 text-xs leading-snug">
                Мировым может быть только обычное задание (не ежедневное, не еженедельное, не повторяемое).
              </span>
            ) : (
              <span className="text-white/40 text-xs leading-snug">
                Взять могут многие (одиночки и отряды), побеждает первый, кто сдаст. После сдачи задание исчезает у
                всех — у жителей, на досках, в записках, находках и предложениях Летописца, а у остальных, кто его
                держал, проваливается с причиной «Вас опередили» (без штрафа). Провал или отказ одного игрока задание
                для мира не закрывают. Сбросить закрытое событие можно в разделе «Мир».
              </span>
            )}
            {editingId && form.is_world && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-white/50 text-xs">Сейчас:</span>
                <WorldStateChip state={worldState} detailed />
              </div>
            )}
          </div>

          {/* FEAT-258: the path (stage titles + objectives) is visible up to the first fork */}
          <label className="flex items-start gap-2 cursor-pointer select-none bg-white/[0.03] rounded-card p-3 sm:p-4">
            <input
              type="checkbox"
              checked={form.show_stages}
              onChange={(e) => {
                const showStages = e.target.checked;
                setForm((prev) => ({ ...prev, show_stages: showStages }));
              }}
              className="w-4 h-4 mt-0.5 accent-gold shrink-0"
            />
            <span className="flex flex-col gap-1 min-w-0">
              <span className="text-white/90 text-sm">Показывать этапы заранее</span>
              <span className="text-white/40 text-xs leading-snug">
                Игрок видит названия этапов и цели до первой развилки — до взятия и в журнале. Описания, ветки и
                концовки не показываются. Для мировых заданий по умолчанию выключено.
              </span>
            </span>
          </label>

          {/* FEAT-230: «Всегда на доске» — outside the rotating pool of a board / an NPC */}
          {(form.quest_type === 'daily' || form.quest_type === 'weekly') &&
            (form.source_type === 'npc' || form.source_type === 'board') && (
              <label className="flex items-start gap-2 cursor-pointer select-none bg-white/[0.03] rounded-card p-3 sm:p-4">
                <input
                  type="checkbox"
                  checked={form.pool_pinned}
                  onChange={(e) => setForm((prev) => ({ ...prev, pool_pinned: e.target.checked }))}
                  className="w-4 h-4 mt-0.5 accent-gold shrink-0"
                />
                <span className="flex flex-col gap-1 min-w-0">
                  <span className="text-white/90 text-sm">
                    {form.source_type === 'board' ? 'Всегда на доске' : 'Всегда у жителя'} (вне пула)
                  </span>
                  <span className="text-white/40 text-xs leading-snug">
                    Если у источника включён пул заданий, это задание видно каждый день и не участвует в ротации.
                    Без пула отметка ничего не меняет.
                  </span>
                </span>
              </label>
            )}

          {/* FEAT-245: hide where this quest is given from the requirement lines of the quests that need it */}
          <label className="flex items-start gap-2 cursor-pointer select-none bg-white/[0.03] rounded-card p-3 sm:p-4">
            <input
              type="checkbox"
              checked={form.hide_source_hint}
              onChange={(e) => setForm((prev) => ({ ...prev, hide_source_hint: e.target.checked }))}
              className="w-4 h-4 mt-0.5 accent-gold shrink-0"
            />
            <span className="flex flex-col gap-1 min-w-0">
              <span className="text-white/90 text-sm">Скрыть, где берут это задание</span>
              <span className="text-white/40 text-xs leading-snug">
                Если другое задание требует это, игрок видит под строкой «задание «…»» подсказку «Где взять: локация —
                житель / доска». С этой отметкой подсказки нет — начало цепочки придётся искать самому. Для заданий
                фракций, неактивных, из предметов, личных и скрытых находок подсказки нет и так.
              </span>
            </span>
          </label>

          {/* FEAT-249 stage 3: «Намёк», «Письмо-зазывалка», «После сдачи даёт зацепки» */}
          <QuestLeadContentSection
            value={form.lead_content}
            onChange={(lead_content) => setForm((prev) => ({ ...prev, lead_content }))}
            editingId={editingId}
            letterAllowed={leadContentAllowed(form.source_type, form.quest_type, form.hide_source_hint)}
          />

          {/* FEAT-252: what any completion of the quest does to NPCs (endings have their own) */}
          <div className="bg-white/[0.03] rounded-card p-3 sm:p-4">
            <NpcFateEditor
              fates={form.npc_fates}
              onChange={(npc_fates) => setForm((prev) => ({ ...prev, npc_fates }))}
              isWorld={form.is_world}
              title="Судьба жителя при сдаче задания"
              hint={
                form.staged
                  ? 'Срабатывает при любой концовке. У концовок есть свои судьбы — они заменяют судьбу того же жителя отсюда.'
                  : 'Срабатывает при сдаче задания, один раз в мире. По умолчанию ждёт подтверждения админа в «Квестах краёв» → «Судьбы жителей».'
              }
            />
          </div>

          {/* FEAT-260: what the AI must not tell NPCs of this quest */}
          <div className="bg-white/[0.03] rounded-card p-3 sm:p-4">
            <QuestNpcSecretsEditor
              secrets={form.npc_secrets}
              onChange={(npc_secrets) => setForm((prev) => ({ ...prev, npc_secrets }))}
              candidates={secretCandidates}
              stages={form.staged ? form.stages : []}
              giverId={form.source_type === 'npc' ? form.npc_id : null}
              questSaved={editingId !== null}
              errors={fieldErrors.npcSecrets}
              generalError={fieldErrors.npcSecretsGeneral}
            />
          </div>

          {/* FEAT-219: «Требования» — what a character needs to take the quest (all of them) */}
          <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Требования для взятия</span>
            <span className="text-white/40 text-xs leading-snug">
              Пока требование не выполнено, игрок видит квест у НПС с замком и подсказкой «Нужно: …». Взятый квест не
              отбирается, даже если требование потом перестало выполняться.
            </span>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 sm:gap-5">
              <label className="flex flex-col gap-1 min-w-0">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Мин. уровень</span>
                <input type="number" name="min_level" value={form.min_level} onChange={handleChange} min={1} className="input-underline" />
              </label>

              <ReputationTierSelect
                value={form.min_reputation_tier}
                onChange={(code) => setForm((prev) => ({ ...prev, min_reputation_tier: code }))}
                hint="Репутация в регионе квестодателя; ниже этой ступени задание нельзя взять"
              />

              <label className="flex flex-col gap-1 min-w-0">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Мин. слава</span>
                <select
                  value={form.min_fame_tier ?? ''}
                  onChange={(e) => {
                    const code = e.target.value === '' ? null : e.target.value;
                    setForm((prev) => ({ ...prev, min_fame_tier: code }));
                  }}
                  className="input-underline w-full"
                >
                  <option value="" className="bg-site-dark text-white">Без ограничения</option>
                  {fameTiers.map((t) => (
                    <option key={t.code} value={t.code} className="bg-site-dark text-white">{t.name}</option>
                  ))}
                  {form.min_fame_tier && !fameTiers.some((t) => t.code === form.min_fame_tier) && (
                    <option value={form.min_fame_tier} className="bg-site-dark text-white">{form.min_fame_tier}</option>
                  )}
                </select>
                <span className="text-white/40 text-xs">Ниже этой ступени славы задание нельзя взять</span>
              </label>
            </div>

            <div className="flex flex-col gap-1.5 min-w-0">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                Предыдущие квесты ({form.prerequisite_quest_ids.length}/{QUEST_PREREQUISITES_MAX})
              </span>
              <div className="w-full lg:max-w-[560px]">
                <EntityListPicker
                  kind="quest"
                  ids={form.prerequisite_quest_ids}
                  exclude={editingId ? [editingId] : []}
                  onChange={(ids) =>
                    setForm((prev) => ({ ...prev, prerequisite_quest_ids: ids.slice(0, QUEST_PREREQUISITES_MAX) }))
                  }
                />
              </div>
              <span className="text-white/40 text-xs leading-snug">
                Нужно сдать каждый из указанных квестов. Кольцо (А требует Б, Б требует А) сервер не сохранит.
              </span>
            </div>

            {/* FEAT-227: «Условия взятия» — the same records as dialogue answers (incl. world events) */}
            <div className="flex flex-col gap-1.5 min-w-0">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                Условия взятия ({form.take_conditions.length}/{QUEST_TAKE_CONDITIONS_MAX})
              </span>
              <span className="text-white/40 text-xs leading-snug">
                Нужны все условия. Так открывается следующее звено мира для всех: «Мировое событие свершилось»,
                «…завершилось концовкой», «Уникальный моб повержен». «Предыдущие квесты» выше открывают звено только
                тем, кто их сдал сам.
              </span>
              <QuestConditionListEditor
                conditions={form.take_conditions}
                onChange={(take_conditions) => setForm((prev) => ({ ...prev, take_conditions }))}
                kinds={DIALOGUE_CONDITION_KIND_LABELS}
                defaultKind="world_quest_closed"
                max={QUEST_TAKE_CONDITIONS_MAX}
                regionDefaultHint="По умолчанию — край квестодателя"
                hints={WORLD_CONDITION_HINTS}
                errors={fieldErrors.takeConditions}
                addLabel="+ Добавить условие взятия"
              />
            </div>
          </div>

          {/* FEAT-219: «Сдача» — where the finished quest is turned in */}
          <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Сдача задания</span>
            <div className="flex flex-col sm:flex-row gap-2 sm:gap-6">
              <label className="flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="radio"
                  name="turn_in_mode"
                  checked={form.turn_in_mode === 'journal'}
                  onChange={() => setForm((prev) => ({ ...prev, turn_in_mode: 'journal', turn_in_npc_id: null }))}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">Из журнала</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="radio"
                  name="turn_in_mode"
                  checked={form.turn_in_mode === 'npc'}
                  onChange={() => setForm((prev) => ({ ...prev, turn_in_mode: 'npc' }))}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">Только у НПС</span>
              </label>
              {/* FEAT-222: at the quest's own board; FEAT-223: at any board, for every source */}
              <label className="flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="radio"
                  name="turn_in_mode"
                  checked={form.turn_in_mode === 'board'}
                  onChange={() => setForm((prev) => ({ ...prev, turn_in_mode: 'board', turn_in_npc_id: null }))}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">У доски</span>
              </label>
            </div>
            {form.turn_in_mode === 'board' && (
              <div className="flex flex-col gap-1.5 min-w-0">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Доска сдачи</span>
                <BoardPicker
                  locationId={form.turn_in_board_location_id}
                  boardId={form.turn_in_board_id}
                  onLocationChange={(id) => setForm((prev) => ({ ...prev, turn_in_board_location_id: id }))}
                  onBoardChange={(id) => setForm((prev) => ({ ...prev, turn_in_board_id: id }))}
                />
                {form.turn_in_board_id && !form.turn_in_board_location_id && savedTurnInBoardName && (
                  <span className="text-white/60 text-xs">
                    Сейчас: «{savedTurnInBoardName}». Чтобы сменить — найдите локацию и выберите доску.
                  </span>
                )}
                {form.source_type === 'board' ? (
                  form.turn_in_board_id ? (
                    <button
                      type="button"
                      onClick={() =>
                        setForm((prev) => ({ ...prev, turn_in_board_id: null, turn_in_board_location_id: null }))
                      }
                      className="self-start text-xs text-site-blue hover:text-white transition-colors"
                    >
                      Сдавать у своей доски
                    </button>
                  ) : (
                    <span className="text-white/55 text-xs">Не выбрана — сдают у своей доски задания</span>
                  )
                ) : (
                  !form.turn_in_board_id && <span className="text-site-red text-xs">Выберите доску для сдачи</span>
                )}
              </div>
            )}
            {form.turn_in_mode === 'npc' && (
              <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">У кого сдавать</span>
                <div className="w-full sm:w-[280px] min-w-0">
                  <EntityPicker
                    kind="npc"
                    value={form.turn_in_npc_id}
                    onChange={(id) => setForm((prev) => ({ ...prev, turn_in_npc_id: id }))}
                  />
                </div>
                {!form.turn_in_npc_id &&
                  (form.source_type !== 'npc' ? (
                    <span className="text-site-red text-xs">У задания без жителя-источника выберите НПС обязательно</span>
                  ) : (
                    <span className="text-white/55 text-xs">По умолчанию — квестодатель ({giverLabel})</span>
                  ))}
              </div>
            )}
            <span className="text-white/40 text-xs leading-snug">
              {form.turn_in_mode === 'npc'
                ? 'Игрок сдаёт задание в диалоге с НПС (нужен пост «Диалог с НПС»). Если НПС мёртв или нигде не стоит — игроки сдают из журнала.'
                : form.turn_in_mode === 'board'
                  ? 'Игрок сдаёт задание у выбранной доски (нужно стоять в её локации и иметь пост «Изучить доску»). Если доску выключат или удалят — взятые задания сдаются из журнала.'
                  : 'Игрок сдаёт выполненное задание из журнала в профиле.'}
            </span>
          </div>

          {/* FEAT-221: «Время и провал» */}
          <QuestTimeFailSection
            value={form.time_fail}
            onChange={(patch) => setForm((prev) => ({ ...prev, time_fail: { ...prev.time_fail, ...patch } }))}
            errors={fieldErrors.timeFail}
          />

          {/* FEAT-229: «Курьерское задание» — issued at accept, stolen versions, failure penalty */}
          <QuestCourierSection
            value={form.courier}
            onChange={(patch) => setForm((prev) => ({ ...prev, courier: { ...prev.courier, ...patch } }))}
            ruleWarnings={courierWarnings}
          />

          {/* FEAT-221: party quest */}
          <div className="flex flex-col gap-2 bg-white/[0.03] rounded-card p-3 sm:p-4">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.is_party}
                onChange={(e) => setForm((prev) => ({ ...prev, is_party: e.target.checked }))}
                className="w-4 h-4 accent-gold"
              />
              <span className="text-white/80 text-sm">Групповое задание (берёт лидер отряда, награда каждому)</span>
            </label>
            <span className="text-white/40 text-xs leading-snug">
              Взять может только лидер отряда; нужно хотя бы 2 участника, которым задание доступно. Состав фиксируется
              при взятии, прогресс общий. Одно убийство, подземелье или караван засчитывается отряду один раз; посты,
              крафт и сбор каждого суммируются. Сдаёт лидер — полную награду получает каждый оставшийся участник.
              Задача «Собрать» в групповом задании недоступна — используйте «Доставить».
            </span>
            {form.is_party && partyCollectRows.length > 0 && (
              <span className="text-site-red text-xs leading-snug">
                {partyCollectRows.length === 1 ? 'Задача' : 'Задачи'} {partyCollectRows.join(', ')}: «Собрать» нельзя в
                групповом задании — замените на «Доставить».
              </span>
            )}
          </div>

          {/* FEAT-205: faction quest + faction points */}
          <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Фракция</span>
            {factionsError ? (
              <p className="text-site-red text-xs">{factionsError}</p>
            ) : (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Только для членов фракции</span>
                    <select
                      value={form.faction_id ?? ''}
                      onChange={(e) => {
                        const id = e.target.value === '' ? null : Number(e.target.value);
                        setForm((prev) => ({ ...prev, faction_id: id, min_faction_rank_id: null }));
                      }}
                      className="input-underline w-full"
                    >
                      <option value="" className="bg-site-dark text-white">— Для всех —</option>
                      {factions.map((f) => (
                        <option key={f.id} value={f.id} className="bg-site-dark text-white">
                          {f.is_secret ? `${f.name} (тайная)` : f.name}
                        </option>
                      ))}
                    </select>
                    <span className="text-white/40 text-xs">Не-члены видят задание закрытым; задания тайной фракции им не видны вовсе</span>
                  </label>
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Мин. звание</span>
                    <select
                      value={form.min_faction_rank_id ?? ''}
                      disabled={!form.faction_id}
                      onChange={(e) => {
                        const id = e.target.value === '' ? null : Number(e.target.value);
                        setForm((prev) => ({ ...prev, min_faction_rank_id: id }));
                      }}
                      className="input-underline w-full disabled:opacity-50"
                    >
                      <option value="" className="bg-site-dark text-white">Любой участник</option>
                      {factionRanks.map((r, i) => (
                        <option key={r.id} value={r.id} className="bg-site-dark text-white">
                          {i + 1}. {r.name}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                <div className="flex flex-col gap-2">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                    Очки фракций за выполнение ({form.faction_points_rewards.length}/{FACTION_LIMITS.questRewardsMax})
                  </span>
                  {form.faction_points_rewards.map((row, idx) => (
                    <div key={idx} className="flex flex-col sm:flex-row sm:items-center gap-2">
                      <select
                        value={row.faction_id ?? ''}
                        onChange={(e) => {
                          const id = e.target.value === '' ? null : Number(e.target.value);
                          setForm((prev) => ({
                            ...prev,
                            faction_points_rewards: prev.faction_points_rewards.map((r, i) => (i === idx ? { ...r, faction_id: id } : r)),
                          }));
                        }}
                        className="input-underline !text-sm flex-1 min-w-0"
                      >
                        <option value="" className="bg-site-dark text-white">— Фракция —</option>
                        {factions.map((f) => (
                          <option key={f.id} value={f.id} className="bg-site-dark text-white">{f.name}</option>
                        ))}
                      </select>
                      <div className="flex items-center gap-2">
                        <input
                          inputMode="numeric"
                          value={row.points}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (!SIGNED_INT_RE.test(v)) return;
                            setForm((prev) => ({
                              ...prev,
                              faction_points_rewards: prev.faction_points_rewards.map((r, i) => (i === idx ? { ...r, points: v } : r)),
                            }));
                          }}
                          placeholder="±очки"
                          className="input-underline !text-sm w-24"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setForm((prev) => ({
                              ...prev,
                              faction_points_rewards: prev.faction_points_rewards.filter((_, i) => i !== idx),
                            }))
                          }
                          className="text-site-red hover:text-white transition-colors p-1"
                          title="Убрать"
                        >
                          <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    </div>
                  ))}
                  {form.faction_points_rewards.length < FACTION_LIMITS.questRewardsMax && (
                    <button
                      type="button"
                      onClick={() =>
                        setForm((prev) => ({
                          ...prev,
                          faction_points_rewards: [...prev.faction_points_rewards, { faction_id: null, points: '' }],
                        }))
                      }
                      className="text-sm text-site-blue hover:text-white transition-colors self-start"
                    >
                      + Добавить очки фракции
                    </button>
                  )}
                  <span className="text-white/40 text-xs">
                    Начисляются только тем, кто состоит во фракции; минус — штраф. Получив очки, персонаж теряет часть очков
                    во враждебных фракциях.
                  </span>
                </div>
              </>
            )}
          </div>

          {/* Description */}
          <label className="flex flex-col gap-1">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Описание</span>
            <textarea
              name="description"
              value={form.description}
              onChange={handleChange}
              rows={3}
              className="textarea-bordered text-sm"
              placeholder="Описание квеста..."
            />
          </label>

          {/* Active checkbox */}
          <label className="flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              name="is_active"
              checked={form.is_active}
              onChange={handleChange}
              className="w-4 h-4 accent-gold"
            />
            <span className="text-white/70 text-sm">Активен</span>
          </label>

          {/* ── Objectives (FEAT-220: grouped by stage when the quest has stages) ── */}
          <div className="flex flex-col gap-3">
            <div className="flex flex-col sm:flex-row sm:items-center gap-2">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                {form.staged
                  ? `Этапы (${form.stages.length}) и задачи (${form.objectives.length})`
                  : `Задачи (${form.objectives.length})`}
              </span>
              <label className="flex items-center gap-2 cursor-pointer select-none sm:ml-auto">
                <input
                  type="checkbox"
                  checked={form.staged}
                  onChange={(e) => setStaged(e.target.checked)}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">Задание из нескольких этапов</span>
              </label>
            </div>

            {!form.staged && (
              <>
                {form.objectives.map((obj, idx) => renderObjective(obj, idx))}
                <button
                  onClick={() => addObjective()}
                  className="text-sm text-site-blue hover:text-white transition-colors self-start"
                >
                  + Добавить задачу
                </button>
              </>
            )}

            {form.staged && (
              <>
                {form.objectives.some((o) => !isStagedObjective(o)) && (
                  <div className="flex flex-col gap-2 rounded-card border border-site-red/40 p-3">
                    <span className="text-site-red text-xs">Задачи без этапа — выберите этап у каждой</span>
                    {form.objectives.map((obj, idx) => (isStagedObjective(obj) ? null : renderObjective(obj, idx)))}
                  </div>
                )}
                <QuestStagesEditor
                  stages={form.stages}
                  onChange={(stages) => setForm((prev) => ({ ...prev, stages }))}
                  objectiveCount={objectiveCount}
                  onRemoveStage={removeStage}
                  stageErrors={fieldErrors.stages}
                  generalError={fieldErrors.stagesGeneral}
                  currencyLabel={forms.many.toLowerCase()}
                  failConditionErrors={fieldErrors.stageFail}
                  isWorld={form.is_world}
                  renderObjectives={(uid) => (
                    <>
                      {form.objectives.map((obj, idx) => (obj.stage_uid === uid ? renderObjective(obj, idx) : null))}
                      <button
                        type="button"
                        onClick={() => addObjective(uid)}
                        className="text-sm text-site-blue hover:text-white transition-colors self-start"
                      >
                        + Добавить задачу в этап
                      </button>
                    </>
                  )}
                />
              </>
            )}
          </div>

          {/* FEAT-218: custom objectives are ticked by a moderator */}
          {editingId && canMarkProgress && <QuestProgressPanel questId={editingId} stages={savedStages} />}

          {/* FEAT-224: GM assignments of this quest */}
          {editingId && canAssign && (
            <div className="flex flex-col gap-3">
              <button
                type="button"
                onClick={() => setAssignTarget({ id: editingId, title: form.title || `#${editingId}`, isParty: form.is_party })}
                className="btn-line !w-full sm:!w-auto sm:!px-8 self-start"
              >
                Выдать персонажу
              </button>
              <QuestAssignmentsPanel key={editingId} questId={editingId} refreshKey={assignSeq} />
            </div>
          )}

          {/* ── Reward items ── */}
          <div className="flex flex-col gap-3">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
              Предметы-награды ({form.reward_items.length})
            </span>

            {form.reward_items.map((ri, idx) => (
              <div
                key={idx}
                className="flex items-center gap-3 bg-white/[0.03] rounded-card p-3"
              >
                <span className="text-white text-sm flex-1 min-w-0 truncate">{ri.item_name}</span>
                <label className="flex items-center gap-1 shrink-0">
                  <span className="text-white/50 text-xs">x</span>
                  <input
                    type="number"
                    value={ri.quantity}
                    onChange={(e) => updateRewardItemQuantity(idx, Number(e.target.value))}
                    min={1}
                    className="input-underline !text-sm w-16"
                  />
                </label>
                <button
                  onClick={() => removeRewardItem(idx)}
                  className="text-site-red hover:text-white transition-colors p-1 shrink-0"
                  title="Удалить"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                  </svg>
                </button>
              </div>
            ))}

            {/* Item search */}
            <div className="relative max-w-sm">
              <input
                value={itemSearchQuery}
                onChange={(e) => setItemSearchQuery(e.target.value)}
                className="input-underline !text-sm"
                placeholder="Найти предмет для награды..."
              />
              {(itemSearchResults.length > 0 || searchingItems) && itemSearchQuery.length >= 2 && (
                <div className="absolute top-full left-0 right-0 z-50 mt-1 dropdown-menu max-h-48 overflow-y-auto gold-scrollbar">
                  {searchingItems ? (
                    <div className="flex items-center justify-center py-3">
                      <div className="w-4 h-4 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
                    </div>
                  ) : (
                    itemSearchResults.map((item) => (
                      <button
                        key={item.id}
                        onClick={() => addRewardItem(item)}
                        className="dropdown-item w-full text-left flex items-center gap-2"
                      >
                        {item.image ? (
                          <img src={item.image} alt={item.name} className="w-6 h-6 rounded-full object-cover shrink-0" />
                        ) : (
                          <span className="w-6 h-6 rounded-full bg-white/10 shrink-0" />
                        )}
                        <span className="truncate">{item.name}</span>
                        <span className="text-white/30 text-xs ml-auto shrink-0">#{item.id}</span>
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>
          </div>

          {/* FEAT-219: reward variants — the player picks one */}
          <QuestRewardOptionsEditor
            options={form.reward_options}
            onChange={(reward_options) => setForm((prev) => ({ ...prev, reward_options }))}
            currencyLabel={forms.many.toLowerCase()}
          />

          {/* Actions */}
          <div className="flex flex-col sm:flex-row gap-3 sm:gap-4 pt-2">
            <button
              onClick={handleSave}
              disabled={saving}
              className="btn-blue !text-base !px-8 !py-2 disabled:opacity-50"
            >
              {saving ? 'Сохранение...' : editingId ? 'Сохранить' : 'Создать'}
            </button>
            <button
              onClick={() => {
                setEditorOpen(false);
                setEditingId(null);
              }}
              className="btn-line !w-auto !px-8"
            >
              Отмена
            </button>
          </div>
        </div>
      )}

      {/* FEAT-224: give the quest to characters */}
      {assignTarget && (
        <AssignQuestDialog
          questId={assignTarget.id}
          questTitle={assignTarget.title}
          isParty={assignTarget.isParty}
          onClose={() => setAssignTarget(null)}
          onAssigned={() => {
            setAssignSeq((n) => n + 1);
            if (!editorOpen) fetchQuests();
          }}
        />
      )}
    </div>
  );
};

export default QuestEditor;
