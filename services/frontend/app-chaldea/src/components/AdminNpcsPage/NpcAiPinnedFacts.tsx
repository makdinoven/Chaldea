import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../api/errors';
import { addNpcAiPinned, deleteNpcAiPinned, fetchNpcAiPinned } from '../../api/npcAi';
import type { NpcAiPinnedFact } from '../../types/npcAi';
import { NPC_PINNED_FACT_MAX } from '../../types/quests';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';

/*
  FEAT-252 — «Закреплённые строки» of an NPC's AI memory: durable facts about a character («Теперь он мой супруг»)
  that the AI's own note rewrite never touches; they go into every reply as facts about that player. Written by a
  quest fate (per player, on each turn-in) or by hand here. `npcs:update` adds / removes; `npcs:read` only reads.
*/

interface NpcAiPinnedFactsProps {
  npcId: number;
  canEdit: boolean;
}

const NpcAiPinnedFacts = ({ npcId, canEdit }: NpcAiPinnedFactsProps) => {
  const [items, setItems] = useState<NpcAiPinnedFact[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [characterId, setCharacterId] = useState<number | null>(null);
  const [fact, setFact] = useState('');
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

  const add = async () => {
    const text = fact.trim();
    if (!characterId) {
      toast.error('Выберите персонажа');
      return;
    }
    if (!text) {
      toast.error('Введите строку');
      return;
    }
    setSaving(true);
    try {
      const row = await addNpcAiPinned(npcId, characterId, text);
      setItems((prev) => [...prev, row]);
      setFact('');
      toast.success('Строка закреплена');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось закрепить строку'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (row: NpcAiPinnedFact) => {
    if (!window.confirm(`Открепить строку «${row.fact}»?`)) return;
    setRemoving(row.id);
    try {
      await deleteNpcAiPinned(row.id);
      setItems((prev) => prev.filter((r) => r.id !== row.id));
      toast.success('Строка откреплена');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось открепить строку'));
    } finally {
      setRemoving(null);
    }
  };

  return (
    <div className="flex flex-col gap-3 min-w-0">
      <span className="gold-text text-sm font-medium uppercase tracking-[0.06em]">Закреплённые строки</span>
      <p className="text-white/50 text-xs leading-relaxed">
        Твёрдые факты о персонаже: житель их не перепишет и не забудет. Закрепляются судьбой задания (о каждом, кто
        сдал) или вручную здесь.
      </p>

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
        <div className="flex flex-col gap-2 min-w-0">
          {items.map((r) => (
            <div key={r.id} className="flex flex-col sm:flex-row sm:items-start gap-1 sm:gap-3 rounded-card bg-white/[0.04] p-3 min-w-0">
              <div className="flex flex-col gap-0.5 min-w-0 flex-1">
                <span className="text-white/90 text-sm break-words">{r.fact}</span>
                <span className="text-white/40 text-xs break-words">
                  {r.character_name || `Персонаж #${r.character_id}`} ·{' '}
                  {r.source === 'admin'
                    ? 'вручную'
                    : `${r.source === 'choice' ? 'решение в задании' : 'задание'} «${r.quest_title ?? `#${r.quest_id}`}»`}
                </span>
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
          ))}
        </div>
      )}

      {canEdit && (
        <div className="flex flex-col gap-2 rounded-card border border-white/10 p-3 min-w-0">
          <span className="text-white/50 text-xs">Персонаж</span>
          <div className="sm:max-w-[360px] min-w-0">
            <EntityPicker kind="character" value={characterId} onChange={setCharacterId} />
          </div>
          <textarea
            value={fact}
            maxLength={NPC_PINNED_FACT_MAX}
            onChange={(e) => setFact(e.target.value)}
            rows={2}
            className="textarea-bordered text-sm"
            placeholder="Например: «Теперь он мой супруг.»"
          />
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void add()}
              disabled={saving}
              className="btn-blue !text-sm !px-5 !py-1.5 disabled:opacity-50"
            >
              {saving ? 'Закрепляем…' : 'Закрепить'}
            </button>
            <span className="text-white/40 text-xs ml-auto">
              {fact.trim().length} / {NPC_PINNED_FACT_MAX}
            </span>
          </div>
        </div>
      )}
    </div>
  );
};

export default NpcAiPinnedFacts;
