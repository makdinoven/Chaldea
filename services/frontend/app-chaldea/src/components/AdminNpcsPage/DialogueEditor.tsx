import { useEffect, useState, useCallback } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../api/api';
import { getCurrencyForms } from '../../utils/currency';
import { useDirtyReport, useOpenSnapshotDirty } from '../Admin/ExpandableList/useDirtyReport';
import { apiErrorMessage } from '../../api/errors';
import DialogueActionDataEditor, { actionDataProblem, normalizeActionData } from './DialogueActionDataEditor';
import { adminSaveErrorMessage, describeNestedLoc, validationEntries } from './validationErrors';
import DialogueOptionLogicEditor, {
  EMPTY_OPTION_LOGIC,
  invalidateQuestStagesCache,
  optionLogicFromRead,
  optionLogicPayload,
  optionLogicProblem,
  type OptionLogic,
} from './DialogueOptionLogicEditor';
import type { DialogueCondition, DialogueQuestEffect } from '../../types/quests';

/* ── Types ── */

interface DialogueOptionForm {
  text: string;
  next_node_index: number | null; // index in nodes array
  /** FEAT-220: conditions, show-locked, branch effect */
  logic: OptionLogic;
  /** legacy unused `condition` of the option — sent back unchanged (round-trip) */
  condition: Record<string, unknown> | null;
}

interface DialogueNodeForm {
  /** FEAT-218: id of the saved node — sent back so the server keeps its claim key (once-per-character gifts) */
  id: number | null;
  npc_text: string;
  is_root: boolean;
  action_type: string;
  action_data: Record<string, unknown> | null;
  options: DialogueOptionForm[];
}

interface QuestOption {
  id: number;
  title: string;
}

interface DialogueTreeSummary {
  id: number;
  title: string;
  npc_id: number;
  nodes_count: number;
  /** FEAT-234: an NPC has at most one active tree (the server refuses a second one with 409) */
  is_active?: boolean;
}

interface ApiDialogueOption {
  id: number;
  text: string;
  next_node_id: number | null;
  condition?: Record<string, unknown> | null;
  /** FEAT-220 */
  conditions?: DialogueCondition[] | null;
  show_locked?: boolean;
  quest_effect?: DialogueQuestEffect | null;
}

interface ApiDialogueNode {
  id: number;
  npc_text: string;
  is_root: boolean;
  is_end?: boolean;
  action_type: string | null;
  action_data?: Record<string, unknown> | null;
  options: ApiDialogueOption[];
}

interface ApiDialogueTree {
  id: number;
  title: string;
  npc_id: number;
  is_active?: boolean;
  nodes: ApiDialogueNode[];
  /** FEAT-220: dangling quest / stage / item references of option conditions and branches */
  warnings?: string[];
}

/** FEAT-220: «Узел 2, ответ 1, условие 3» / «…, ветка» for a 422 location. */
const describeDialogueLoc = (loc: (string | number)[]): string | null => {
  const base = describeNestedLoc(['nodes', 'Узел'], ['options', 'ответ'], ['conditions', 'условие'])(loc);
  return base && loc.includes('quest_effect') ? `${base}, ветка` : base;
};

/** key of an option in the inline-error map */
const optionKey = (nodeIndex: number, optionIndex: number) => `${nodeIndex}:${optionIndex}`;

interface DialogueEditorProps {
  npcId: number;
  npcName: string;
  onClose?: () => void;
  /** FEAT-208: rendered inside the NPC panel — no own title / back link */
  embedded?: boolean;
  /** FEAT-208: reports an open tree editor with unsaved changes */
  onDirtyChange?: (dirty: boolean) => void;
}

const ACTION_TYPES = [
  { value: '', label: 'Нет действия' },
  { value: 'open_shop', label: 'Открыть магазин' },
  { value: 'give_quest', label: 'Выдать задание' },
  { value: 'heal', label: 'Исцелить' },
  { value: 'teleport', label: 'Телепортировать' },
  { value: 'give_item', label: 'Выдать предмет' },
  { value: 'give_gold', get label() { return `Выдать ${getCurrencyForms().name.toLowerCase()}`; } },
  { value: 'give_xp', label: 'Выдать опыт' },
  { value: 'start_battle', label: 'Начать бой' },
  { value: 'train_skill', label: 'Обучить навыку' },
];

