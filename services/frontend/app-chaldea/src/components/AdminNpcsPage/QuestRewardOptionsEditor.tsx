import { EntityPicker, SearchBox } from '../Admin/DungeonsPage/editor/pickers';
import {
  QUEST_REWARD_OPTION_AMOUNT_MAX,
  QUEST_REWARD_OPTION_ITEMS_MAX,
  QUEST_REWARD_OPTION_QUANTITY_MAX,
  QUEST_REWARD_OPTION_TITLE_MAX,
  QUEST_REWARD_OPTIONS_MAX,
  QUEST_REWARD_OPTIONS_MIN,
  type RewardOption,
  type RewardOptionWrite,
} from '../../types/quests';

/*
  FEAT-219 §3.3: «Награда на выбор» — 0 or 2..6 variants (gold / XP / items);
  on turn-in the player takes exactly one of them on top of the base reward.
*/

export interface RewardOptionForm {
  /** id of a saved option — sent back so the server updates it in place */
  id: number | null;
  title: string;
  /** typed text, '' = 0 */
  reward_currency: string;
  reward_exp: string;
  reward_items: { item_id: number; quantity: number }[];
}

export const rewardOptionFromRead = (o: RewardOption): RewardOptionForm => ({
  id: o.id,
  title: o.title ?? '',
  reward_currency: o.reward_currency ? String(o.reward_currency) : '',
  reward_exp: o.reward_exp ? String(o.reward_exp) : '',
  reward_items: (o.reward_items || []).map((ri) => ({ item_id: ri.item_id, quantity: ri.quantity || 1 })),
});

const EMPTY_OPTION: RewardOptionForm = { id: null, title: '', reward_currency: '', reward_exp: '', reward_items: [] };

const amount = (text: string): number => (text.trim() === '' ? 0 : Number(text));

/**
 * Validates the options and builds the save payload.
 * Returns a Russian error text or the list for `reward_options`.
 */
export const buildRewardOptionsPayload = (options: RewardOptionForm[]): string | RewardOptionWrite[] => {
  if (options.length === 1) return `Награда на выбор: вариантов должно быть хотя бы ${QUEST_REWARD_OPTIONS_MIN} (или ни одного)`;
  if (options.length > QUEST_REWARD_OPTIONS_MAX) return `Награда на выбор: не больше ${QUEST_REWARD_OPTIONS_MAX} вариантов`;
  const out: RewardOptionWrite[] = [];
  for (let i = 0; i < options.length; i += 1) {
    const o = options[i];
    const where = `Вариант награды ${i + 1}`;
    const gold = amount(o.reward_currency);
    const exp = amount(o.reward_exp);
    for (const v of [gold, exp]) {
      if (!Number.isInteger(v) || v < 0 || v > QUEST_REWARD_OPTION_AMOUNT_MAX) {
        return `${where}: деньги и опыт — целые числа от 0 до ${QUEST_REWARD_OPTION_AMOUNT_MAX.toLocaleString('ru-RU')}`;
      }
    }
    if (o.reward_items.some((ri) => ri.quantity < 1 || ri.quantity > QUEST_REWARD_OPTION_QUANTITY_MAX)) {
      return `${where}: количество предмета — от 1 до ${QUEST_REWARD_OPTION_QUANTITY_MAX}`;
    }
    if (!gold && !exp && o.reward_items.length === 0) return `${where}: вариант пуст — укажите деньги, опыт или предмет`;
    out.push({
      ...(o.id ? { id: o.id } : {}),
      title: o.title.trim() || null,
      sort_order: i,
      reward_currency: gold,
      reward_exp: exp,
      reward_items: o.reward_items,
    });
  }
  return out;
};

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const DIGITS_RE = /^\d*$/;

interface QuestRewardOptionsEditorProps {
  options: RewardOptionForm[];
  onChange: (options: RewardOptionForm[]) => void;
  /** currency name in the genitive plural («марок») */
  currencyLabel: string;
}

const CloseIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
    <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
  </svg>
);

