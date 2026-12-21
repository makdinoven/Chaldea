import { useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import { createNpcKnowledgeTopic, deleteNpcKnowledgeTopic, updateNpcKnowledgeTopic } from '../../../api/npcKnowledge';
import {
  NPC_KNOWLEDGE_TOPIC_KIND_LABELS,
  NPC_KNOWLEDGE_TOPIC_NAME_MAX,
  type NpcKnowledgeTopic,
  type NpcKnowledgeTopicKind,
} from '../../../types/npcKnowledge';
import ConfirmDialog from '../../pages/LocationPage/ConfirmDialog';

/*
  FEAT-261 — tab «Справочник»: crafts and organisations an NPC can be tagged with (craft ≤ 1,
  organisations ≤ 3). A topic with cards can't be deleted (409 — delete its cards first); tags cascade.
*/

const KINDS: readonly NpcKnowledgeTopicKind[] = ['craft', 'organization'];

const KIND_HINTS: Record<NpcKnowledgeTopicKind, string> = {
  craft: 'Чем житель занимается: маг, кузнец, лекарь… Ремесло — только знание, роль жителя (стражник, трактирщик) не меняет.',
  organization: 'Ордены, гильдии, церкви, к которым принадлежит житель. Это не фракции игроков.',
};

interface NpcKnowledgeTopicsTabProps {
  topics: NpcKnowledgeTopic[];
  canEdit: boolean;
  onChange: (topics: NpcKnowledgeTopic[]) => void;
}

const parseSort = (raw: string): number | null => {
  const n = Number(raw);
  return Number.isInteger(n) ? n : null;
};

const TopicRow = ({
  topic,
  canEdit,
  onSaved,
  onDelete,
}: {
  topic: NpcKnowledgeTopic;
  canEdit: boolean;
  onSaved: (t: NpcKnowledgeTopic) => void;
  onDelete: (t: NpcKnowledgeTopic) => void;
}) => {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(topic.name);
  const [sort, setSort] = useState(String(topic.sort_order));
  const [saving, setSaving] = useState(false);

  const save = async () => {
    const n = name.trim();
    const s = parseSort(sort);
    if (!n) return void toast.error('Введите название');
    if (s === null) return void toast.error('Порядок — целое число');
    setSaving(true);
    try {
      const saved = await updateNpcKnowledgeTopic(topic.id, { kind: topic.kind, name: n, sort_order: s });
      onSaved({ ...topic, ...saved });
      setEditing(false);
      toast.success('Сохранено');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить'));
    } finally {
      setSaving(false);
    }
  };

  if (editing) {
    return (
      <div className="flex flex-col sm:flex-row sm:items-center gap-2 rounded-card bg-white/[0.04] p-3 min-w-0">
        <input
          value={name}
          maxLength={NPC_KNOWLEDGE_TOPIC_NAME_MAX}
          onChange={(e) => setName(e.target.value)}
          className="input-underline !text-sm w-full sm:flex-1 min-w-0"
        />
        <input
          type="number"
          value={sort}
          onChange={(e) => setSort(e.target.value)}
          className="input-underline !text-sm w-full sm:w-[80px]"
          aria-label="Порядок"
        />
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            onClick={() => void save()}
            disabled={saving}
            className="btn-blue !text-sm !px-4 !py-1 disabled:opacity-50"
          >
            {saving ? '...' : 'Сохранить'}
          </button>
          <button
            type="button"
            onClick={() => {
              setEditing(false);
              setName(topic.name);
              setSort(String(topic.sort_order));
            }}
            className="site-link text-xs min-h-[32px]"
          >
            Отмена
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 rounded-card bg-white/[0.04] p-3 min-w-0">
      <span className="text-white/90 text-sm break-words min-w-0 sm:flex-1">{topic.name}</span>
      <span className="text-white/40 text-xs">
        порядок {topic.sort_order}
        {topic.card_count !== undefined ? ` · памяток ${topic.card_count}` : ''}
        {topic.npc_count !== undefined ? ` · жителей ${topic.npc_count}` : ''}
      </span>
      {canEdit && (
        <div className="flex gap-4">
          <button type="button" onClick={() => setEditing(true)} className="site-link text-xs min-h-[28px]">
            Править
          </button>
          <button
            type="button"
            onClick={() => onDelete(topic)}
            className="text-xs min-h-[28px] text-site-red hover:text-white transition-colors duration-200"
          >
            Удалить
          </button>
        </div>
      )}
    </div>
  );
};

const NpcKnowledgeTopicsTab = ({ topics, canEdit, onChange }: NpcKnowledgeTopicsTabProps) => {
  const [newNames, setNewNames] = useState<Record<NpcKnowledgeTopicKind, string>>({ craft: '', organization: '' });
  const [adding, setAdding] = useState<NpcKnowledgeTopicKind | null>(null);
  const [toDelete, setToDelete] = useState<NpcKnowledgeTopic | null>(null);
  const [deleting, setDeleting] = useState(false);

  const add = async (kind: NpcKnowledgeTopicKind) => {
    const name = newNames[kind].trim();
    if (!name) return void toast.error('Введите название');
    setAdding(kind);
    try {
      const sameKind = topics.filter((t) => t.kind === kind);
      const sort = sameKind.length ? Math.max(...sameKind.map((t) => t.sort_order)) + 1 : 0;
      const created = await createNpcKnowledgeTopic({ kind, name, sort_order: sort });
      onChange([...topics, created]);
      setNewNames((prev) => ({ ...prev, [kind]: '' }));
      toast.success('Добавлено');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось добавить'));
    } finally {
      setAdding(null);
    }
  };

  const remove = async () => {
    if (!toDelete || deleting) return;
    setDeleting(true);
    try {
      await deleteNpcKnowledgeTopic(toDelete.id);
      onChange(topics.filter((t) => t.id !== toDelete.id));
      toast.success('Удалено');
      setToDelete(null);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось удалить — сначала удалите его памятки'));
    } finally {
      setDeleting(false);
    }
  };

  const sorted = (kind: NpcKnowledgeTopicKind) =>
    topics
      .filter((t) => t.kind === kind)
      .sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name, 'ru'));

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 min-w-0">
      {KINDS.map((kind) => (
        <section key={kind} className="flex flex-col gap-3 min-w-0">
          <span className="gold-text text-sm font-medium uppercase tracking-[0.06em]">
            {NPC_KNOWLEDGE_TOPIC_KIND_LABELS[kind]}
          </span>
          <p className="text-white/50 text-xs leading-relaxed">{KIND_HINTS[kind]}</p>
          {sorted(kind).length === 0 ? (
            <span className="text-white/40 text-sm">Пока пусто</span>
          ) : (
            <div className="flex flex-col gap-2 min-w-0">
              {sorted(kind).map((t) => (
                <TopicRow
                  key={t.id}
                  topic={t}
                  canEdit={canEdit}
                  onSaved={(saved) => onChange(topics.map((x) => (x.id === saved.id ? saved : x)))}
                  onDelete={setToDelete}
                />
              ))}
            </div>
          )}
          {canEdit && (
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
              <input
                value={newNames[kind]}
                maxLength={NPC_KNOWLEDGE_TOPIC_NAME_MAX}
                onChange={(e) => setNewNames((prev) => ({ ...prev, [kind]: e.target.value }))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void add(kind);
                }}
                className="input-underline !text-sm w-full sm:flex-1 min-w-0"
                placeholder={kind === 'craft' ? 'Новое ремесло' : 'Новая организация'}
              />
              <button
                type="button"
                onClick={() => void add(kind)}
                disabled={adding === kind}
                className="btn-blue !text-sm !px-5 !py-1.5 self-start disabled:opacity-50"
              >
                {adding === kind ? '...' : 'Добавить'}
              </button>
            </div>
          )}
        </section>
      ))}

      {toDelete && (
        <ConfirmDialog
          title="Удалить из справочника?"
          message={`«${toDelete.name}» снимется со всех жителей. Если у него есть памятки — сначала удалите их.`}
          confirmLabel={deleting ? 'Удаляем...' : 'Удалить'}
          danger
          onConfirm={remove}
          onCancel={() => setToDelete(null)}
        />
      )}
    </div>
  );
};

export default NpcKnowledgeTopicsTab;
