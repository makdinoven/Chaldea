import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../api/api';
import { apiErrorMessage } from '../../api/errors';
import useDebounce from '../../hooks/useDebounce';
import ModalShell from '../CommonComponents/ModalShell/ModalShell';
import { type QuestStage, formatServerDateTime, parseServerTime } from '../../types/quests';

/*
  FEAT-218 (R8): «Игроки с заданием». Objectives of type `custom` («Особое»)
  have no tracker — a moderator ticks them here (for good role-play and the
  like). Shown only with the `quests:progress` permission; the server checks
  the same permission on both routes.
  FEAT-221: deadline, party run participants, manual «Провалить» (reason + scope).
  FEAT-225: riddles («Загадка») can be ticked too (rescue for an exhausted riddle); answers spent are shown.
*/

/** Objective types a moderator ticks by hand (server: `set_custom_objective_progress`) */
const MANUAL_TICK_TYPES = new Set(['custom', 'riddle']);

/** FEAT-221: a participant of the holder's party run */
interface PartyParticipant {
  character_id: number;
  name: string | null;
  /** his row's status: active / completed / failed */
  status: string;
}

/** `POST /admin/quests/progress/cq/{id}/fail` */
interface FailResult {
  failed_character_quest_ids: number[];
}

const FAIL_REASON_MAX = 255;

const PARTICIPANT_STATUS_LABELS: Record<string, string> = {
  active: 'в деле',
  completed: 'сдал',
  failed: 'провален',
};

interface ProgressObjective {
  progress_id: number;
  objective_id: number;
  description: string;
  objective_type: string;
  current_count: number;
  target_count: number;
  is_completed: boolean;
  /** FEAT-218: collect — how many of the item are in the bag now */
  held?: number | null;
  /** FEAT-220: the stage of the objective (null = stageless quest) */
  stage_id?: number | null;
  /** FEAT-225: riddle answers spent (0 for other types) */
  attempts_used?: number;
}

interface ProgressHolder {
  character_quest_id: number;
  character_id: number;
  character_name: string;
  accepted_at: string | null;
  objectives: ProgressObjective[];
  /** FEAT-220: the holder's current stage (null = stageless quest) */
  current_stage_id?: number | null;
  current_stage_title?: string | null;
  /** FEAT-221: deadline (UTC; null = no limit) and the party run */
  deadline_at?: string | null;
  party_run_id?: number | null;
  party_leader_character_id?: number | null;
  party_participants?: PartyParticipant[];
}

/** `PUT /admin/quests/progress/cq/{id}/stage` */
interface StageMoveResult {
  character_quest_id: number;
  current_stage_id: number | null;
  current_stage_title: string | null;
}

interface ProgressPage {
  total: number;
  items: ProgressHolder[];
}

interface Props {
  questId: number;
  /** FEAT-220: the quest's saved stages (ordered); empty = stageless */
  stages?: QuestStage[];
}

const PAGE_SIZE = 20;

const formatDate = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('ru-RU');
};

