import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../api/errors';
import { deleteNpcAiMemory, fetchNpcAiMemories, updateNpcAiMemory } from '../../api/npcAi';
import { NPC_AI_MEMORY_MAX_CHARS, type NpcAiMemory } from '../../types/npcAi';
import { useAppSelector } from '../../redux/store';
import { selectPermissions } from '../../redux/slices/userSlice';
import { hasPermission } from '../../utils/permissions';
import { useDirtyReport } from '../Admin/ExpandableList/useDirtyReport';
import ConfirmDialog from '../pages/LocationPage/ConfirmDialog';
import NpcAiPinnedFacts from './NpcAiPinnedFacts';
import NpcKnowledgeSection from './NpcKnowledgeSection';

/*
  FEAT-246 — «Память ИИ» of an NPC: one note per character, written by the NPC
  itself after each AI reply («что было, долги, отношение словами»). The note
  only colours the tone of later replies. Staff with `npcs:update` can rewrite
  or erase it; `npcs:read` only reads.
*/

interface NpcAiMemoryPanelProps {
  npcId: number;
  npcName?: string;
  onDirtyChange?: (dirty: boolean) => void;
}

const formatDate = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('ru-RU');
};

const NpcAiMemoryPanel = ({ npcId, npcName, onDirtyChange }: NpcAiMemoryPanelProps) => {
  const permissions = useAppSelector(selectPermissions);
  const canEdit = hasPermission(permissions, 'npcs:update');
  // FEAT-261: craft / organisations / «what the resident will know»
  const canReadKnowledge = hasPermission(permissions, 'npc_knowledge:read');
  const canEditKnowledge = hasPermission(permissions, 'npc_knowledge:update');
  const [knowledgeDirty, setKnowledgeDirty] = useState(false);
  const [secretQuests, setSecretQuests] = useState<{ id: number; title: string }[]>([]);
  const [knowledgeReload, setKnowledgeReload] = useState(0);

  const [items, setItems] = useState<NpcAiMemory[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [deleting, setDeleting] = useState(false);

  const editedOriginal = items.find((m) => m.character_id === editingId)?.note ?? '';
  useDirtyReport((editingId !== null && draft !== editedOriginal) || knowledgeDirty, onDirtyChange);

  const load = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    fetchNpcAiMemories(npcId)
      .then((data) => setItems(Array.isArray(data) ? data : []))
      .catch((err: unknown) => setLoadError(apiErrorMessage(err, 'Не удалось загрузить память жителя')))
      .finally(() => setLoading(false));
  }, [npcId]);

  useEffect(() => {
    load();
  }, [load]);

  const startEdit = (m: NpcAiMemory) => {
    setEditingId(m.character_id);
    setDraft(m.note);
  };

  const save = async () => {
    if (editingId === null || saving) return;
    const note = draft.trim();
    if (!note) {
      toast.error('Заметка не может быть пустой — чтобы убрать её, нажмите «Стереть»');
      return;
    }
    if (note.length > NPC_AI_MEMORY_MAX_CHARS) {
      toast.error(`Не длиннее ${NPC_AI_MEMORY_MAX_CHARS} знаков`);
      return;
    }
    setSaving(true);
    try {
      const row = await updateNpcAiMemory(npcId, editingId, note);
      setItems((prev) => prev.map((m) => (m.character_id === editingId ? { ...m, ...row } : m)));
      setEditingId(null);
      toast.success('Заметка сохранена');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить заметку'));
    } finally {
      setSaving(false);
    }
  };

  const erase = async () => {
    if (confirmId === null || deleting) return;
    const id = confirmId;
    setDeleting(true);
    try {
      await deleteNpcAiMemory(npcId, id);
      setItems((prev) => prev.filter((m) => m.character_id !== id));
      if (editingId === id) setEditingId(null);
      toast.success('Заметка стёрта');
      setConfirmId(null);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось стереть заметку'));
    } finally {
      setDeleting(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div className="gray-bg p-4 sm:p-6 flex flex-col gap-4 min-w-0">
      <p className="text-white/50 text-xs leading-relaxed">
        Что житель помнит о каждом персонаже после разговоров с ним (пишет сам после каждого ИИ-ответа).
        Влияет только на тон ответов, не на механику.
      </p>

      {loadError && (
        <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
          <span>{loadError}</span>
          <button type="button" onClick={load} className="site-link text-xs min-h-[32px]">
            Повторить
          </button>
        </div>
      )}

      {!loadError && items.length === 0 && (
        <span className="text-white/40 text-sm">Житель пока никого не помнит</span>
      )}

      <div className="flex flex-col gap-3 min-w-0">
        {items.map((m) => {
          const editing = editingId === m.character_id;
          return (
            <div key={m.character_id} className="flex flex-col gap-2 min-w-0 rounded-card bg-white/[0.04] p-3">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 min-w-0">
                <span className="text-white text-sm font-medium break-words">
                  {m.character_name || `Персонаж #${m.character_id}`}
                </span>
                <span className="text-white/35 text-xs">
                  {formatDate(m.updated_at)}
                  {m.updated_by_user_id !== null ? ' · правка администрации' : ''}
                </span>
              </div>

              {editing ? (
                <>
                  <textarea
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    maxLength={NPC_AI_MEMORY_MAX_CHARS}
                    rows={6}
                    className="textarea-bordered w-full"
                  />
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      onClick={save}
                      disabled={saving}
                      className="btn-blue !text-sm !px-5 !py-1.5 disabled:opacity-50"
                    >
                      {saving ? 'Сохранение...' : 'Сохранить'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingId(null)}
                      disabled={saving}
                      className="btn-line !w-auto !px-5 !text-sm"
                    >
                      Отмена
                    </button>
                    <span
                      className={`text-xs ml-auto ${
                        draft.length > NPC_AI_MEMORY_MAX_CHARS * 0.9 ? 'text-gold' : 'text-white/40'
                      }`}
                    >
                      {draft.length} / {NPC_AI_MEMORY_MAX_CHARS}
                    </span>
                  </div>
                </>
              ) : (
                <p className="text-white/80 text-sm leading-relaxed whitespace-pre-wrap break-words">{m.note}</p>
              )}

              {canEdit && !editing && (
                <div className="flex flex-wrap gap-4">
                  <button
                    type="button"
                    onClick={() => startEdit(m)}
                    disabled={editingId !== null}
                    className="site-link text-xs min-h-[28px] disabled:opacity-40"
                  >
                    Править
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmId(m.character_id)}
                    className="text-xs min-h-[28px] text-site-red hover:text-white transition-colors duration-200"
                  >
                    Стереть
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* FEAT-252: durable lines the AI rewrite never touches */}
      <NpcAiPinnedFacts
        npcId={npcId}
        npcName={npcName}
        canEdit={canEdit}
        secretQuests={secretQuests}
        onChanged={() => setKnowledgeReload((k) => k + 1)}
      />

      {/* FEAT-261: knowledge cards by layer, craft, organisations, preview */}
      {canReadKnowledge && (
        <NpcKnowledgeSection
          npcId={npcId}
          canEdit={canEditKnowledge}
          reloadKey={knowledgeReload}
          onSecretQuests={setSecretQuests}
          onDirtyChange={setKnowledgeDirty}
        />
      )}

      {confirmId !== null && (
        <ConfirmDialog
          title="Стереть заметку?"
          message="Житель забудет всё, что было с этим персонажем. Отменить нельзя."
          confirmLabel={deleting ? 'Стираем...' : 'Стереть'}
          danger
          onConfirm={erase}
          onCancel={() => setConfirmId(null)}
        />
      )}
    </div>
  );
};

export default NpcAiMemoryPanel;
