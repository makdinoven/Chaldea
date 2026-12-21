import type { AiReplyMark, ChoiceMark, NpcPurposeMark } from '../../../types/npcAi';

export interface Player {
  id: number;
  user_id: number;
  name: string;
  avatar: string | null;
  level: number;
  class_name: string | null;
  race_name: string | null;
  character_title?: string;
  character_title_rarity?: string;
  /** FEAT-180 stage 7: the player stands inside a house on this location (the room is not disclosed). */
  in_house?: { house_id: number; house_name: string } | null;
}

export interface NeighborLocation {
  id: number;
  name: string;
  energy_cost: number;
  image_url: string | null;
  recommended_level: number;
  /** FEAT-207: faction territory mark («Закрыто: …», «Территория фракции …»); null — open. */
  access_label?: string | null;
  /** FEAT-207: false — the viewer's character may not enter; null — unknown (not his character / public). */
  access_allowed?: boolean | null;
  /**
   * FEAT-213: a port ↔ deck passage, not a road — «board» (port → deck, shown only to a pass holder) or
   * «disembark» (deck → the port where the ship is docked). Moved by post only; never a quick move.
   */
  passage?: SeaPassage | null;
  /** FEAT-213: the ship of the passage. */
  ship_id?: number | null;
}

export type SeaPassage = 'board' | 'disembark';

export interface Post {
  post_id: number;
  character_id: number;
  character_photo: string | null;
  character_title: string | null;
  character_title_rarity: string | null;
  character_name: string;
  character_level: number | null;
  user_id: number | null;
  user_nickname: string;
  content: string;
  length: number;
  created_at: string;
  likes_count: number;
  liked_by: number[];
  // FEAT-145 item 7: intent gates declared in this post, {action_type: count}.
  gates?: Record<string, number>;
  /**
   * FEAT-159 (Phase B): gates added while editing that are still awaiting a
   * moderator's decision, `{action_type: count}` — the count is the number of
   * targets, exactly like `gates` above. Present only while a request is
   * `pending`; approved gates move into `gates`, rejected/expired ones vanish.
   *
   * They grant NOTHING yet. The UI must never present them as usable rights —
   * they are shown as «на рассмотрении» and they still cost their symbols in
   * the edit counter, because the server charges them toward the post's budget
   * (`crud.edit_post`, section 3.6 rule 2).
   */
  pending_gates?: Record<string, number>;
  /**
   * FEAT-237: quest objectives this post was written for (selected chips at
   * publication). Read-only — the selection cannot change after publishing.
   */
  quest_marks?: QuestMark[];
  /** FEAT-238: skills used in this post (snapshot at publication; read-only). */
  skill_marks?: SkillMark[];
  /** FEAT-249 stage 3: «вскрыла письмо с печатью «…»» — the letters this post opened (never their text). */
  letter_marks?: LetterMark[];
  /** FEAT-257: a decision was taken in this post («Решение: <имя>») — the NPC only, never the option's text. */
  choice_mark?: ChoiceMark | null;
  /** FEAT-246: purpose of each addressed NPC («Торговля», «Запрос на задания»…), on the source post. */
  npc_purposes?: NpcPurposeMark[];
  /** FEAT-246: set on an NPC post written by the AI in reply to a player's post. */
  ai_reply?: AiReplyMark | null;
  /**
   * FEAT-159: set when the post's text was edited after publication.
   * `null` / absent for an untouched post. ISO timestamp from the server.
   */
  edited_at?: string | null;
  /**
   * FEAT-159: the edit was made by an administrator, not by the author.
   * Derived server-side; degrades to `false` when the author's profile could
   * not be resolved, so it never falsely accuses an admin.
   */
  edited_by_admin?: boolean;
}

export interface LocationLootItem {
  id: number;
  location_id: number;
  item_id: number;
  quantity: number;
  dropped_by_character_id: number | null;
  dropped_at: string;
  item_name: string | null;
  item_image: string | null;
  item_rarity: string | null;
  item_type: string | null;
}

export interface NpcInLocation {
  id: number;
  name: string;
  avatar: string | null;
  level: number;
  class_name: string | null;
  race_name: string | null;
  npc_role: string | null;
  /** FEAT-204: a patrolling guard's rough departure bucket; null/absent = not patrolling. */
  patrol_departure?: PatrolDeparture | null;
  /** FEAT-253: the player this NPC travels with on a quest escort («В пути с …»); null/absent = not escorted. */
  escorted_by?: { id: number; name: string } | null;
}

