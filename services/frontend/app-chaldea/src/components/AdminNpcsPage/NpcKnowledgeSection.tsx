import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../api/errors';
import {
  fetchNpcKnowledgePreview,
  fetchNpcKnowledgeTags,
  fetchNpcKnowledgeTopics,
  updateNpcKnowledgeTags,
} from '../../api/npcKnowledge';
import {
  NPC_KNOWLEDGE_LAYER_LABELS,
  NPC_ORGANIZATIONS_MAX,
  type NpcKnowledgePreview,
  type NpcKnowledgeTags,
  type NpcKnowledgeTopic,
} from '../../types/npcKnowledge';
import { useDirtyReport } from '../Admin/ExpandableList/useDirtyReport';

/*
  FEAT-261 — «Знания» block of an NPC's «Память ИИ» tab: the resident's craft (≤ 1) and organisations
  (≤ 3) from the directory, and the preview «Что будет знать житель» — the exact text added to its prompt,
  char budgets, skipped cards / acquaintances with reasons, WIP / hidden-country notes and the quests
  that keep secrets from this resident. `npc_knowledge:read` sees, `npc_knowledge:update` saves the tags.
*/

interface NpcKnowledgeSectionProps {
  npcId: number;
  canEdit: boolean;
  /** Bumped by the parent when acquaintances change — reloads the preview */
  reloadKey?: number;
  onSecretQuests?: (quests: { id: number; title: string }[]) => void;
  onDirtyChange?: (dirty: boolean) => void;
}

const sameTags = (a: NpcKnowledgeTags, b: NpcKnowledgeTags): boolean =>
  a.craft_topic_id === b.craft_topic_id &&
  a.organization_topic_ids.length === b.organization_topic_ids.length &&
  a.organization_topic_ids.every((id) => b.organization_topic_ids.includes(id));

const EMPTY_TAGS: NpcKnowledgeTags = { craft_topic_id: null, organization_topic_ids: [] };

