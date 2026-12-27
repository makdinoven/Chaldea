// FEAT-219 — the one way the player turns a quest in (journal, NPC quest board, NPC dialogue).
// POST /locations/quests/{id}/complete {character_id, npc_id?, board_id?, reward_option_id?}
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import { WORLD_TURN_IN_MESSAGES, questWantedText } from '../../../types/quests';
import type { QuestCompleteResult } from './questModel';

export interface TurnInRequest {
  questId: number;
  characterId: number;
  /** The NPC the quest is handed in at (NPC-mode quests) */
  npcId?: number | null;
  /** FEAT-222: the board the quest is handed in at (board-mode quests) */
  boardId?: number | null;
  /** The picked reward variant (quests with reward options) */
  optionId?: number | null;
}

export const turnInQuest = async ({
  questId,
  characterId,
  npcId,
  boardId,
  optionId,
}: TurnInRequest): Promise<QuestCompleteResult> => {
  const body: Record<string, number> = { character_id: characterId };
  if (npcId != null) body.npc_id = npcId;
  if (boardId != null) body.board_id = boardId;
  if (optionId != null) body.reward_option_id = optionId;
  const res = await axios.post<QuestCompleteResult>(
    `${BASE_URL}/locations/quests/${questId}/complete`,
    body,
  );
  return res.data ?? {};
};

/**
 * Russian text of a failed turn-in. The server's own texts come as they are:
 * 409 «Сдать задание можно только у НПС «X» (локация)», 403 «Нужен пост-намерение
 * «Диалог с НПС»…», 400 «Выберите награду» / «Варианты награды изменились — выберите снова»,
 * 400 «Не хватает предметов: …», 404 «Активный квест не найден» (already turned in);
 * FEAT-220: 400 «Задание ещё не завершено: текущий этап «S»», 409 when the stage changed meanwhile.
 * FEAT-221: 409 «Время на задание вышло», 409 «Задание провалено: …», 409 «Задание уже сдано»,
 * 403 «Групповое задание сдаёт лидер отряда».
 * FEAT-222: 409 «Сдать это задание можно на доске «X» (Локация)», 403 «Вы не у этой доски» /
 * «Нужен пост-намерение «Изучить доску»…».
 */
export const turnInErrorMessage = (err: unknown): string =>
  apiErrorMessage(err, 'Не удалось сдать задание');

/**
 * FEAT-227: 409 «Вас опередили: дело уже сделано» (the world quest was turned in by someone else — the row is now
 * failed) or «Это дело сейчас сдаёт другой игрок — попробуйте через минуту». Every open quest view must re-read.
 */
export const isWorldTurnInConflict = (message: string): boolean =>
  WORLD_TURN_IN_MESSAGES.some((m) => message.includes(m));

/** The success toast (or the «part of the items did not arrive» warning). */
export const announceTurnIn = (result: QuestCompleteResult): void => {
  const pending = result.pending_rewards ?? [];
  if (pending.length > 0) {
    toast.error(
      result.message || 'Квест выполнен, но часть наград не выдана — повторите выдачу в журнале',
      { duration: 8000 },
    );
    return;
  }
  const chosen = result.chosen_option?.title;
  const base = result.message || 'Задание выполнено! Награда получена';
  const parts = [base];
  // FEAT-220: the ending reached (its bonus is already in the paid totals)
  if (result.ending?.title && !base.includes(result.ending.title)) parts.push(`Концовка: «${result.ending.title}».`);
  if (chosen) parts.push(`Выбрано: «${chosen}»`);
  // FEAT-228: the shadow grows (the hidden infamy scale — only the owner ever sees it)
  if ((result.reward_shadow ?? 0) > 0) parts.push(`Тень +${result.reward_shadow}.`);
  // FEAT-233: titles granted (character-service also sends «Вы получили новый титул» for a new one)
  for (const t of result.reward_titles ?? []) parts.push(`Титул: «${t.name || `#${t.id}`}».`);
  // FEAT-271: the ending put the character under the law (character-service also sends «Вас разыскивают…»)
  if (result.reward_wanted) parts.push(`Вас объявили в розыск: ${questWantedText(result.reward_wanted)}.`);
  // FEAT-221: a party quest — every participant got the full reward
  const party = result.party_rewards ?? [];
  if (party.length > 1) {
    const names = party.map((p) => p.name || `#${p.character_id}`).join(', ');
    parts.push(`Награду получил каждый участник отряда (${party.length}): ${names}.`);
  }
  toast.success(parts.join(' '), party.length > 1 ? { duration: 7000 } : undefined);
};