/* ── Helper: convert API tree to form state ── */
const apiTreeToForm = (tree: ApiDialogueTree): { title: string; nodes: DialogueNodeForm[] } => {
  const nodeIdToIndex = new Map<number, number>();
  tree.nodes.forEach((node, idx) => nodeIdToIndex.set(node.id, idx));

  const nodes: DialogueNodeForm[] = tree.nodes.map((node) => ({
    id: node.id,
    npc_text: node.npc_text,
    is_root: node.is_root,
    action_type: node.action_type || '',
    action_data: node.action_data || null,
    options: node.options.map((opt) => ({
      text: opt.text,
      next_node_index: opt.next_node_id !== null ? (nodeIdToIndex.get(opt.next_node_id) ?? null) : null,
      logic: optionLogicFromRead(opt),
      condition: opt.condition ?? null,
    })),
  }));

  return { title: tree.title, nodes };
};

/* ── Component ── */

const DialogueEditor = ({ npcId, npcName, onClose, embedded = false, onDirtyChange }: DialogueEditorProps) => {
  const [trees, setTrees] = useState<DialogueTreeSummary[]>([]);
  const [loadingTrees, setLoadingTrees] = useState(true);

  // Editor state
  const [editingTreeId, setEditingTreeId] = useState<number | null>(null);
  const [title, setTitle] = useState('');
  const [nodes, setNodes] = useState<DialogueNodeForm[]>([]);
  const [editorOpen, setEditorOpen] = useState(false);
  const [openSeq, setOpenSeq] = useState(0);
  const [saving, setSaving] = useState(false);
  const [npcQuests, setNpcQuests] = useState<QuestOption[]>([]);
  const [npcQuestsError, setNpcQuestsError] = useState<string | null>(null);
  /** FEAT-220: warnings of the open tree + inline 422 messages per option */
  const [treeWarnings, setTreeWarnings] = useState<string[]>([]);
  const [optionErrors, setOptionErrors] = useState<Record<string, string>>({});
  /** FEAT-234: the tree is shown to players; only one active tree per NPC */
  const [isActive, setIsActive] = useState(true);
  /** FEAT-234: the last save refusal (e.g. «уже есть активное дерево»), shown above the buttons */
  const [saveError, setSaveError] = useState<string | null>(null);

  useDirtyReport(useOpenSnapshotDirty(editorOpen, { title, nodes }, openSeq), onDirtyChange);

  const fetchTrees = useCallback(async () => {
    setLoadingTrees(true);
    try {
      const res = await axios.get<DialogueTreeSummary[]>(
        `${BASE_URL}/locations/admin/dialogues`,
        { params: { npc_id: npcId } },
      );
      setTrees(res.data);
    } catch {
      toast.error('Не удалось загрузить деревья диалогов');
    } finally {
      setLoadingTrees(false);
    }
  }, [npcId]);

  useEffect(() => {
    fetchTrees();
  }, [fetchTrees]);

  // Fetch NPC quests for the quest picker
  useEffect(() => {
    const fetchQuests = async () => {
      try {
        const res = await axios.get(`${BASE_URL}/locations/admin/quests`, {
          params: { npc_id: npcId },
        });
        const items = Array.isArray(res.data) ? res.data : (res.data.items ?? []);
        setNpcQuests(items.map((q: { id: number; title: string }) => ({ id: q.id, title: q.title })));
        setNpcQuestsError(null);
      } catch (e) {
        setNpcQuestsError(apiErrorMessage(e, 'Не удалось загрузить квесты НПС'));
      }
    };
    fetchQuests();
  }, [npcId]);

  const openNewTree = () => {
    invalidateQuestStagesCache();
    setTreeWarnings([]);
    setOptionErrors({});
    setEditingTreeId(null);
    setTitle('');
    setSaveError(null);
    setIsActive(!trees.some((t) => t.is_active)); // FEAT-234: a second tree starts switched off
    setNodes([
      {
        id: null,
        npc_text: '',
        is_root: true,
        action_type: '',
        action_data: null,
        options: [],
      },
    ]);
    setEditorOpen(true);
    setOpenSeq((n) => n + 1);
  };

  const openEditTree = async (treeId: number) => {
    try {
      const res = await axios.get<ApiDialogueTree>(`${BASE_URL}/locations/admin/dialogues/${treeId}`);
      const { title: t, nodes: n } = apiTreeToForm(res.data);
      invalidateQuestStagesCache();
      setTreeWarnings(Array.isArray(res.data.warnings) ? res.data.warnings : []);
      setOptionErrors({});
      setEditingTreeId(treeId);
      setTitle(t);
      setSaveError(null);
      setIsActive(res.data.is_active !== false);
      setNodes(n);
      setEditorOpen(true);
      setOpenSeq((n) => n + 1);
    } catch {
      toast.error('Не удалось загрузить дерево диалога');
    }
  };

  const handleDeleteTree = async (treeId: number) => {
    if (!window.confirm('Удалить дерево диалога? Это действие нельзя отменить.')) return;
    try {
      await axios.delete(`${BASE_URL}/locations/admin/dialogues/${treeId}`);
      toast.success('Дерево диалога удалено');
      setTrees((prev) => prev.filter((t) => t.id !== treeId));
      if (editingTreeId === treeId) {
        setEditorOpen(false);
        setEditingTreeId(null);
      }
    } catch {
      toast.error('Не удалось удалить дерево диалога');
    }
  };

  /* ── Node manipulation ── */

  const addNode = () => {
    setNodes((prev) => [
      ...prev,
      {
        id: null,
        npc_text: '',
        is_root: false,
        action_type: '',
        action_data: null,
        options: [],
      },
    ]);
  };

  const removeNode = (nodeIndex: number) => {
    setNodes((prev) => {
      const updated = prev.filter((_, i) => i !== nodeIndex);
      // Fix references in options
      return updated.map((node) => ({
        ...node,
        options: node.options
          .map((opt) => {
            if (opt.next_node_index === null) return opt;
            if (opt.next_node_index === nodeIndex) return { ...opt, next_node_index: null };
            if (opt.next_node_index > nodeIndex) return { ...opt, next_node_index: opt.next_node_index - 1 };
            return opt;
          }),
      }));
    });
  };

  const updateNode = (nodeIndex: number, field: keyof DialogueNodeForm, value: string | boolean | Record<string, unknown> | null) => {
    setNodes((prev) =>
      prev.map((node, i) => {
        if (i !== nodeIndex) {
          if (field === 'is_root' && value === true) {
            return { ...node, is_root: false };
          }
          return node;
        }
        const updated = { ...node, [field]: value };
        // Reset action_data when action_type changes
        if (field === 'action_type') {
          updated.action_data = null;
        }
        return updated;
      }),
    );
  };

  const addOption = (nodeIndex: number) => {
    setNodes((prev) =>
      prev.map((node, i) =>
        i === nodeIndex
          ? {
              ...node,
              options: [...node.options, { text: '', next_node_index: null, logic: EMPTY_OPTION_LOGIC, condition: null }],
            }
          : node,
      ),
    );
  };

  const removeOption = (nodeIndex: number, optionIndex: number) => {
    setNodes((prev) =>
      prev.map((node, i) =>
        i === nodeIndex
          ? { ...node, options: node.options.filter((_, oi) => oi !== optionIndex) }
          : node,
      ),
    );
  };

  const updateOption = (
    nodeIndex: number,
    optionIndex: number,
    field: keyof DialogueOptionForm,
    value: string | number | null | OptionLogic,
  ) => {
    setNodes((prev) =>
      prev.map((node, i) =>
        i === nodeIndex
          ? {
              ...node,
              options: node.options.map((opt, oi) =>
                oi === optionIndex ? { ...opt, [field]: value } : opt,
              ),
            }
          : node,
      ),
    );
  };

  /* ── Save ── */

  const handleSave = async () => {
    if (!title.trim()) {
      toast.error('Название дерева обязательно');
      return;
    }
    if (nodes.length === 0) {
      toast.error('Добавьте хотя бы один узел');
      return;
    }
    if (!nodes.some((n) => n.is_root)) {
      toast.error('Отметьте один узел как корневой');
      return;
    }
    for (let i = 0; i < nodes.length; i += 1) {
      const problem = nodes[i].action_type ? actionDataProblem(nodes[i].action_type, nodes[i].action_data) : null;
      if (problem) {
        toast.error(`Узел ${i + 1}: ${problem}`);
        return;
      }
      // FEAT-220: conditions / branch of every option
      for (let j = 0; j < nodes[i].options.length; j += 1) {
        const logicProblem = optionLogicProblem(nodes[i].options[j].logic);
        if (logicProblem) {
          toast.error(`Узел ${i + 1}, ответ ${j + 1}: ${logicProblem}`);
          setOptionErrors({ [optionKey(i, j)]: logicProblem });
          return;
        }
      }
    }

    const payload = {
      title: title.trim(),
      npc_id: npcId,
      is_active: isActive, // FEAT-234
      nodes: nodes.map((node) => ({
        // a node without id is new; ids of this tree's nodes keep their claim key on the server
        ...(node.id ? { id: node.id } : {}),
        npc_text: node.npc_text,
        is_root: node.is_root,
        action_type: node.action_type || null,
        action_data: node.action_type ? normalizeActionData(node.action_type, node.action_data) : null,
        options: node.options.map((opt) => ({
          text: opt.text,
          next_node_index: opt.next_node_index,
          ...(opt.condition ? { condition: opt.condition } : {}),
          ...optionLogicPayload(opt.logic),
        })),
      })),
    };

    setSaving(true);
    setOptionErrors({});
    setSaveError(null);
    try {
      const res = editingTreeId
        ? await axios.put<{ warnings?: string[] }>(`${BASE_URL}/locations/admin/dialogues/${editingTreeId}`, payload)
        : await axios.post<{ warnings?: string[] }>(`${BASE_URL}/locations/admin/dialogues`, payload);
      toast.success(editingTreeId ? 'Дерево диалога обновлено' : 'Дерево диалога создано');
      const savedWarnings = Array.isArray(res.data?.warnings) ? res.data.warnings : [];
      if (savedWarnings.length) toast(`Внимание: ${savedWarnings.join('; ')}`, { duration: 8000 });
      setEditorOpen(false);
      setEditingTreeId(null);
      fetchTrees();
    } catch (err) {
      const message = adminSaveErrorMessage(err, 'Не удалось сохранить дерево диалога', describeDialogueLoc);
      toast.error(message);
      setSaveError(message); // FEAT-234: stays visible next to the save button
      // FEAT-220: also on the option the error is about
      const inline: Record<string, string> = {};
      for (const { loc, msg } of validationEntries(err)) {
        const n = loc[loc.indexOf('nodes') + 1];
        const o = loc[loc.indexOf('options') + 1];
        if (loc.includes('nodes') && loc.includes('options') && typeof n === 'number' && typeof o === 'number') {
          const where = describeNestedLoc(['conditions', 'Условие'])(loc) ?? (loc.includes('quest_effect') ? 'Действие с заданием' : null);
          inline[optionKey(n, o)] = inline[optionKey(n, o)] ?? (where ? `${where}: ${msg}` : msg);
        }
      }
      setOptionErrors(inline);
    } finally {
      setSaving(false);
    }
  };

  /* ── Render ── */

  // FEAT-234: another active tree of this NPC (a second active one is refused by the server)
  // (the oldest one — the same tree the server names in its 409 and shows to players)
  const otherActiveTree =
    trees.filter((t) => t.is_active && t.id !== editingTreeId).sort((a, b) => a.id - b.id)[0] ?? null;

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
        {!embedded && (
          <>
            <button
              onClick={onClose}
              className="text-white/50 hover:text-white transition-colors flex items-center gap-1 text-sm"
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M15 19l-7-7 7-7" />
              </svg>
              Назад к НПС
            </button>
            <h2 className="gold-text text-xl sm:text-2xl font-medium uppercase tracking-[0.06em]">
              Диалоги: {npcName}
            </h2>
          </>
        )}
        <button className="btn-blue !text-sm !px-5 !py-2 sm:ml-auto" onClick={openNewTree}>
          Создать дерево
        </button>
      </div>

      {/* Trees list */}
      {!editorOpen && (
        <div className="gray-bg p-4 sm:p-6">
          {loadingTrees ? (
            <div className="flex items-center justify-center py-8">
              <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
            </div>
          ) : trees.length === 0 ? (
            <p className="text-center text-white/50 text-sm py-6">Деревья диалогов не найдены</p>
          ) : (
            <div className="flex flex-col gap-3">
              {trees.map((tree) => (
                <div
                  key={tree.id}
                  className="flex flex-col sm:flex-row items-start sm:items-center gap-3 bg-white/[0.03] rounded-card p-4"
                >
                  <div className="flex flex-col gap-1 min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="text-white text-sm font-medium break-words">{tree.title}</span>
                      {/* FEAT-234: which tree the players see */}
                      {tree.is_active === false ? (
                        <span className="text-[11px] uppercase tracking-[0.06em] text-white/40 border border-white/15 rounded-full px-2 py-0.5">
                          Выключено
                        </span>
                      ) : (
                        <span className="text-[11px] uppercase tracking-[0.06em] text-stat-energy border border-stat-energy/40 rounded-full px-2 py-0.5">
                          Активно
                        </span>
                      )}
                    </span>
                    <span className="text-white/40 text-xs">
                      ID: {tree.id} | Узлов: {tree.nodes_count}
                    </span>
                  </div>
                  <div className="flex gap-3 shrink-0">
                    <button
                      onClick={() => openEditTree(tree.id)}
                      className="text-sm text-white hover:text-site-blue transition-colors"
                    >
                      Редактировать
                    </button>
                    <button
                      onClick={() => handleDeleteTree(tree.id)}
                      className="text-sm text-site-red hover:text-white transition-colors"
                    >
                      Удалить
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Editor */}
      {editorOpen && (
        <div className="gray-bg p-4 sm:p-6 flex flex-col gap-5">
          <h3 className="gold-text text-lg sm:text-xl font-medium uppercase tracking-[0.06em]">
            {editingTreeId ? 'Редактирование дерева' : 'Новое дерево диалога'}
          </h3>

          {/* FEAT-220: dangling references of option conditions / branches */}
          {treeWarnings.length > 0 && (
            <div className="flex flex-col gap-1 rounded-card border border-gold/40 bg-gold/10 px-3 py-2.5">
              <span className="text-gold text-xs font-medium uppercase tracking-[0.06em]">Внимание</span>
              <ul className="flex flex-col gap-0.5 list-disc pl-4">
                {treeWarnings.map((w) => (
                  <li key={w} className="text-gold/90 text-sm leading-snug">{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Title */}
          <label className="flex flex-col gap-1">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
              Название дерева
            </span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="input-underline max-w-md"
              placeholder="Например: Основной диалог"
            />
          </label>

          {/* Nodes */}
          <div className="flex flex-col gap-4">
            <div className="flex items-center gap-3">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                Узлы диалога ({nodes.length})
              </span>
            </div>

            {nodes.map((node, nodeIndex) => (
              <div
                key={nodeIndex}
                className={`
                  bg-white/[0.03] rounded-card p-4 flex flex-col gap-4
                  border-l-4
                  ${node.is_root ? 'border-l-gold' : 'border-l-white/10'}
                `}
              >
                {/* Node header */}
                <div className="flex items-center gap-3 flex-wrap">
                  <span className="text-white text-sm font-medium">
                    Узел #{nodeIndex + 1}
                  </span>
                  {node.is_root && (
                    <span className="px-2 py-0.5 rounded-full bg-gold/20 text-gold text-[10px] font-medium uppercase">
                      Корневой
                    </span>
                  )}
                  <button
                    onClick={() => removeNode(nodeIndex)}
                    className="text-xs text-site-red hover:text-white transition-colors ml-auto"
                    title="Удалить узел"
                  >
                    Удалить узел
                  </button>
                </div>

                {/* NPC text */}
                <label className="flex flex-col gap-1">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                    Текст НПС
                  </span>
                  <textarea
                    value={node.npc_text}
                    onChange={(e) => updateNode(nodeIndex, 'npc_text', e.target.value)}
                    rows={3}
                    className="textarea-bordered text-sm"
                    placeholder="Что скажет НПС..."
                  />
                </label>

                {/* Controls row */}
                <div className="flex flex-col sm:flex-row gap-3 sm:gap-4">
                  {/* Root checkbox */}
                  <label className="flex items-center gap-2 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={node.is_root}
                      onChange={(e) => updateNode(nodeIndex, 'is_root', e.target.checked)}
                      className="w-4 h-4 accent-gold"
                    />
                    <span className="text-white/70 text-sm">Корневой узел</span>
                  </label>

                  {/* Action type */}
                  <label className="flex items-center gap-2 flex-1 min-w-0 sm:max-w-xs">
                    <span className="text-white/50 text-xs font-medium uppercase whitespace-nowrap">
                      Действие:
                    </span>
                    <select
                      value={node.action_type}
                      onChange={(e) => updateNode(nodeIndex, 'action_type', e.target.value)}
                      className="input-underline !text-sm min-w-0 flex-1"
                    >
                      {ACTION_TYPES.map((a) => (
                        <option key={a.value} value={a.value} className="bg-site-dark text-white">
                          {a.label}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                {/* FEAT-218: parameters of the action */}
                {node.action_type && (
                  <div className="flex flex-wrap gap-3 min-w-0">
                    <DialogueActionDataEditor
                      actionType={node.action_type}
                      data={node.action_data}
                      onChange={(d) => updateNode(nodeIndex, 'action_data', d)}
                      npcQuests={npcQuests}
                      npcQuestsError={npcQuestsError}
                    />
                  </div>
                )}

                {/* Options */}
                <div className="flex flex-col gap-2">
                  <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                    Варианты ответов ({node.options.length})
                  </span>

                  {node.options.map((option, optIndex) => (
                    <div
                      key={optIndex}
                      className="flex flex-col gap-2 bg-black/20 rounded-card p-3"
                    >
                      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                        {/* Option text */}
                        <input
                          value={option.text}
                          onChange={(e) => updateOption(nodeIndex, optIndex, 'text', e.target.value)}
                          className="input-underline !text-sm flex-1"
                          placeholder="Текст ответа игрока..."
                        />

                        {/* Next node selector */}
                        <select
                          value={option.next_node_index ?? ''}
                          onChange={(e) => {
                            const val = e.target.value;
                            updateOption(
                              nodeIndex,
                              optIndex,
                              'next_node_index',
                              val === '' ? null : Number(val),
                            );
                          }}
                          className="input-underline !text-sm max-w-[180px]"
                        >
                          <option value="" className="bg-site-dark text-white">
                            Конец диалога
                          </option>
                          {nodes.map((_, ni) => (
                            <option
                              key={ni}
                              value={ni}
                              className="bg-site-dark text-white"
                              disabled={ni === nodeIndex}
                            >
                              Узел #{ni + 1}
                              {ni === nodeIndex ? ' (текущий)' : ''}
                            </option>
                          ))}
                        </select>

                        {/* Delete option */}
                        <button
                          onClick={() => removeOption(nodeIndex, optIndex)}
                          className="text-site-red hover:text-white transition-colors p-1 shrink-0 self-center"
                          title="Удалить вариант"
                        >
                          <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                      {/* FEAT-220: conditions / show-locked / branch */}
                      <DialogueOptionLogicEditor
                        logic={option.logic}
                        onChange={(logic) => updateOption(nodeIndex, optIndex, 'logic', logic)}
                        error={optionErrors[optionKey(nodeIndex, optIndex)] ?? null}
                      />
                    </div>
                  ))}

                  <button
                    onClick={() => addOption(nodeIndex)}
                    className="text-sm text-site-blue hover:text-white transition-colors self-start mt-1"
                  >
                    + Добавить вариант ответа
                  </button>
                </div>
              </div>
            ))}

            <button
              onClick={addNode}
              className="text-sm text-site-blue hover:text-white transition-colors self-start"
            >
              + Добавить узел
            </button>
          </div>

          {/* FEAT-234: one active tree per NPC */}
          <label className="flex items-start gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={isActive}
              onChange={(e) => setIsActive(e.target.checked)}
              className="mt-1 accent-gold"
            />
            <span className="flex flex-col gap-0.5 min-w-0">
              <span className="text-white text-sm">Активно — игроки видят это дерево</span>
              {isActive && otherActiveTree ? (
                <span className="text-site-red text-xs break-words">
                  У этого НПС уже активно дерево «{otherActiveTree.title}» (id {otherActiveTree.id}) — сохранение
                  будет отклонено. Выключите то дерево или добавьте варианты в него.
                </span>
              ) : (
                <span className="text-white/40 text-xs">У НПС может быть только одно активное дерево диалога</span>
              )}
            </span>
          </label>

          {saveError && (
            <div role="alert" className="rounded-card border border-site-red/50 bg-site-red/10 px-3 py-2.5 text-site-red text-sm break-words">
              {saveError}
            </div>
          )}

          {/* Actions */}
          <div className="flex flex-col sm:flex-row gap-3 sm:gap-4 pt-2">
            <button
              onClick={handleSave}
              disabled={saving}
              className="btn-blue !text-base !px-8 !py-2 disabled:opacity-50"
            >
              {saving ? 'Сохранение...' : editingTreeId ? 'Сохранить' : 'Создать'}
            </button>
            <button
              onClick={() => {
                setEditorOpen(false);
                setEditingTreeId(null);
              }}
              className="btn-line !w-auto !px-8"
            >
              Отмена
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default DialogueEditor;