const NpcKnowledgeSection = ({ npcId, canEdit, reloadKey = 0, onSecretQuests, onDirtyChange }: NpcKnowledgeSectionProps) => {
  const [topics, setTopics] = useState<NpcKnowledgeTopic[]>([]);
  const [savedTags, setSavedTags] = useState<NpcKnowledgeTags>(EMPTY_TAGS);
  const [tags, setTags] = useState<NpcKnowledgeTags>(EMPTY_TAGS);
  const [tagsLoading, setTagsLoading] = useState(true);
  const [tagsError, setTagsError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [includeDrafts, setIncludeDrafts] = useState(false);
  const [preview, setPreview] = useState<NpcKnowledgePreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(true);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [showText, setShowText] = useState(false);

  const dirty = !sameTags(tags, savedTags);
  useDirtyReport(dirty, onDirtyChange);

  const loadTags = useCallback(() => {
    setTagsLoading(true);
    setTagsError(null);
    Promise.all([fetchNpcKnowledgeTopics(), fetchNpcKnowledgeTags(npcId)])
      .then(([t, tg]) => {
        setTopics(t);
        setSavedTags(tg);
        setTags(tg);
      })
      .catch((err: unknown) => setTagsError(apiErrorMessage(err, 'Не удалось загрузить ремесло и организации жителя')))
      .finally(() => setTagsLoading(false));
  }, [npcId]);

  const loadPreview = useCallback(() => {
    setPreviewLoading(true);
    setPreviewError(null);
    fetchNpcKnowledgePreview(npcId, includeDrafts)
      .then((p) => {
        setPreview(p);
        onSecretQuests?.(Array.isArray(p.secret_quests) ? p.secret_quests : []);
      })
      .catch((err: unknown) => setPreviewError(apiErrorMessage(err, 'Не удалось собрать знания жителя')))
      .finally(() => setPreviewLoading(false));
    // onSecretQuests is a state setter of the parent — stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [npcId, includeDrafts, reloadKey]);

  useEffect(() => {
    loadTags();
  }, [loadTags]);

  useEffect(() => {
    loadPreview();
  }, [loadPreview]);

  const crafts = topics.filter((t) => t.kind === 'craft');
  const organizations = topics.filter((t) => t.kind === 'organization');

  const toggleOrg = (id: number) => {
    setTags((prev) => {
      if (prev.organization_topic_ids.includes(id)) {
        return { ...prev, organization_topic_ids: prev.organization_topic_ids.filter((x) => x !== id) };
      }
      if (prev.organization_topic_ids.length >= NPC_ORGANIZATIONS_MAX) {
        toast.error(`Не больше ${NPC_ORGANIZATIONS_MAX} организаций`);
        return prev;
      }
      return { ...prev, organization_topic_ids: [...prev.organization_topic_ids, id] };
    });
  };

  const save = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const saved = await updateNpcKnowledgeTags(npcId, {
        craft_topic_id: tags.craft_topic_id,
        organization_topic_ids: tags.organization_topic_ids,
      });
      setSavedTags(saved);
      setTags(saved);
      toast.success('Ремесло и организации сохранены');
      loadPreview();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить ремесло и организации'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <div className="flex flex-col gap-1">
        <span className="gold-text text-sm font-medium uppercase tracking-[0.06em]">Знания</span>
        <p className="text-white/50 text-xs leading-relaxed">
          Житель знает одобренные памятки своего края, страны, мира, ремесла и организаций. Памятки пишутся на странице{' '}
          <Link to="/admin/npc-knowledge" className="site-link">
            «Знания жителей»
          </Link>
          .
        </p>
      </div>

      {/* Craft + organisations */}
      {tagsLoading ? (
        <span className="text-white/40 text-sm">Загрузка…</span>
      ) : tagsError ? (
        <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
          <span>{tagsError}</span>
          <button type="button" onClick={loadTags} className="site-link text-xs min-h-[32px]">
            Повторить
          </button>
        </div>
      ) : (
        <div className="flex flex-col gap-3 min-w-0">
          <label className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">Ремесло</span>
            <select
              value={tags.craft_topic_id ?? ''}
              disabled={!canEdit}
              onChange={(e) => setTags((prev) => ({ ...prev, craft_topic_id: e.target.value ? Number(e.target.value) : null }))}
              className="input-underline !text-sm w-full sm:max-w-[360px]"
            >
              <option value="" className="bg-site-dark text-white">
                Без ремесла
              </option>
              {crafts.map((t) => (
                <option key={t.id} value={t.id} className="bg-site-dark text-white">
                  {t.name}
                </option>
              ))}
            </select>
          </label>

          <div className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">
              Организации ({tags.organization_topic_ids.length} / {NPC_ORGANIZATIONS_MAX})
            </span>
            {organizations.length === 0 ? (
              <span className="text-white/40 text-sm">В справочнике пока нет организаций</span>
            ) : (
              <div className="flex flex-wrap gap-2">
                {organizations.map((t) => {
                  const active = tags.organization_topic_ids.includes(t.id);
                  return (
                    <button
                      key={t.id}
                      type="button"
                      disabled={!canEdit}
                      onClick={() => toggleOrg(t.id)}
                      className={`chip-outline rounded-full px-3 py-1.5 text-xs font-medium min-h-[32px] disabled:opacity-60 ${
                        active ? 'chip-outline-active' : ''
                      }`}
                    >
                      {t.name}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {canEdit && (
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => void save()}
                disabled={saving || !dirty}
                className="btn-blue !text-sm !px-5 !py-1.5 disabled:opacity-50"
              >
                {saving ? 'Сохранение...' : 'Сохранить'}
              </button>
              {dirty && (
                <button type="button" onClick={() => setTags(savedTags)} className="btn-line !w-auto !px-5 !text-sm">
                  Отмена
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {/* Preview */}
      <div className="flex flex-col gap-3 rounded-card border border-white/10 p-3 min-w-0">
        <div className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-4">
          <span className="text-white/80 text-sm font-medium">Что будет знать житель</span>
          <label className="flex items-center gap-2 cursor-pointer select-none sm:ml-auto">
            <input
              type="checkbox"
              checked={includeDrafts}
              onChange={(e) => setIncludeDrafts(e.target.checked)}
              className="w-4 h-4 accent-gold"
            />
            <span className="text-white/70 text-xs">С черновиками (как будет после одобрения)</span>
          </label>
        </div>

        {previewError ? (
          <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
            <span>{previewError}</span>
            <button type="button" onClick={loadPreview} className="site-link text-xs min-h-[32px]">
              Повторить
            </button>
          </div>
        ) : !preview ? (
          <span className="text-white/40 text-sm">Загрузка…</span>
        ) : (
          <div className={`flex flex-col gap-3 min-w-0 ${previewLoading ? 'opacity-60' : ''}`}>
            {preview.header && <span className="text-white/80 text-sm break-words">{preview.header}</span>}

            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-white/50">
              <span>
                Памятки: {preview.knowledge_chars} / {preview.budget} зн.
              </span>
              <span>
                Знакомые: {preview.acquaintance_chars}
                {preview.acquaintance_budget ? ` / ${preview.acquaintance_budget}` : ''} зн.
              </span>
              <span>≈ {preview.est_tokens} токенов</span>
            </div>

            {(preview.wip_region || preview.hidden_country || (preview.notes ?? []).length > 0) && (
              <div className="flex flex-col gap-1">
                {preview.wip_region && (
                  <span className="text-gold text-xs">
                    Край в работе (WORK IN PROGRESS) — его памятки не передаются, житель знает только страну.
                  </span>
                )}
                {preview.hidden_country && (
                  <span className="text-white/50 text-xs">
                    Страна скрыта от игроков на карте — жителю это не мешает знать её памятки.
                  </span>
                )}
                {(preview.notes ?? []).map((n) => (
                  <span key={n} className="text-white/50 text-xs break-words">
                    {n}
                  </span>
                ))}
              </div>
            )}

            {preview.cards.length === 0 ? (
              <span className="text-white/40 text-sm">Памяток для этого жителя нет</span>
            ) : (
              <div className="flex flex-col gap-1 min-w-0">
                {preview.cards.map((c) => (
                  <div key={c.id} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 min-w-0 text-xs">
                    <span className={c.included ? 'text-green-400' : 'text-white/30'}>{c.included ? '✓' : '—'}</span>
                    <span className={`break-words ${c.included ? 'text-white/85' : 'text-white/45'}`}>{c.title}</span>
                    <span className="text-white/35">
                      {NPC_KNOWLEDGE_LAYER_LABELS[c.layer] ?? c.layer} · {c.chars} зн.
                      {c.approved === false ? ' · черновик' : ''}
                    </span>
                    {!c.included && c.reason && <span className="text-gold/80 break-words">{c.reason}</span>}
                  </div>
                ))}
              </div>
            )}

            {preview.acquaintances.length > 0 && (
              <div className="flex flex-col gap-1 min-w-0">
                <span className="text-white/60 text-xs">Знакомые в ответе:</span>
                {preview.acquaintances.map((a) => (
                  <div key={a.counterpart_id} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 min-w-0 text-xs">
                    <span className={a.included ? 'text-green-400' : 'text-white/30'}>{a.included ? '✓' : '—'}</span>
                    <span className={`break-words ${a.included ? 'text-white/85' : 'text-white/45'}`}>{a.name}</span>
                    {a.dead && <span className="text-site-red">умер(ла)</span>}
                    {a.nearby && <span className="text-white/50">рядом</span>}
                    <span className="text-white/35">строк: {a.lines.length}</span>
                    {!a.included && a.reason && <span className="text-gold/80 break-words">{a.reason}</span>}
                  </div>
                ))}
              </div>
            )}

            {preview.secret_quests.length > 0 && (
              <div className="flex flex-col gap-1 min-w-0">
                <span className="text-white/60 text-xs">Задания, тайны которых житель знать не должен:</span>
                <span className="text-white/80 text-xs break-words">
                  {preview.secret_quests.map((q) => `«${q.title}» #${q.id}`).join(', ')}
                </span>
              </div>
            )}

            {preview.text ? (
              <div className="flex flex-col gap-2 min-w-0">
                <button
                  type="button"
                  onClick={() => setShowText((v) => !v)}
                  className="site-link text-xs self-start min-h-[28px]"
                >
                  {showText ? 'Скрыть текст' : 'Показать текст, который получит житель'}
                </button>
                {showText && (
                  <pre className="whitespace-pre-wrap break-words text-white/75 text-xs leading-relaxed rounded-card bg-white/[0.04] p-3 max-h-[420px] overflow-y-auto gold-scrollbar">
                    {preview.text}
                  </pre>
                )}
              </div>
            ) : (
              <span className="text-white/40 text-xs">В промпт жителя ничего не добавится</span>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default NpcKnowledgeSection;