const QuestProgressPanel = ({ questId, stages = [] }: Props) => {
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebounce(search, 300) as string;
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ProgressPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  /** FEAT-220: holder → the stage picked in «Перевести на этап» */
  const [moveTarget, setMoveTarget] = useState<Record<number, number>>({});
  const [movingId, setMovingId] = useState<number | null>(null);
  /** FEAT-221: the holder whose quest is being failed by hand (in-app modal) */
  const [failTarget, setFailTarget] = useState<ProgressHolder | null>(null);
  const [failReason, setFailReason] = useState('');
  const [failScope, setFailScope] = useState<'character' | 'party'>('party');
  const [failing, setFailing] = useState(false);
  const stageTitle = (id: number | null | undefined): string | null =>
    id == null ? null : stages.find((st) => st.id === id)?.title ?? null;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await axios.get<ProgressPage>(`${BASE_URL}/locations/admin/quests/${questId}/progress`, {
        params: { search: debouncedSearch.trim() || undefined, page, page_size: PAGE_SIZE },
      });
      setData({ total: res.data?.total ?? 0, items: Array.isArray(res.data?.items) ? res.data.items : [] });
    } catch (e) {
      setError(apiErrorMessage(e, 'Не удалось загрузить игроков с заданием'));
    } finally {
      setLoading(false);
    }
  }, [questId, debouncedSearch, page]);

  useEffect(() => {
    load();
  }, [load]);

  // A new search starts from the first page.
  useEffect(() => {
    setPage(1);
  }, [debouncedSearch]);

  const toggle = async (holder: ProgressHolder, obj: ProgressObjective) => {
    const completed = !obj.is_completed;
    setBusyId(obj.progress_id);
    try {
      const res = await axios.post<Partial<ProgressObjective>>(
        `${BASE_URL}/locations/admin/quests/progress/${obj.progress_id}`,
        { completed },
      );
      const updated = res.data ?? {};
      setData((prev) =>
        prev && {
          ...prev,
          items: prev.items.map((h) =>
            h.character_quest_id !== holder.character_quest_id
              ? h
              : {
                  ...h,
                  objectives: h.objectives.map((o) =>
                    o.progress_id !== obj.progress_id
                      ? o
                      : {
                          ...o,
                          is_completed: updated.is_completed ?? completed,
                          current_count: updated.current_count ?? (completed ? o.target_count : 0),
                        },
                  ),
                },
          ),
        },
      );
      toast.success(completed ? `Цель отмечена: ${holder.character_name}` : `Отметка снята: ${holder.character_name}`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось изменить отметку цели'));
    } finally {
      setBusyId(null);
    }
  };

  /** FEAT-220: move a holder to a stage (stuck on a fork, a wrong branch …) */
  const moveToStage = async (holder: ProgressHolder) => {
    const stageId = moveTarget[holder.character_quest_id];
    if (!stageId) {
      toast.error('Выберите этап');
      return;
    }
    const target = stages.find((st) => st.id === stageId);
    if (
      !window.confirm(
        `Перевести ${holder.character_name} на этап «${target?.title ?? stageId}»? Задачи этого этапа начнут считаться с текущего прогресса.`,
      )
    ) {
      return;
    }
    setMovingId(holder.character_quest_id);
    try {
      const res = await axios.put<StageMoveResult>(
        `${BASE_URL}/locations/admin/quests/progress/cq/${holder.character_quest_id}/stage`,
        { stage_id: stageId },
      );
      setData((prev) =>
        prev && {
          ...prev,
          items: prev.items.map((h) =>
            h.character_quest_id !== holder.character_quest_id
              ? h
              : {
                  ...h,
                  current_stage_id: res.data?.current_stage_id ?? stageId,
                  current_stage_title: res.data?.current_stage_title ?? target?.title ?? null,
                },
          ),
        },
      );
      setMoveTarget((prev) => {
        const next = { ...prev };
        delete next[holder.character_quest_id];
        return next;
      });
      toast.success(`${holder.character_name}: этап «${res.data?.current_stage_title ?? target?.title ?? stageId}»`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось перевести игрока на этап'));
    } finally {
      setMovingId(null);
    }
  };

  const openFail = (holder: ProgressHolder) => {
    setFailTarget(holder);
    setFailReason('');
    setFailScope('party');
  };

  /** FEAT-221: fail the holder's quest (or the whole party run); the list is reloaded — the row leaves it */
  const submitFail = async () => {
    if (!failTarget) return;
    setFailing(true);
    try {
      const reason = failReason.trim();
      const res = await axios.post<FailResult>(
        `${BASE_URL}/locations/admin/quests/progress/cq/${failTarget.character_quest_id}/fail`,
        { reason: reason || null, scope: failTarget.party_run_id ? failScope : 'character' },
      );
      const n = res.data?.failed_character_quest_ids?.length ?? 0;
      toast.success(
        n > 1 ? `Задание провалено у ${n} участников отряда` : `Задание провалено: ${failTarget.character_name}`,
      );
      setFailTarget(null);
      await load();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось провалить задание'));
    } finally {
      setFailing(false);
    }
  };

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
          Игроки с заданием{data ? ` (${total})` : ''}
        </span>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Поиск по имени персонажа..."
          className="input-underline !text-sm w-full sm:w-64 sm:ml-auto"
        />
      </div>
      <span className="text-white/55 text-xs leading-snug">
        Цели «Особое» и «Загадка» отмечаются здесь вручную. Остальные цели считаются сами — они показаны для справки.
        {stages.length > 0 && ' Застрявшего игрока (например, на развилке без диалога) можно перевести на другой этап.'}
      </span>

      {loading ? (
        <div className="flex items-center justify-center py-6">
          <div className="w-6 h-6 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : error ? (
        <div className="flex flex-col items-start gap-2 py-2">
          <p className="text-site-red text-sm">{error}</p>
          <button type="button" onClick={load} className="text-sm text-site-blue hover:text-white transition-colors">
            Повторить
          </button>
        </div>
      ) : !data || data.items.length === 0 ? (
        <p className="text-white/50 text-sm py-3">
          {debouncedSearch.trim() ? 'Никого не найдено' : 'Сейчас это задание никто не выполняет'}
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          {data.items.map((holder) => (
            <div key={holder.character_quest_id} className="flex flex-col gap-2 rounded-card border border-white/10 p-3">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="text-white text-sm font-medium break-all">{holder.character_name}</span>
                <span className="text-white/40 text-xs">#{holder.character_id}</span>
                {holder.accepted_at && (
                  <span className="text-white/40 text-xs sm:ml-auto">взято {formatDate(holder.accepted_at)}</span>
                )}
              </div>
              {/* FEAT-221: deadline, party run, manual failure */}
              <div className="flex flex-col sm:flex-row sm:items-start gap-2">
                <div className="flex flex-col gap-1 min-w-0 flex-1">
                  {holder.deadline_at && (
                    <span
                      className={`text-xs ${
                        parseServerTime(holder.deadline_at).getTime() <= Date.now() ? 'text-site-red' : 'text-white/70'
                      }`}
                    >
                      Срок: {formatServerDateTime(holder.deadline_at, true) ?? holder.deadline_at}
                      {parseServerTime(holder.deadline_at).getTime() <= Date.now() && ' (истёк)'}
                    </span>
                  )}
                  {holder.party_run_id != null && (
                    <div className="flex flex-col gap-0.5 min-w-0">
                      <span className="text-rarity-epic text-xs">Отряд (прогон #{holder.party_run_id}):</span>
                      <ul className="flex flex-wrap gap-x-3 gap-y-0.5">
                        {(holder.party_participants ?? []).map((p) => (
                          <li
                            key={p.character_id}
                            className={`text-xs break-all ${
                              p.status === 'active' ? 'text-white/80' : 'text-white/35 line-through'
                            }`}
                            title={PARTICIPANT_STATUS_LABELS[p.status] ?? p.status}
                          >
                            {p.character_id === holder.party_leader_character_id && (
                              <span className="text-gold" title="Лидер отряда">★ </span>
                            )}
                            {p.name || `#${p.character_id}`}
                            <span className="text-white/35"> · {PARTICIPANT_STATUS_LABELS[p.status] ?? p.status}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => openFail(holder)}
                  className="shrink-0 self-start text-xs px-3 py-1.5 rounded-full border border-site-red/40 text-site-red hover:bg-site-red/10 transition-colors duration-200 ease-site"
                >
                  Провалить
                </button>
              </div>
              {/* FEAT-220: the holder's stage + manual move */}
              {(stages.length > 0 || holder.current_stage_id != null) && (
                <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                  <span className="text-white/70 text-xs min-w-0 break-words">
                    Текущий этап:{' '}
                    <span className="text-gold">
                      {holder.current_stage_title ?? stageTitle(holder.current_stage_id) ?? 'не задан'}
                    </span>
                  </span>
                  {stages.length > 0 && (
                    <div className="flex items-center gap-2 sm:ml-auto min-w-0">
                      <select
                        value={moveTarget[holder.character_quest_id] ?? ''}
                        onChange={(e) =>
                          setMoveTarget((prev) => ({ ...prev, [holder.character_quest_id]: Number(e.target.value) }))
                        }
                        className="input-underline !text-xs min-w-0 flex-1 sm:w-48"
                      >
                        <option value="" className="bg-site-dark text-white">Перевести на этап…</option>
                        {stages.map((st, si) =>
                          st.id === holder.current_stage_id ? null : (
                            <option key={st.id} value={st.id} className="bg-site-dark text-white">
                              {si + 1}. {st.title}
                              {st.is_ending ? ' (концовка)' : ''}
                            </option>
                          ),
                        )}
                      </select>
                      <button
                        type="button"
                        disabled={!moveTarget[holder.character_quest_id] || movingId === holder.character_quest_id}
                        onClick={() => moveToStage(holder)}
                        className="shrink-0 text-xs px-3 py-1.5 rounded-full border border-white/20 text-white hover:border-gold/60 hover:text-gold transition-colors duration-200 ease-site disabled:opacity-40"
                      >
                        {movingId === holder.character_quest_id ? '...' : 'Перевести'}
                      </button>
                    </div>
                  )}
                </div>
              )}
              <ul className="flex flex-col gap-1.5">
                {holder.objectives.map((obj) => {
                  const isCustom = MANUAL_TICK_TYPES.has(obj.objective_type);
                  return (
                    <li key={obj.progress_id} className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-3">
                      <span
                        className={`text-sm min-w-0 flex-1 break-words ${obj.is_completed ? 'text-stat-energy' : 'text-white/80'}`}
                      >
                        {obj.description || 'Без описания'}
                        {obj.stage_id != null && stages.length > 1 && (
                          <span
                            className={`ml-1.5 text-[10px] uppercase ${
                              obj.stage_id === holder.current_stage_id ? 'text-gold/80' : 'text-white/35'
                            }`}
                          >
                            · {stageTitle(obj.stage_id) ?? 'этап'}
                          </span>
                        )}
                      </span>
                      <span className="text-white/50 text-xs font-mono tabular-nums shrink-0">
                        {obj.objective_type === 'collect' && obj.held != null
                          ? `в сумке: ${obj.held} из ${obj.target_count}`
                          : `${obj.current_count}/${obj.target_count}`}
                      </span>
                      {obj.objective_type === 'riddle' && (
                        <span className="text-white/50 text-xs tabular-nums shrink-0">
                          Попыток: {obj.attempts_used ?? 0}
                        </span>
                      )}
                      {isCustom ? (
                        <button
                          type="button"
                          disabled={busyId === obj.progress_id}
                          onClick={() => toggle(holder, obj)}
                          className={`shrink-0 self-start sm:self-auto text-xs px-3 py-1.5 rounded-full border transition-colors duration-200 ease-site disabled:opacity-50 ${
                            obj.is_completed
                              ? 'border-stat-energy/50 text-stat-energy hover:text-white'
                              : 'border-white/20 text-white hover:border-gold/60 hover:text-gold'
                          }`}
                        >
                          {busyId === obj.progress_id ? '...' : obj.is_completed ? 'Выполнено — снять' : 'Отметить выполненной'}
                        </button>
                      ) : (
                        <span className="text-white/30 text-xs shrink-0">авто</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      )}

      <ModalShell
        open={failTarget !== null}
        onClose={() => setFailTarget(null)}
        title="Провалить задание"
        size="sm"
        dismissible={!failing}
        footer={
          <>
            <button
              type="button"
              className="btn-line w-full sm:w-auto"
              onClick={() => setFailTarget(null)}
              disabled={failing}
            >
              Отмена
            </button>
            <button type="button" className="btn-blue w-full sm:w-auto" onClick={submitFail} disabled={failing}>
              {failing ? 'Проваливаем…' : 'Провалить'}
            </button>
          </>
        }
      >
        {failTarget && (
          <div className="flex flex-col gap-4 text-sm">
            <p className="text-white/85 break-words">
              Провалить задание у {failTarget.character_name}? Игрок получит уведомление, задание уйдёт в
              «Проваленные»; откат после провала применяется как обычно.
            </p>
            <label className="flex flex-col gap-1">
              <span className="text-white/60 text-xs">Причина (её увидит игрок; пусто — «Провалено администрацией»)</span>
              <textarea
                value={failReason}
                onChange={(e) => setFailReason(e.target.value.slice(0, FAIL_REASON_MAX))}
                rows={3}
                maxLength={FAIL_REASON_MAX}
                className="textarea-bordered w-full text-sm"
                placeholder="Например: нарушение правил отыгрыша"
              />
              <span className="text-white/35 text-[11px] self-end font-mono tabular-nums">
                {failReason.length}/{FAIL_REASON_MAX}
              </span>
            </label>
            {failTarget.party_run_id != null && (
              <fieldset className="flex flex-col gap-2">
                <legend className="text-white/60 text-xs mb-1">Групповое задание — кого провалить</legend>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="radio"
                    name="quest-fail-scope"
                    checked={failScope === 'party'}
                    onChange={() => setFailScope('party')}
                    className="accent-gold"
                  />
                  <span className="text-white/85">Весь отряд</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="radio"
                    name="quest-fail-scope"
                    checked={failScope === 'character'}
                    onChange={() => setFailScope('character')}
                    className="accent-gold"
                  />
                  <span className="text-white/85">Только этого игрока (остальные продолжат)</span>
                </label>
              </fieldset>
            )}
          </div>
        )}
      </ModalShell>

      {pages > 1 && (
        <div className="flex items-center justify-center gap-4 pt-1">
          <button
            type="button"
            disabled={page <= 1 || loading}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            className="text-sm text-white hover:text-site-blue transition-colors disabled:opacity-40"
          >
            ← Назад
          </button>
          <span className="text-white/50 text-xs font-mono tabular-nums">
            {page} / {pages}
          </span>
          <button
            type="button"
            disabled={page >= pages || loading}
            onClick={() => setPage((p) => Math.min(pages, p + 1))}
            className="text-sm text-white hover:text-site-blue transition-colors disabled:opacity-40"
          >
            Вперёд →
          </button>
        </div>
      )}
    </div>
  );
};

export default QuestProgressPanel;
