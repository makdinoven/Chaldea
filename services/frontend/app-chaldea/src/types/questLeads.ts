/**
 * FEAT-249 — quest leads («Зацепки») and the NPC markers «!» / «?» (locations-service).
 * A lead never carries the quest title: `quest_id` is only the row key for pin / hide.
 */

/** «?» on an NPC: a quest of the character is handed in here — ready (gold) or still in progress (grey) */
export type NpcTurnInMark = 'ready' | 'pending';

export interface NpcMarker {
  npc_id: number;
  /** «!»: the character knows a quest of this NPC and can take it right now */
  offer: boolean;
  turn_in: NpcTurnInMark | null;
}

export interface NpcMarkersResponse {
  location_id: number;
  markers: NpcMarker[];
}

/** The one badge an NPC card shows (priority: gold «?» > «!» > grey «?») */
export type NpcBadge = 'turn_in_ready' | 'offer' | 'turn_in_pending';

export type QuestLeadView = 'active' | 'archive' | 'hidden';
export type QuestLeadKind = 'npc' | 'board' | 'place';
export type QuestLeadSource = 'seen' | 'find' | 'unlock' | 'rumour' | 'letter' | 'after_quest' | 'hint';
/** Source 7 («Нужно: задание «X»» of a locked card): where = the giver is known; unknown = «где взять — не знаю» */
export type QuestLeadHint = 'where' | 'unknown';
/** What changed in an unread record */
export type QuestLeadChangeKind = 'new' | 'knows' | 'where' | 'ready' | 'missed';
/** taken = in progress; done = completed; failed = failed for good; missed = gone before it was taken */
export type QuestLeadStatus = 'ready' | 'early' | 'taken' | 'done' | 'failed' | 'missed';

export interface QuestLeadEntry {
  quest_id: number;
  kind: QuestLeadKind;
  npc_id: number | null;
  npc_name: string | null;
  npc_avatar: string | null;
  source: QuestLeadSource | string;
  knowledge: 'heard' | 'knows';
  status: QuestLeadStatus;
  /** Source 7 only */
  hint?: QuestLeadHint | null;
  /** First-person record, gendered by the character's sex */
  text: string;
  /** «→ взялась» / «→ справилась» / «→ не вышло» / «опоздала» … */
  status_note: string | null;
  pinned: boolean;
  hidden: boolean;
  created_at: string | null;
  updated_at: string | null;
  /** Changed since the notebook was last read */
  unread?: boolean;
  change_kind?: QuestLeadChangeKind | null;
  /** «узнала, где взять», «теперь можно взяться», «опоздала» … */
  change_note?: string | null;
  /** FEAT-249 stage 3: the quest's short hint («Намёк»), never while the letter is sealed */
  gist?: string | null;
  /** FEAT-249 stage 3: the lead came by letter — sealed until a post with «Вскрыть письмо» */
  letter?: QuestLeadLetterInfo | null;
}

export interface QuestLeadLetterInfo {
  sealed: boolean;
  seal_name: string;
}

export interface QuestLeadLocation {
  location_id: number | null;
  location_name: string | null;
  unread?: number;
  entries: QuestLeadEntry[];
}

export interface QuestLeadRegion {
  region_id: number | null;
  region_name: string;
  unread?: number;
  locations: QuestLeadLocation[];
}

export interface QuestLeadCounts {
  active: number;
  archive: number;
  hidden: number;
  unread?: number;
}

export interface QuestLeadsResponse {
  character_id: number;
  view: QuestLeadView;
  counts: QuestLeadCounts;
  regions: QuestLeadRegion[];
}

export interface QuestLeadUpdateResponse {
  quest_id: number;
  pinned: boolean;
  hidden: boolean;
}

export interface QuestLeadUnreadResponse {
  character_id: number;
  unread: number;
}

export interface QuestLeadReadResponse {
  character_id: number;
  seen_at: string;
  unread: number;
}

/** The ws `quest_update` kind of the batched «В записной книжке…» notification */
export const QUEST_LEADS_WS_KIND = 'leads';
/** The profile URL of the «Зацепки» tab (bell click, links) */
export const QUEST_LEADS_URL = '/profile?tab=quests&view=leads';

export const npcBadge = (marker: NpcMarker | undefined): NpcBadge | null => {
  if (!marker) return null;
  if (marker.turn_in === 'ready') return 'turn_in_ready';
  if (marker.offer) return 'offer';
  if (marker.turn_in === 'pending') return 'turn_in_pending';
  return null;
};

/** FEAT-249 stage 3 — letters («письмо-зазывалка»). The text is never sent while the letter is sealed. */
export interface QuestLetterSummary {
  quest_id: number;
  seal_name: string;
  sealed: boolean;
  sent_at: string | null;
  opened_at: string | null;
}

export interface QuestLettersResponse {
  character_id: number;
  letters: QuestLetterSummary[];
}

export interface QuestLetterView {
  quest_id: number;
  seal_name: string;
  sender_avatar: string | null;
  sealed: boolean;
  sent_at: string | null;
  opened_at: string | null;
  /** null while sealed */
  text: string | null;
}

/** «вскрыла письмо с печатью «…»» under the post that opened a letter */
export interface LetterMark {
  seal_name: string;
  text: string;
}

/** The ws `quest_update` kind of «Вам письмо от …» */
export const QUEST_LETTER_WS_KIND = 'letter';
/** Symbols a post spends on «Вскрыть письмо» (locations-service LETTER_OPEN_SYMBOL_COST) */
export const LETTER_OPEN_SYMBOL_COST = 300;
