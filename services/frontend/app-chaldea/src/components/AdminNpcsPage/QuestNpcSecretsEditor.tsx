import type { StageForm } from './QuestStagesEditor';
import {
  NPC_SECRETS_MAX,
  type NpcSecretCandidate,
  type NpcSecretMode,
  type NpcSecretRead,
  type NpcSecretWrite,
} from '../../types/quests';

/*
  FEAT-260: «Кто не знает о задании» — what the AI must not tell an NPC about this quest. One record = one NPC:
  - «Не знает о задании»: nothing about it, until the character reaches one of the chosen stages (none = never);
  - «Не знает об этапах»: he knows the quest except the chosen stages. The giver can only be marked this way.
  NPCs and stages are chosen from what is SAVED (the server's candidates, stages with an id).
*/

export interface NpcSecretForm {
  npc_id: number;
  /** null = the NPC was deleted */
  npc_name: string | null;
  mode: NpcSecretMode;
  /** both lists are kept while switching the mode; only the one of the current mode is sent */
  learns_at_stage_ids: number[];
  hidden_stage_ids: number[];
}

export const secretsFromRead = (rows: NpcSecretRead[] | null | undefined): NpcSecretForm[] =>
  (Array.isArray(rows) ? rows : []).map((r) => ({
    npc_id: r.npc_id,
    npc_name: r.npc_name ?? null,
    mode: r.mode,
    learns_at_stage_ids: r.learns_at_stage_ids ?? [],
    hidden_stage_ids: r.hidden_stage_ids ?? [],
  }));

const npcLabel = (npc: { npc_id: number; npc_name: string | null }): string =>
  npc.npc_name ?? `Житель #${npc.npc_id} (удалён)`;

const GIVER_TEXT = 'Он выдаёт это задание, поэтому знает о нём. От него можно скрыть только отдельные этапы';

/** Russian error text or the payload; stages removed in the form are left out. */
export const secretsPayload = (
  secrets: NpcSecretForm[],
  stages: StageForm[],
  giverId: number | null,
): string | NpcSecretWrite[] => {
  const saved = new Set(stages.flatMap((s) => (s.id !== null ? [s.id] : [])));
  const out: NpcSecretWrite[] = [];
  for (const s of secrets) {
    const where = `Кто не знает о задании, ${npcLabel(s)}`;
    if (s.mode === 'quest') {
      if (s.npc_id === giverId) return `${where}: ${GIVER_TEXT}`;
      out.push({
        npc_id: s.npc_id,
        mode: 'quest',
        learns_at_stage_ids: s.learns_at_stage_ids.filter((id) => saved.has(id)),
      });
    } else {
      const hidden = s.hidden_stage_ids.filter((id) => saved.has(id));
      if (hidden.length === 0) return `${where}: выберите этапы, о которых он не знает, или уберите отметку`;
      out.push({ npc_id: s.npc_id, mode: 'stages', hidden_stage_ids: hidden });
    }
  }
  return out;
};

const MODES: { value: NpcSecretMode; label: string }[] = [
  { value: 'quest', label: 'Не знает о задании' },
  { value: 'stages', label: 'Не знает об этапах' },
];

const LABEL = 'text-white/50 text-xs';

interface QuestNpcSecretsEditorProps {
  secrets: NpcSecretForm[];
  onChange: (secrets: NpcSecretForm[]) => void;
  /** NPCs taking part in the quest, as of the last save */
  candidates: NpcSecretCandidate[];
  /** the stages of the form ([] = a stageless quest) */
  stages: StageForm[];
  /** the giver chosen in the form now (null = not an NPC quest) */
  giverId: number | null;
  /** false = a quest that was never saved */
  questSaved: boolean;
  /** 422 of the last save: row index → message */
  errors: Record<number, string>;
  generalError: string | null;
}

