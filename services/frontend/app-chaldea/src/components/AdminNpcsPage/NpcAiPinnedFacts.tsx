import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../api/errors';
import { addNpcAiPinned, deleteNpcAiPinned, fetchNpcAiPinned } from '../../api/npcAi';
import type { NpcAiPinnedFact, NpcAiPinnedFactCreate } from '../../types/npcAi';
import { NPC_KNOWLEDGE_SECRET_WARNING } from '../../types/npcKnowledge';
import { NPC_PINNED_FACT_MAX } from '../../types/quests';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';

/*
  FEAT-252 — «Закреплённые строки» of an NPC's AI memory: durable facts about a character («Теперь он мой супруг»)
  that the AI's own note rewrite never touches; they go into every reply as facts about that player. Written by a
  quest fate (per player, on each turn-in) or by hand here. `npcs:update` adds / removes; `npcs:read` only reads.

  FEAT-261 — the counterpart may be another resident: such a line is an acquaintance («знакомый») the resident
  knows always and may mention to any player (hence the FEAT-260 warning and the list of quests whose secrets
  this resident must not know). «Взаимно» writes the reverse line on the other resident in the same request;
  deleting removes only this resident's line. Dead acquaintances stay (the resident remembers the dead).
*/

type CounterpartKind = 'character' | 'npc';

interface NpcAiPinnedFactsProps {
  npcId: number;
  npcName?: string;
  canEdit: boolean;
  /** FEAT-261: quests that keep secrets from this resident (from the knowledge preview) */
  secretQuests?: { id: number; title: string }[];
  /** FEAT-261: an acquaintance was added / removed — the knowledge preview should reload */
  onChanged?: () => void;
}

const sourceLabel = (r: NpcAiPinnedFact): string =>
  r.source === 'admin'
    ? 'вручную'
    : `${r.source === 'choice' ? 'решение в задании' : 'задание'} «${r.quest_title ?? `#${r.quest_id}`}»`;

