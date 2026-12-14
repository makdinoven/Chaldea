import { useEffect, useState } from 'react';
import axios from 'axios';
import { Package, Trash2 } from 'lucide-react';
import { BASE_URL } from '../../api/api';
import { apiErrorMessage } from '../../api/errors';
import useDebounce from '../../hooks/useDebounce';
import {
  COURIER_MIN_COOLDOWN_MINUTES,
  ISSUE_ITEMS_MAX,
  ISSUE_QUANTITY_MAX,
  QUEST_FAIL_PENALTY_MAX,
  type QuestIssueItemAdmin,
} from '../../types/quests';

/*
  FEAT-229 «Курьерское задание» of a quest:
  - «Выдаётся при взятии» — real items put into the bag when the quest is taken (never taken back);
  - per item its «краденая версия» — a stolen-goods item the parcel turns into after a penalising failure;
  - «Штраф за провал» — reputation subtracted in the giver's region and «тень» added.
  The anti-farm rules (same as the server, 422 there) are shown live as warnings.
*/

export interface CourierIssueForm {
  item_id: number;
  item_name: string;
  quantity: number;
  stolen_item_id: number | null;
}

export interface QuestCourierForm {
  issue_items: CourierIssueForm[];
  /** typed text; '' / 0 = no penalty */
  fail_reputation_penalty: string;
  fail_shadow_penalty: string;
}

export const EMPTY_COURIER: QuestCourierForm = { issue_items: [], fail_reputation_penalty: '', fail_shadow_penalty: '' };

interface CourierRead {
  issue_items?: QuestIssueItemAdmin[] | null;
  fail_reputation_penalty?: number | null;
  fail_shadow_penalty?: number | null;
}

export const courierFromRead = (q: CourierRead): QuestCourierForm => ({
  issue_items: (q.issue_items ?? []).map((it) => ({
    item_id: it.item_id,
    item_name: it.item_name || `Предмет #${it.item_id}`,
    quantity: it.quantity || 1,
    stolen_item_id: it.stolen_item_id ?? null,
  })),
  fail_reputation_penalty: q.fail_reputation_penalty ? String(q.fail_reputation_penalty) : '',
  fail_shadow_penalty: q.fail_shadow_penalty ? String(q.fail_shadow_penalty) : '',
});

const penaltyValue = (text: string): number | null => (text.trim() === '' ? null : Number(text.trim()));

/** The save payload (sent every time: [] / null clear) */
export const courierPayload = (f: QuestCourierForm) => ({
  issue_items: f.issue_items.map((it) => ({
    item_id: it.item_id,
    quantity: it.quantity,
    stolen_item_id: it.stolen_item_id,
  })),
  fail_reputation_penalty: penaltyValue(f.fail_reputation_penalty),
  fail_shadow_penalty: penaltyValue(f.fail_shadow_penalty),
});

/** Field problems (Russian) or null */
export const courierProblem = (f: QuestCourierForm): string | null => {
  for (const [text, label] of [
    [f.fail_reputation_penalty, 'Штраф репутации'],
    [f.fail_shadow_penalty, 'Штраф тенью'],
  ] as const) {
    const value = penaltyValue(text);
    if (value !== null && (!Number.isInteger(value) || value < 0 || value > QUEST_FAIL_PENALTY_MAX)) {
      return `${label} — целое число от 0 до ${QUEST_FAIL_PENALTY_MAX}`;
    }
  }
  if (f.issue_items.length > ISSUE_ITEMS_MAX) return `Не больше ${ISSUE_ITEMS_MAX} предметов «Выдаётся при взятии»`;
  for (const it of f.issue_items) {
    if (!Number.isInteger(it.quantity) || it.quantity < 1 || it.quantity > ISSUE_QUANTITY_MAX) {
      return `Количество «${it.item_name}» — от 1 до ${ISSUE_QUANTITY_MAX}`;
    }
  }
  return null;
};

interface CourierRuleContext {
  questType: string;
  failIsFinal: boolean;
  cooldownMinutes: number | null;
  isParty: boolean;
  isWorld: boolean;
}

const REPEATABLE_KINDS = ['daily', 'weekly', 'repeatable'];

/** The anti-farm rules of the server (owner decision 4) — every broken one, in Russian */
export const courierRuleWarnings = (f: QuestCourierForm, ctx: CourierRuleContext): string[] => {
  if (f.issue_items.length === 0) return [];
  const out: string[] = [];
  if (ctx.isParty) out.push('Групповое задание не может выдавать предметы при взятии');
  if (ctx.isWorld) out.push('Мировое задание не может выдавать предметы при взятии');
  if (!ctx.failIsFinal) {
    if (REPEATABLE_KINDS.includes(ctx.questType)) {
      if ((ctx.cooldownMinutes ?? 0) < COURIER_MIN_COOLDOWN_MINUTES) {
        out.push(
          'Повторяемое задание с выдачей предметов: откат после провала не меньше суток (1440 минут) или «Провал окончательный»',
        );
      }
    } else {
      out.push('Разовое задание с выдачей предметов должно проваливаться навсегда — включите «Провал окончательный»');
    }
  }
  return out;
};