/** Reward item rows (item chip + quantity) with a search box for one more; shared with the stage editor (FEAT-220). */
export const RewardItemRows = ({
  items,
  onChange,
}: {
  items: { item_id: number; quantity: number }[];
  onChange: (items: { item_id: number; quantity: number }[]) => void;
}) => (
  <>
    {items.map((ri, itemIdx) => (
      <div key={ri.item_id} className="flex items-center gap-2 min-w-0">
        <div className="flex-1 min-w-0">
          <EntityPicker
            kind="item"
            value={ri.item_id}
            onChange={(id) => {
              if (id === null) onChange(items.filter((_, j) => j !== itemIdx));
            }}
          />
        </div>
        <label className="flex items-center gap-1 shrink-0">
          <span className="text-white/50 text-xs">x</span>
          <input
            type="number"
            value={ri.quantity}
            min={1}
            max={QUEST_REWARD_OPTION_QUANTITY_MAX}
            onChange={(e) => {
              const q = Math.min(QUEST_REWARD_OPTION_QUANTITY_MAX, Math.max(1, Number(e.target.value) || 1));
              onChange(items.map((it, j) => (j === itemIdx ? { ...it, quantity: q } : it)));
            }}
            className="input-underline !text-sm w-16"
          />
        </label>
      </div>
    ))}
    {items.length < QUEST_REWARD_OPTION_ITEMS_MAX && (
      <div className="w-full sm:max-w-[320px]">
        <SearchBox
          kind="item"
          exclude={items.map((ri) => ri.item_id)}
          onPick={(item) => onChange([...items, { item_id: item.id, quantity: 1 }])}
        />
      </div>
    )}
  </>
);

const QuestRewardOptionsEditor = ({ options, onChange, currencyLabel }: QuestRewardOptionsEditorProps) => {
  const update = (index: number, patch: Partial<RewardOptionForm>) =>
    onChange(options.map((o, i) => (i === index ? { ...o, ...patch } : o)));

  const addOption = () => {
    // the first click adds two: a single variant is not a choice
    const next = options.length === 0 ? [{ ...EMPTY_OPTION }, { ...EMPTY_OPTION }] : [...options, { ...EMPTY_OPTION }];
    onChange(next.slice(0, QUEST_REWARD_OPTIONS_MAX));
  };

  return (
    <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <span className={LABEL}>
        Награда на выбор ({options.length}/{QUEST_REWARD_OPTIONS_MAX})
      </span>
      <span className="text-white/40 text-xs leading-snug">
        Игрок выберет один вариант при сдаче — в дополнение к основной награде выше. 0 или от {QUEST_REWARD_OPTIONS_MIN} до{' '}
        {QUEST_REWARD_OPTIONS_MAX} вариантов.
      </span>
      {options.length === 1 && (
        <span className="text-site-red text-xs">Добавьте ещё вариант или уберите этот: один вариант — это не выбор.</span>
      )}

      {options.map((o, idx) => (
        <div key={o.id ?? `new-${idx}`} className="flex flex-col gap-2 rounded-card border border-white/10 p-3">
          <div className="flex items-center gap-2">
            <span className="gold-text text-sm font-medium shrink-0">Вариант {idx + 1}</span>
            <input
              value={o.title}
              maxLength={QUEST_REWARD_OPTION_TITLE_MAX}
              onChange={(e) => update(idx, { title: e.target.value })}
              placeholder="Название (необязательно), напр. «Кошель марок»"
              className="input-underline !text-sm flex-1 min-w-0"
            />
            <button
              type="button"
              onClick={() => onChange(options.filter((_, i) => i !== idx))}
              className="text-site-red hover:text-white transition-colors p-1 shrink-0"
              title="Удалить вариант"
            >
              <CloseIcon />
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>Деньги ({currencyLabel})</span>
              <input
                inputMode="numeric"
                value={o.reward_currency}
                onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_currency: e.target.value })}
                placeholder="0"
                className="input-underline !text-sm w-full"
              />
            </label>
            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>Опыт</span>
              <input
                inputMode="numeric"
                value={o.reward_exp}
                onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_exp: e.target.value })}
                placeholder="0"
                className="input-underline !text-sm w-full"
              />
            </label>
          </div>

          <div className="flex flex-col gap-2">
            <span className={LABEL}>
              Предметы ({o.reward_items.length}/{QUEST_REWARD_OPTION_ITEMS_MAX})
            </span>
            <RewardItemRows
              items={o.reward_items}
              onChange={(reward_items) => update(idx, { reward_items })}
            />
          </div>
        </div>
      ))}

      {options.length < QUEST_REWARD_OPTIONS_MAX && (
        <button
          type="button"
          onClick={addOption}
          className="text-sm text-site-blue hover:text-white transition-colors self-start"
        >
          {options.length === 0 ? '+ Добавить выбор награды (2 варианта)' : '+ Добавить вариант'}
        </button>
      )}
    </div>
  );
};

export default QuestRewardOptionsEditor;