const Badge = ({ children, tone }: { children: string; tone: 'gold' | 'red' | 'plain' }) => (
  <span
    className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ${
      tone === 'gold' ? 'bg-gold/15 text-gold' : tone === 'red' ? 'bg-site-red/15 text-site-red' : 'bg-white/[0.08] text-white/60'
    }`}
  >
    {children}
  </span>
);

const NpcAiPinnedFacts = ({ npcId, npcName, canEdit, secretQuests = [], onChanged }: NpcAiPinnedFactsProps) => {
  const [items, setItems] = useState<NpcAiPinnedFact[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [kind, setKind] = useState<CounterpartKind>('character');
  const [characterId, setCharacterId] = useState<number | null>(null);
  const [fact, setFact] = useState('');
  const [mutual, setMutual] = useState(false);
  const [mutualFact, setMutualFact] = useState('');
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState<number | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    fetchNpcAiPinned(npcId)
      .then((data) => setItems(Array.isArray(data) ? data : []))
      .catch((err: unknown) => setError(apiErrorMessage(err, 'Не удалось загрузить закреплённые строки')))
      .finally(() => setLoading(false));
  }, [npcId]);

  useEffect(() => {
    load();
  }, [load]);

  const switchKind = (next: CounterpartKind) => {
    if (next === kind) return;
    setKind(next);
    setCharacterId(null);
    setMutual(false);
    setMutualFact('');
  };

  const add = async () => {
    const text = fact.trim();
    const reverse = mutualFact.trim();
    if (!characterId) {
      toast.error(kind === 'npc' ? 'Выберите жителя' : 'Выберите персонажа');
      return;
    }
    if (kind === 'npc' && characterId === npcId) {
      toast.error('Житель не может знать сам себя');
      return;
    }
    if (!text) {
      toast.error('Введите строку');
      return;
    }
    if (kind === 'npc' && mutual && !reverse) {
      toast.error('Введите, что второй житель знает об этом');
      return;
    }
    const body: NpcAiPinnedFactCreate = { npc_id: npcId, character_id: characterId, fact: text };
    if (kind === 'npc' && mutual) {
      body.mutual = true;
      body.mutual_fact = reverse;
    }
    setSaving(true);
    try {
      const row = await addNpcAiPinned(body);
      setItems((prev) => [...prev, { ...row, counterpart_is_npc: row.counterpart_is_npc ?? kind === 'npc' }]);
      setFact('');
      setMutualFact('');
      setMutual(false);
      toast.success(kind === 'npc' ? (body.mutual ? 'Знакомство записано обоим' : 'Знакомство записано') : 'Строка закреплена');
      if (kind === 'npc') onChanged?.();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось закрепить строку'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (row: NpcAiPinnedFact) => {
    const extra = row.counterpart_is_npc && row.mutual ? '\nСтрока у второго жителя останется — она правится в его карточке.' : '';
    if (!window.confirm(`Открепить строку «${row.fact}»?${extra}`)) return;
    setRemoving(row.id);
    try {
      await deleteNpcAiPinned(row.id);
      setItems((prev) => prev.filter((r) => r.id !== row.id));
      toast.success('Строка откреплена');
      if (row.counterpart_is_npc) onChanged?.();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось открепить строку'));
    } finally {
      setRemoving(null);
    }
  };

  const acquaintances = items.filter((r) => r.counterpart_is_npc);
  const playerLines = items.filter((r) => !r.counterpart_is_npc);

  const renderRow = (r: NpcAiPinnedFact) => (
    <div key={r.id} className="flex flex-col sm:flex-row sm:items-start gap-1 sm:gap-3 rounded-card bg-white/[0.04] p-3 min-w-0">
      <div className="flex flex-col gap-1 min-w-0 flex-1">
        <span className="text-white/90 text-sm break-words">{r.fact}</span>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0">
          <span className="text-white/40 text-xs break-words">
            {r.character_name || `${r.counterpart_is_npc ? 'Житель' : 'Персонаж'} #${r.character_id}`}
            {r.counterpart_is_npc && r.counterpart_location ? ` · обычно: ${r.counterpart_location}` : ''} ·{' '}
            {sourceLabel(r)}
          </span>
          {r.counterpart_is_npc && r.mutual && <Badge tone="gold">взаимно</Badge>}
          {r.counterpart_is_npc && r.counterpart_dead && <Badge tone="red">умер(ла)</Badge>}
        </div>
      </div>
      {canEdit && (
        <button
          type="button"
          onClick={() => void remove(r)}
          disabled={removing === r.id}
          className="self-start text-xs min-h-[28px] text-site-red hover:text-white transition-colors duration-200 disabled:opacity-50"
        >
          Открепить
        </button>
      )}
    </div>
  );

  const thisName = npcName || 'этом жителе';

  return (
    <div className="flex flex-col gap-3 min-w-0">
      <span className="gold-text text-sm font-medium uppercase tracking-[0.06em]">Закреплённые строки</span>
      <p className="text-white/50 text-xs leading-relaxed">
        Твёрдые факты: житель их не перепишет и не забудет. О персонаже игрока — закрепляются судьбой задания (о
        каждом, кто сдал) или вручную. О другом жителе — это знакомство: житель знает его всегда и говорит о нём с любым
        скитальцем. Погибших знакомых житель помнит как погибших.
      </p>

      {secretQuests.length > 0 && (
        <div className="flex flex-col gap-1 rounded-card bg-white/[0.04] p-3 min-w-0">
          <span className="text-white/60 text-xs">Задания, тайны которых этот житель знать не должен:</span>
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {secretQuests.map((q) => (
              <span key={q.id} className="text-white/80 text-xs break-words">
                «{q.title}» <span className="text-white/35">#{q.id}</span>
              </span>
            ))}
          </div>
        </div>
      )}

      {loading ? (
        <span className="text-white/40 text-sm">Загрузка…</span>
      ) : error ? (
        <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
          <span>{error}</span>
          <button type="button" onClick={load} className="site-link text-xs min-h-[32px]">
            Повторить
          </button>
        </div>
      ) : items.length === 0 ? (
        <span className="text-white/40 text-sm">Закреплённых строк нет</span>
      ) : (
        <div className="flex flex-col gap-4 min-w-0">
          {acquaintances.length > 0 && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-white/70 text-xs font-medium uppercase tracking-[0.06em]">
                Знакомые (видят все) · {acquaintances.length}
              </span>
              {acquaintances.map(renderRow)}
            </div>
          )}
          {playerLines.length > 0 && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-white/70 text-xs font-medium uppercase tracking-[0.06em]">
                О персонажах игроков · {playerLines.length}
              </span>
              {playerLines.map(renderRow)}
            </div>
          )}
        </div>
      )}

      {canEdit && (
        <div className="flex flex-col gap-2 rounded-card border border-white/10 p-3 min-w-0">
          <span className="text-white/50 text-xs">О ком</span>
          <div className="flex flex-wrap gap-2">
            {(['character', 'npc'] as const).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => switchKind(k)}
                className={`chip-outline rounded-full px-4 py-1.5 text-xs font-medium min-h-[32px] ${
                  kind === k ? 'chip-outline-active' : ''
                }`}
              >
                {k === 'character' ? 'Персонаж игрока' : 'Житель'}
              </button>
            ))}
          </div>
          <div className="sm:max-w-[360px] min-w-0">
            <EntityPicker kind={kind} value={characterId} onChange={setCharacterId} />
          </div>

          {kind === 'npc' && <p className="field-hint">{NPC_KNOWLEDGE_SECRET_WARNING}</p>}

          <textarea
            value={fact}
            maxLength={NPC_PINNED_FACT_MAX}
            onChange={(e) => setFact(e.target.value)}
            rows={2}
            className="textarea-bordered text-sm"
            placeholder={
              kind === 'npc' ? 'Например: «Мой брат, держит кузню у ворот; мы не разговариваем.»' : 'Например: «Теперь он мой супруг.»'
            }
          />
          <span className="text-white/40 text-xs self-end">
            {fact.trim().length} / {NPC_PINNED_FACT_MAX}
          </span>

          {kind === 'npc' && (
            <>
              <label className="flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={mutual}
                  onChange={(e) => setMutual(e.target.checked)}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">Взаимно — второй житель тоже знает этого</span>
              </label>
              {mutual && (
                <>
                  <span className="text-white/50 text-xs">Что он знает о {thisName}</span>
                  <textarea
                    value={mutualFact}
                    maxLength={NPC_PINNED_FACT_MAX}
                    onChange={(e) => setMutualFact(e.target.value)}
                    rows={2}
                    className="textarea-bordered text-sm"
                  />
                  <span className="text-white/40 text-xs self-end">
                    {mutualFact.trim().length} / {NPC_PINNED_FACT_MAX}
                  </span>
                </>
              )}
              <span className="text-white/35 text-xs">
                Каждая сторона правится в карточке своего жителя: открепление здесь убирает только эту строку.
              </span>
            </>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void add()}
              disabled={saving}
              className="btn-blue !text-sm !px-5 !py-1.5 disabled:opacity-50"
            >
              {saving ? 'Закрепляем…' : 'Закрепить'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default NpcAiPinnedFacts;
