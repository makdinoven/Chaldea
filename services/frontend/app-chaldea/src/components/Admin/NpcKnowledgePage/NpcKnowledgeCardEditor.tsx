import { useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import type { GeoOption } from '../../../api/adminGeo';
import {
  approveNpcKnowledgeCard,
  createNpcKnowledgeCard,
  deleteNpcKnowledgeCard,
  updateNpcKnowledgeCard,
} from '../../../api/npcKnowledge';
import {
  NPC_KNOWLEDGE_CARD_MAX,
  NPC_KNOWLEDGE_LAYERS,
  NPC_KNOWLEDGE_LAYER_LABELS,
  NPC_KNOWLEDGE_SECRET_WARNING,
  NPC_KNOWLEDGE_TITLE_MAX,
  type NpcKnowledgeCard,
  type NpcKnowledgeCardIn,
  type NpcKnowledgeLayer,
  type NpcKnowledgeTopic,
} from '../../../types/npcKnowledge';
import { formatServerDateTime } from '../../../utils/serverDate';
import { useDirtyReport } from '../ExpandableList/useDirtyReport';
import ConfirmDialog from '../../pages/LocationPage/ConfirmDialog';
import NpcKnowledgeTargetPicker from './NpcKnowledgeTargetPicker';

/*
  FEAT-261 — editor of one knowledge card. Any change of text or target sends an approved card back
  to draft (the server does it; the form warns). «Одобрить» is shown only with `npc_knowledge:approve`
  (Admin only, owner decision 2026-12-22); everyone else writes drafts.
*/

interface NpcKnowledgeCardEditorProps {
  /** null = a new card */
  card: NpcKnowledgeCard | null;
  countries: GeoOption[];
  topics: NpcKnowledgeTopic[];
  canEdit: boolean;
  canApprove: boolean;
  onSaved: (card: NpcKnowledgeCard, created: boolean) => void;
  onDeleted: (id: number) => void;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}

interface Form {
  layer: NpcKnowledgeLayer;
  targetId: number | null;
  title: string;
  text: string;
  sourceNote: string;
  sortOrder: string;
}

const toForm = (card: NpcKnowledgeCard | null): Form => ({
  layer: card?.layer ?? 'region',
  targetId: card ? (card.layer === 'world' ? 0 : card.target_id) : null,
  title: card?.title ?? '',
  text: card?.text ?? '',
  sourceNote: card?.source_note ?? '',
  sortOrder: String(card?.sort_order ?? 0),
});

const sameForm = (a: Form, b: Form): boolean =>
  a.layer === b.layer &&
  a.targetId === b.targetId &&
  a.title === b.title &&
  a.text === b.text &&
  a.sourceNote === b.sourceNote &&
  a.sortOrder === b.sortOrder;

const NpcKnowledgeCardEditor = ({
  card,
  countries,
  topics,
  canEdit,
  canApprove,
  onSaved,
  onDeleted,
  onCancel,
  onDirtyChange,
}: NpcKnowledgeCardEditorProps) => {
  const [initial, setInitial] = useState<Form>(() => toForm(card));
  const [form, setForm] = useState<Form>(initial);
  const [saving, setSaving] = useState(false);
  const [approving, setApproving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const dirty = !sameForm(form, initial);
  useDirtyReport(dirty, onDirtyChange);

  const patch = (p: Partial<Form>) => setForm((f) => ({ ...f, ...p }));
  const textChars = form.text.trim().length;
  const resetsApproval =
    !!card?.approved &&
    (form.text.trim() !== card.text || form.layer !== card.layer || (form.targetId ?? 0) !== card.target_id);

  const save = async () => {
    if (saving) return;
    const title = form.title.trim();
    const text = form.text.trim();
    const sort = Number(form.sortOrder);
    if (!title) return void toast.error('Введите название памятки');
    if (!text) return void toast.error('Введите текст памятки');
    if (text.length > NPC_KNOWLEDGE_CARD_MAX) return void toast.error(`Текст не длиннее ${NPC_KNOWLEDGE_CARD_MAX} знаков`);
    if (form.layer !== 'world' && !form.targetId) return void toast.error('Выберите, о чём памятка');
    if (!Number.isInteger(sort)) return void toast.error('Порядок — целое число');
    const body: NpcKnowledgeCardIn = {
      layer: form.layer,
      target_id: form.layer === 'world' ? 0 : form.targetId ?? 0,
      title,
      text,
      source_note: form.sourceNote.trim() || null,
      sort_order: sort,
    };
    setSaving(true);
    try {
      const saved = card ? await updateNpcKnowledgeCard(card.id, body) : await createNpcKnowledgeCard(body);
      const next = toForm(saved);
      setInitial(next);
      setForm(next);
      onSaved(saved, !card);
      toast.success(card ? 'Памятка сохранена' : 'Памятка создана — это черновик');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить памятку'));
    } finally {
      setSaving(false);
    }
  };

  const toggleApprove = async () => {
    if (!card || approving) return;
    if (dirty) return void toast.error('Сначала сохраните изменения');
    setApproving(true);
    try {
      const saved = await approveNpcKnowledgeCard(card.id, !card.approved);
      onSaved(saved, false);
      toast.success(saved.approved ? 'Памятка одобрена — жители её знают' : 'Одобрение снято');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось изменить одобрение'));
    } finally {
      setApproving(false);
    }
  };

  const remove = async () => {
    if (!card || deleting) return;
    setDeleting(true);
    try {
      await deleteNpcKnowledgeCard(card.id);
      toast.success('Памятка удалена');
      setConfirmDelete(false);
      onDeleted(card.id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось удалить памятку'));
    } finally {
      setDeleting(false);
    }
  };

  const disabled = !canEdit || saving;

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <p className="field-hint">{NPC_KNOWLEDGE_SECRET_WARNING}</p>

      {card?.target_missing && (
        <div className="rounded-card border border-site-red/40 bg-site-red/10 px-4 py-3 text-sm text-white/85">
          Цель памятки удалена — жители её не получают. Выберите новую цель или удалите памятку.
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 min-w-0">
        <label className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">Слой</span>
          <select
            value={form.layer}
            disabled={disabled}
            onChange={(e) => {
              const layer = e.target.value as NpcKnowledgeLayer;
              patch({ layer, targetId: layer === 'world' ? 0 : null });
            }}
            className="input-underline !text-sm w-full"
          >
            {NPC_KNOWLEDGE_LAYERS.map((l) => (
              <option key={l} value={l} className="bg-site-dark text-white">
                {NPC_KNOWLEDGE_LAYER_LABELS[l]}
              </option>
            ))}
          </select>
        </label>
        <div className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">О чём</span>
          {disabled ? (
            <span className="text-white/80 text-sm break-words">
              {form.layer === 'world' ? 'Весь мир' : card?.target_name ?? `#${form.targetId ?? '—'}`}
            </span>
          ) : (
            <NpcKnowledgeTargetPicker
              layer={form.layer}
              value={form.targetId}
              onChange={(id) => patch({ targetId: id })}
              countries={countries}
              topics={topics}
            />
          )}
        </div>
      </div>

      <label className="flex flex-col gap-1 min-w-0">
        <span className="text-white/50 text-xs">Название (видит только администрация, жителю не передаётся)</span>
        <input
          value={form.title}
          maxLength={NPC_KNOWLEDGE_TITLE_MAX}
          disabled={disabled}
          onChange={(e) => patch({ title: e.target.value })}
          className="input-underline !text-sm w-full"
          placeholder="Например: «Устройство Сената»"
        />
      </label>

      <label className="flex flex-col gap-1 min-w-0">
        <span className="text-white/50 text-xs">Текст — что житель знает</span>
        <textarea
          value={form.text}
          maxLength={NPC_KNOWLEDGE_CARD_MAX}
          disabled={disabled}
          onChange={(e) => patch({ text: e.target.value })}
          rows={7}
          className="textarea-bordered text-sm w-full"
        />
        <span
          className={`text-xs self-end ${textChars > NPC_KNOWLEDGE_CARD_MAX * 0.9 ? 'text-gold' : 'text-white/40'}`}
        >
          {textChars} / {NPC_KNOWLEDGE_CARD_MAX}
        </span>
      </label>

      <div className="grid grid-cols-1 sm:grid-cols-[minmax(0,1fr)_140px] gap-4 min-w-0">
        <label className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">Источник (статья Архива и т.п., только для администрации)</span>
          <textarea
            value={form.sourceNote}
            disabled={disabled}
            onChange={(e) => patch({ sourceNote: e.target.value })}
            rows={2}
            className="textarea-bordered text-sm w-full"
          />
        </label>
        <label className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">Порядок в слое</span>
          <input
            type="number"
            value={form.sortOrder}
            disabled={disabled}
            onChange={(e) => patch({ sortOrder: e.target.value })}
            className="input-underline !text-sm w-full"
          />
        </label>
      </div>

      {card && (
        <span className="text-white/35 text-xs">
          {card.approved
            ? `Одобрено${card.approved_at ? ` ${formatServerDateTime(card.approved_at)}` : ''}`
            : 'Черновик — жители его не знают'}
          {card.updated_at ? ` · изменено ${formatServerDateTime(card.updated_at)}` : ''}
        </span>
      )}

      {resetsApproval && (
        <span className="text-gold text-xs">После сохранения памятка снова станет черновиком и потребует одобрения.</span>
      )}

      <div className="flex flex-wrap items-center gap-3">
        {canEdit && (
          <button
            type="button"
            onClick={() => void save()}
            disabled={saving || (!!card && !dirty)}
            className="btn-blue !text-sm !px-5 !py-1.5 disabled:opacity-50"
          >
            {saving ? 'Сохранение...' : card ? 'Сохранить' : 'Создать'}
          </button>
        )}
        <button type="button" onClick={onCancel} className="btn-line !w-auto !px-5 !text-sm">
          {card ? 'Свернуть' : 'Отмена'}
        </button>
        {card && canApprove && (
          <button
            type="button"
            onClick={() => void toggleApprove()}
            disabled={approving || card.target_missing}
            className={`chip-outline rounded-full px-4 py-1.5 text-xs font-medium min-h-[32px] disabled:opacity-50 ${
              card.approved ? 'chip-outline-active' : ''
            }`}
          >
            {approving ? '...' : card.approved ? 'Одобрено ✓ — снять' : 'Одобрить'}
          </button>
        )}
        {card && canEdit && (
          <button
            type="button"
            onClick={() => setConfirmDelete(true)}
            className="sm:ml-auto text-xs min-h-[32px] text-site-red hover:text-white transition-colors duration-200"
          >
            Удалить
          </button>
        )}
      </div>

      {confirmDelete && (
        <ConfirmDialog
          title="Удалить памятку?"
          message={`«${card?.title ?? ''}» пропадёт у всех жителей. Отменить нельзя.`}
          confirmLabel={deleting ? 'Удаляем...' : 'Удалить'}
          danger
          onConfirm={remove}
          onCancel={() => setConfirmDelete(false)}
        />
      )}
    </div>
  );
};

export default NpcKnowledgeCardEditor;