export type PatrolDeparture = 'soon' | 'short' | 'long';

export interface LocationData {
  id: number;
  name: string;
  description: string;
  type: string;
  recommended_level: number;
  /**
   * FEAT-152 breadcrumb (A1): resolved hierarchy names from locations-service.
   * All optional/nullable — the UI hides missing segments.
   * FEAT-153 (§3.8): the ids were already on the wire (locations-service
   * `crud.py` / `schemas.py`) but only `country_id` was declared here. The
   * breadcrumb needs `region_id` to build the region link; `district_id` is
   * declared for completeness and is currently unused (no district route).
   */
  country_id?: number | null;
  region_id?: number | null;
  district_id?: number | null;
  country_name?: string | null;
  region_name?: string | null;
  district_name?: string | null;
  image_url: string | null;
  marker_type: string;
  no_quick_move?: boolean;
  is_favorited?: boolean;
  neighbors: NeighborLocation[];
  players: Player[];
  posts: Post[];
  loot: LocationLootItem[];
  npcs: NpcInLocation[];
  /**
   * FEAT-128 resource gathering nodes attached to this location. The field is
   * optional because the backend extension lands in task #11; until then the
   * key may simply be absent and the frontend treats it as an empty list.
   */
  gathering_nodes?: import('../../../types/gathering').GatheringNode[];
  /** FEAT-213: a sea zone (players never stand there). */
  is_sea_zone?: boolean;
  /** FEAT-213: this location is the deck of this ship; null — not a deck. */
  ship_id?: number | null;
  /** FEAT-213: ships at the pier of this port («У причала: …»). */
  docked_ships?: { id: number; name: string; /** FEAT-217: a player's ship */ is_owned?: boolean }[];
  /** FEAT-217: a pirate haven port — no docking refusal for wanted captains, no customs. */
  is_pirate_haven?: boolean;
  /** FEAT-214: a port whose sea zone is under an active storm («В море неспокойно»). */
  sea_unrest?: boolean;
  /** FEAT-222: switched-on quest boards (drives the «Доска» tab and the «Изучить доску» intent). */
  boards?: import('../../../types/quests').LocationBoardBrief[];
}

export type MarkerType = 'safe' | 'dangerous' | 'dungeon' | 'farm';

/**
 * FEAT-160: one entry of a post's edit history.
 *
 * Mirrors the backend `PostVersionEntry` (locations-service `app/schemas.py`),
 * verified field-for-field against the live `/openapi.json`. Pydantic v1 does
 * not mark `Optional` fields nullable in the schema, so nullability here comes
 * from the documented contract (section 3.6), not from the generated types.
 *
 * The server has **already resolved** the off-by-one described in 3.4: this
 * entry's `author_user_id` / `created_at` describe the edit that *produced*
 * this text, not the one that destroyed it. The client never re-derives that.
 */
export interface PostVersionEntry {
  /** 1-based, ascending. The current text is the highest. */
  version_no: number;
  /** Raw stored HTML of this version. Rendered as TEXT in the history modal. */
  content: string;
  /**
   * When this text became the post's text. `null` is meaningful: the post was
   * edited before the feature shipped, so the moment is unrecoverable.
   */
  created_at: string | null;
  /** Who wrote it. `null` for the post's own untouched original. */
  author_user_id: number | null;
  /** `null` when the account could not be resolved (deleted, lookup failed). */
  author_username: string | null;
  /** This entry is `posts.content` as it stands right now. */
  is_current: boolean;
}

/** FEAT-160: response of `GET /locations/posts/{id}/versions`. */
export interface PostVersionHistory {
  post_id: number;
  /** `null` for a post that was never edited. */
  post_edited_at: string | null;
  /**
   * `false` — the post was edited before the history existed, so the earliest
   * surviving entry is NOT the original wording. The modal must say so instead
   * of implying the post was untouched.
   */
  original_available: boolean;
  /** Ascending by `version_no`; the current text is last. */
  versions: PostVersionEntry[];
}

/**
 * FEAT-237 (stage 1): one eligible `rp_post` quest objective the author can
 * claim with the post being written — `GET /locations/{id}/post-quest-options`.
 * A post advances ONLY the objectives whose chips were selected.
 * Stage 1b: also the post counters (`write_posts`, `write_post_in_location`,
 * `write_chars`, `write_chars_in_location`) — `min_chars` = the 300 they reserve.
 */