const QuestNpcSecretsEditor = ({
  secrets,
  onChange,
  candidates,
  stages,
  giverId,
  questSaved,
  errors,
  generalError,
}: QuestNpcSecretsEditorProps) => {
  const savedStages = stages.flatMap((s, index) => (s.id !== null ? [{ id: s.id, index, title: s.title.trim() }] : []));
  const hasNewStages = stages.some((s) => s.id === null);
  const free = candidates.filter((c) => !secrets.some((s) => s.npc_id === c.npc_id));
  // the giver may be marked only when there is a stage to hide
  const addable = free.filter((c) => c.npc_id !== giverId || savedStages.length > 0);

  const update = (index: number, patch: Partial<NpcSecretForm>) =>
    onChange(secrets.map((s, i) => (i === index ? { ...s, ...patch } : s)));

  const add = (npcId: number) => {
    const npc = addable.find((c) => c.npc_id === npcId);
    if (!npc) return;
    onChange([
      ...secrets,
      {
        npc_id: npc.npc_id,
        npc_name: npc.npc_name ?? null,
        mode: npc.npc_id === giverId ? 'stages' : 'quest',
        learns_at_stage_ids: [],
        hidden_stage_ids: [],
      },
    ]);
  };

  const renderStages = (index: number, secret: NpcSecretForm) => {
    const field = secret.mode === 'quest' ? 'learns_at_stage_ids' : 'hidden_stage_ids';
    const chosen = secret[field];
    const toggle = (id: number) =>
      update(index, { [field]: chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id] });
    return (
      <div className="flex flex-col gap-1.5 min-w-0">
        <span className={LABEL}>
          {secret.mode === 'quest' ? 'Узнаёт правду на этапах (необязательно)' : 'О каких этапах он не знает'}
        </span>
        {savedStages.length > 0 ? (
          <div className="flex flex-wrap gap-2 min-w-0">
            {savedStages.map((s) => (
              <button
                key={s.id}
                type="button"
                aria-pressed={chosen.includes(s.id)}
                onClick={() => toggle(s.id)}
                className={`chip-outline rounded-card px-3 py-1.5 min-h-[36px] max-w-full text-left text-xs font-medium break-words ${
                  chosen.includes(s.id) ? 'chip-outline-active' : ''
                }`}
              >
                {chosen.includes(s.id) ? '✓ ' : ''}
                {s.index + 1}. {s.title || 'Без названия'}
              </button>
            ))}
          </div>
        ) : (
          <span className="text-white/40 text-xs">
            {hasNewStages ? 'Этапы ещё не сохранены.' : 'У задания нет этапов.'}
          </span>
        )}
        <span className="text-white/40 text-xs leading-snug">
          {secret.mode === 'quest'
            ? 'Как только персонаж дойдёт до любого из них, житель узнает о задании всё. Ничего не выбрано — не узнает никогда.'
            : 'Он не узнает их текст, цели и решение, которое к ним привело. Остальное задание знает.'}
        </span>
      </div>
    );
  };

  return (
    <div className="flex flex-col gap-3 border-l border-gold/30 pl-3 min-w-0">
      <span className="text-white/80 text-sm font-medium">
        Кто не знает о задании {secrets.length > 0 && <span className="text-gold">({secrets.length})</span>}
      </span>
      <span className="text-white/40 text-xs leading-snug">
        Отметьте жителей, против которых направлено задание (кража, слежка, обман), чтобы они не проговорились.
        Действует только на жителей, которые отвечают с помощью ИИ: на прохождение, фишки и диалоги не влияет. Игроки
        этих отметок не видят.
      </span>

      {secrets.map((s, idx) => {
        const isGiver = s.npc_id === giverId;
        const problem = isGiver && s.mode === 'quest' ? GIVER_TEXT : errors[idx] ?? null;
        return (
          <div key={s.npc_id} className="flex flex-col gap-3 rounded-card border border-white/10 p-3 min-w-0">
            <div className="flex items-start gap-2">
              <span className="min-w-0 flex-1 text-white text-sm font-medium break-words">
                {npcLabel(s)}
                {isGiver && <span className="text-gold font-normal"> · выдаёт задание</span>}
              </span>
              <button
                type="button"
                onClick={() => onChange(secrets.filter((_, i) => i !== idx))}
                className="shrink-0 min-h-[32px] px-1 text-xs text-site-red hover:text-white transition-colors duration-200 ease-site"
              >
                Убрать
              </button>
            </div>
            {s.npc_name !== null && !candidates.some((c) => c.npc_id === s.npc_id) && (
              <span className="text-white/40 text-xs leading-snug">
                Сейчас этот житель не участвует в задании — отметка ничего не меняет.
              </span>
            )}
            <div className="flex flex-wrap gap-2">
              {MODES.map((m) => (
                <button
                  key={m.value}
                  type="button"
                  aria-pressed={s.mode === m.value}
                  disabled={isGiver && m.value === 'quest'}
                  onClick={() => update(idx, { mode: m.value })}
                  className={`chip-outline rounded-full px-3 py-1.5 min-h-[36px] text-xs font-medium disabled:opacity-40 disabled:cursor-not-allowed ${
                    s.mode === m.value ? 'chip-outline-active' : ''
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
            {isGiver && s.mode === 'stages' && <span className="text-white/40 text-xs leading-snug">{GIVER_TEXT}.</span>}
            {renderStages(idx, s)}
            {problem && (
              <span role="alert" className="text-site-red text-xs break-words">
                {problem}
              </span>
            )}
          </div>
        );
      })}

      {generalError && (
        <span role="alert" className="text-site-red text-xs break-words">
          {generalError}
        </span>
      )}

      {!questSaved ? (
        <span className="text-gold/90 text-xs leading-snug">
          Сначала сохраните задание: выбирать можно из жителей, которые в нём участвуют, и из сохранённых этапов.
        </span>
      ) : (
        <>
          {secrets.length < NPC_SECRETS_MAX && addable.length > 0 && (
            <select
              value=""
              aria-label="Добавить жителя, который не знает о задании"
              onChange={(e) => add(Number(e.target.value))}
              className="input-underline !text-sm w-full sm:max-w-[360px]"
            >
              <option value="" className="bg-site-dark text-white">
                + Добавить жителя…
              </option>
              {addable.map((c) => (
                <option key={c.npc_id} value={c.npc_id} className="bg-site-dark text-white">
                  {npcLabel({ npc_id: c.npc_id, npc_name: c.npc_name ?? null })}
                  {c.npc_id === giverId ? ' — выдаёт задание' : ''}
                </option>
              ))}
            </select>
          )}
          {addable.length === 0 && secrets.length === 0 && (
            <span className="text-white/40 text-xs leading-snug">
              Отмечать некого: в сохранённом задании участвует только тот, кто его выдаёт, или никто. Скрыть от выдавшего
              можно только этапы.
            </span>
          )}
          <span className={`text-xs leading-snug ${hasNewStages ? 'text-gold/90' : 'text-white/40'}`}>
            {hasNewStages
              ? 'Новые этапы можно будет выбрать здесь только после сохранения задания.'
              : 'Новые участники и новые этапы появятся здесь после сохранения задания.'}
          </span>
        </>
      )}
    </div>
  );
};

export default QuestNpcSecretsEditor;