interface GameItem {
  id: number;
  name: string;
  image: string | null;
  is_stolen?: boolean;
}

interface QuestCourierSectionProps {
  value: QuestCourierForm;
  onChange: (patch: Partial<QuestCourierForm>) => void;
  ruleWarnings: string[];
}

const UNSIGNED_INT_RE = /^\d*$/;
/** the inventory list's page cap — the whole stolen catalogue fits in one page */
const STOLEN_PAGE_SIZE = 500;

const QuestCourierSection = ({ value, onChange, ruleWarnings }: QuestCourierSectionProps) => {
  const [query, setQuery] = useState('');
  const debounced = useDebounce(query);
  const [results, setResults] = useState<GameItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [stolenItems, setStolenItems] = useState<GameItem[]>([]);
  const [stolenError, setStolenError] = useState<string | null>(null);

  // Stolen goods (items.is_stolen, «Краденое» in the item editor) — the only possible «краденая версия»
  useEffect(() => {
    let cancelled = false;
    axios
      .get<GameItem[]>(`${BASE_URL}/inventory/items`, {
        params: { is_stolen: true, page: 1, page_size: STOLEN_PAGE_SIZE },
      })
      .then((res) => {
        if (cancelled) return;
        setStolenItems((Array.isArray(res.data) ? res.data : []).filter((it) => it.is_stolen));
        setStolenError(null);
      })
      .catch((e) => {
        if (!cancelled) setStolenError(apiErrorMessage(e, 'Не удалось загрузить список краденых товаров'));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!debounced || debounced.length < 2) {
      setResults([]);
      return;
    }
    let cancelled = false;
    setSearching(true);
    axios
      .get<GameItem[]>(`${BASE_URL}/inventory/items`, { params: { q: debounced, page: 1, page_size: 10 } })
      .then((res) => {
        if (cancelled) return;
        setResults(Array.isArray(res.data) ? res.data : []);
        setSearchError(null);
      })
      .catch((e) => {
        if (!cancelled) {
          setResults([]);
          setSearchError(apiErrorMessage(e, 'Не удалось найти предметы'));
        }
      })
      .finally(() => {
        if (!cancelled) setSearching(false);
      });
    return () => {
      cancelled = true;
    };
  }, [debounced]);

  const addItem = (item: GameItem) => {
    if (value.issue_items.some((it) => it.item_id === item.id)) {
      setSearchError('Предмет уже в списке');
      return;
    }
    onChange({
      issue_items: [...value.issue_items, { item_id: item.id, item_name: item.name, quantity: 1, stolen_item_id: null }],
    });
    setQuery('');
    setResults([]);
    setSearchError(null);
  };

  const patchItem = (index: number, patch: Partial<CourierIssueForm>) =>
    onChange({ issue_items: value.issue_items.map((it, i) => (i === index ? { ...it, ...patch } : it)) });

  const removeItem = (index: number) => onChange({ issue_items: value.issue_items.filter((_, i) => i !== index) });

  const stolenName = (id: number | null): string | null =>
    id == null ? null : stolenItems.find((s) => s.id === id)?.name ?? `Предмет #${id}`;

  return (
    <div className="flex flex-col gap-4 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <div className="flex items-center gap-2">
        <Package size={16} strokeWidth={1.8} className="text-gold shrink-0" />
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Курьерское задание</span>
      </div>

      {/* Issued at accept */}
      <div className="flex flex-col gap-2">
        <span className="text-white/80 text-sm">Выдаётся при взятии ({value.issue_items.length})</span>
        <span className="text-white/40 text-xs leading-snug">
          Предметы кладутся в сумку, когда задание берут, и не отбираются ни при каком провале — доставить или
          присвоить решает игрок. Отказ от задания считается провалом. Для групповых и мировых заданий недоступно.
        </span>
        {value.issue_items.map((it, idx) => (
          <div key={it.item_id} className="flex flex-col gap-1.5 bg-white/[0.03] rounded-card p-3 min-w-0">
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-3 min-w-0">
              <span className="text-white text-sm flex-1 min-w-0 break-words">{it.item_name}</span>
              <label className="flex items-center gap-1 shrink-0">
                <span className="text-white/50 text-xs">×</span>
                <input
                  type="number"
                  min={1}
                  max={ISSUE_QUANTITY_MAX}
                  value={it.quantity}
                  onChange={(e) => patchItem(idx, { quantity: Math.max(1, Math.floor(Number(e.target.value) || 1)) })}
                  className="input-underline !text-sm w-20"
                />
              </label>
              <label className="flex flex-col gap-0.5 min-w-0 sm:w-56">
                <span className="text-white/40 text-[11px]">Краденая версия</span>
                <select
                  value={it.stolen_item_id ?? ''}
                  onChange={(e) => patchItem(idx, { stolen_item_id: e.target.value ? Number(e.target.value) : null })}
                  className="input-underline !text-sm bg-transparent min-w-0"
                >
                  <option value="" className="bg-site-dark">— не становится краденым —</option>
                  {it.stolen_item_id != null && !stolenItems.some((s) => s.id === it.stolen_item_id) && (
                    <option value={it.stolen_item_id} className="bg-site-dark">
                      {stolenName(it.stolen_item_id)}
                    </option>
                  )}
                  {stolenItems.map((s) => (
                    <option key={s.id} value={s.id} className="bg-site-dark">
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                onClick={() => removeItem(idx)}
                className="self-end sm:self-auto text-site-red hover:text-white transition-colors p-1 shrink-0"
                title="Удалить"
              >
                <Trash2 size={16} strokeWidth={1.8} />
              </button>
            </div>
            {it.stolen_item_id == null && (
              <span className="text-gold/80 text-xs leading-snug">
                Без краденой версии предмет после провала останется обычным (его можно будет продать кому угодно). Свою краденую версию можно сделать в редакторе предметов — галочка «Краденое».
              </span>
            )}
          </div>
        ))}
        {stolenError && <p className="text-site-red text-xs">{stolenError}</p>}

        {value.issue_items.length < ISSUE_ITEMS_MAX && (
          <div className="relative max-w-sm">
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="input-underline !text-sm"
              placeholder="Найти предмет, который выдать…"
            />
            {(results.length > 0 || searching) && query.length >= 2 && (
              <div className="absolute top-full left-0 right-0 z-50 mt-1 dropdown-menu max-h-48 overflow-y-auto gold-scrollbar">
                {searching ? (
                  <div className="flex items-center justify-center py-3">
                    <div className="w-4 h-4 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
                  </div>
                ) : (
                  results.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => addItem(item)}
                      className="dropdown-item w-full text-left flex items-center gap-2"
                    >
                      {item.image ? (
                        <img src={item.image} alt={item.name} className="w-6 h-6 rounded-full object-cover shrink-0" />
                      ) : (
                        <span className="w-6 h-6 rounded-full bg-white/10 shrink-0" />
                      )}
                      <span className="truncate">{item.name}</span>
                      <span className="text-white/30 text-xs ml-auto shrink-0">#{item.id}</span>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>
        )}
        {searchError && <p className="text-site-red text-xs">{searchError}</p>}
      </div>

      {/* Failure penalty */}
      <div className="flex flex-col gap-2">
        <span className="text-white/80 text-sm">Штраф за провал</span>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <label className="flex flex-col gap-1">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Репутация (−)</span>
            <input
              inputMode="numeric"
              value={value.fail_reputation_penalty}
              onChange={(e) => {
                if (UNSIGNED_INT_RE.test(e.target.value)) onChange({ fail_reputation_penalty: e.target.value });
              }}
              placeholder="без штрафа"
              className="input-underline"
            />
            <span className="text-white/40 text-xs">Вычитается в крае квестодателя / доски, 0–{QUEST_FAIL_PENALTY_MAX}</span>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Тень (+)</span>
            <input
              inputMode="numeric"
              value={value.fail_shadow_penalty}
              onChange={(e) => {
                if (UNSIGNED_INT_RE.test(e.target.value)) onChange({ fail_shadow_penalty: e.target.value });
              }}
              placeholder="без тени"
              className="input-underline"
            />
            <span className="text-white/40 text-xs">Дурная слава в подполье, 0–{QUEST_FAIL_PENALTY_MAX}</span>
          </label>
        </div>
        <span className="text-white/40 text-xs leading-snug">
          Штраф — только когда игрок сам провалил задание (время вышло, условие провала, отказ, решение
          администрации). «Вас опередили», «цель уничтожена», выход из отряда — без штрафа. Игрок видит штраф в
          карточке задания заранее.
        </span>
      </div>

      {ruleWarnings.length > 0 && (
        <ul className="flex flex-col gap-1">
          {ruleWarnings.map((w) => (
            <li key={w} className="text-site-red text-xs leading-snug">
              {w}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

export default QuestCourierSection;