export interface PostQuestOption {
  objective_id: number;
  /** `rp_post` or a post counter type. */
  objective_type: string;
  character_quest_id: number;
  quest_id: number;
  quest_title: string;
  description: string | null;
  /** Added to the post's required length when the chip is selected. */
  min_chars: number;
  /** Gate type the post must also carry; `null` = no action required. */
  intent: string | null;
  /** Required target of `intent`; `null` = any target of that type. */
  intent_target_id: number | null;
  intent_target_name: string | null;
  current_count: number;
  target_count: number;
  /** FEAT-244: edit options only — the post already holds the required gate unit (target included). */
  intent_held?: boolean | null;
  /** Objective of a party run — the post advances the whole party. */
  party: boolean;
}

/** FEAT-237: a quest objective a post was written for (`PostResponse.quest_marks`). */
export interface QuestMark {
  quest_title: string;
  objective_id: number;
  /** FEAT-243: the chip's objective type (absent on marks of a just-created post). */
  objective_type?: string;
  /** FEAT-243: characters the chip costs in the post's budget (the edit modal charges it). */
  min_chars?: number;
  /** FEAT-244: the gate the chip required (its cost is inside `min_chars`). */
  intent?: string | null;
  intent_target_id?: number | null;
}

/**
 * FEAT-259: an open «передать предмет» objective whose recipient stands on this location —
 * a «Передать» chip of the composer.
 */
export interface PostDeliveryOption {
  progress_id: number;
  objective_id: number;
  quest_id: number;
  quest_title: string;
  description: string | null;
  item_id: number;
  item_name: string;
  item_image: string | null;
  held: number;
  required: number;
  /** An interrupted hand-over: the items may already be taken, a repeat only finishes it. */
  resume: boolean;
  npc_id: number;
  npc_name: string;
  /** Russian text shown as is; `null` = the chip can be selected. */
  disabled_reason: string | null;
}

export interface PostQuestOptionsResponse {
  options: PostQuestOption[];
  /** FEAT-259: always `[]` for an edited post. */
  deliveries?: PostDeliveryOption[];
}

/** FEAT-259: what became of one hand-over of a just published post (`PostResponse.hand_overs`). */
export interface HandOverResult {
  progress_id: number;
  npc_id: number;
  npc_name: string | null;
  quest_id: number;
  quest_title: string;
  item_name: string;
  quantity: number;
  status: 'received' | 'already' | 'failed';
  message: string;
}

/** FEAT-238: a peaceful amount of a skill (`resource`: hp | mana | energy | stamina). */
export interface SkillResourceAmount {
  resource: string;
  amount: number;
}

/** FEAT-238: how a skill may be aimed in a post. */
export type SkillTargeting = 'none' | 'self' | 'any';

/** FEAT-238: one skill of the «Навыки» section — `GET /locations/{id}/post-skill-options`. */
export interface PostSkillOption {
  skill_id: number;
  name: string;
  skill_image: string | null;
  skill_type: string | null;
  level: number;
  perk_names: string[];
  cost_mana: number;
  cost_energy: number;
  cooldown: number;
  /** Posts of the character left before the skill is usable again. */
  cooldown_remaining: number;
  /** «ещё 2 поста» | «не хватает маны» | «не хватает энергии» | null. */
  unavailable_reason: string | null;
  targeting: SkillTargeting;
  peaceful: { self: SkillResourceAmount[]; target: SkillResourceAmount[] };
}

/** FEAT-238: a possible target of a peaceful skill (self first). */
export interface PostSkillTarget {
  character_id: number;
  name: string;
  avatar: string | null;
  is_self: boolean;
  /** «Нельзя со своим персонажем» | «В бою» | «Без сознания» | null. */
  disabled_reason: string | null;
}

export interface PostSkillOptionsResponse {
  current_mana: number;
  current_energy: number;
  skills: PostSkillOption[];
  targets: PostSkillTarget[];
}

/** FEAT-238: a skill chosen in the composer (wire shape of `skill_uses`). */
export interface PostSkillUse {
  skill_id: number;
  target_character_id: number | null;
}

/** FEAT-249 stage 3: a letter opened in a post. */
export interface LetterMark {
  seal_name: string;
  text: string;
}

/** FEAT-238: a skill used in a post (`PostResponse.skill_marks`). */
export interface SkillMark {
  skill_id: number;
  name: string;
  image: string | null;
  level: number;
  perk_names: string[];
  target_character_id: number | null;
  target_name: string | null;
  /** REAL applied amounts (0 = already at max). */
  applied: { character_id: number; resource: string; amount: number }[];
}
