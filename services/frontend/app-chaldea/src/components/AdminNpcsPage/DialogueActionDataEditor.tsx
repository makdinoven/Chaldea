import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { useCurrency } from '../../hooks/useCurrency';

/*
  FEAT-218 (R14): every dialogue action now runs on the server, so each one
  needs its parameters. This editor shows the fields of the chosen action and
  `actionDataProblem` checks them before the tree is saved (the server checks
  them again and answers 422 in Russian).
*/

export type ActionData = Record<string, unknown> | null;

/** Bounds from FEAT-218 §3.3 (the server enforces the same). */
export const ACTION_LIMITS = {
  itemQuantityMax: 100,
  amountMax: 100_000,
  healPriceMax: 1_000_000,
} as const;

interface QuestOption {
  id: number;
  title: string;
}

interface Props {
  actionType: string;
  data: ActionData;
  onChange: (data: ActionData) => void;
  /** Quests of this NPC: `give_quest` may hand out only those. */
  npcQuests: QuestOption[];
  npcQuestsError: string | null;
}

const num = (data: ActionData, key: string): number | null => {
  const v = data?.[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
};

const DIGITS_RE = /^\d*$/;

const labelCls = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const hintCls = 'text-white/55 text-xs leading-snug';

/** A whole-number input; empty text means `null`. */
const NumberField = ({
  label,
  value,
  onChange,
  placeholder,
  hint,
}: {
  label: string;
  value: number | null;
  onChange: (v: number | null) => void;
  placeholder?: string;
  hint?: string;
}) => (
  <label className="flex flex-col gap-1 min-w-0 w-full sm:w-[180px]">
    <span className={labelCls}>{label}</span>
    <input
      inputMode="numeric"
      value={value ?? ''}
      placeholder={placeholder}
      onChange={(e) => {
        const v = e.target.value.trim();
        if (!DIGITS_RE.test(v)) return;
        onChange(v === '' ? null : Number(v));
      }}
      className="input-underline !text-sm w-full"
    />
    {hint && <span className={hintCls}>{hint}</span>}
  </label>
);

const PickerField = ({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) => (
  <div className="flex flex-col gap-1 min-w-0 w-full sm:w-[260px]">
    <span className={labelCls}>{label}</span>
    {children}
    {hint && <span className={hintCls}>{hint}</span>}
  </div>
);

const DialogueActionDataEditor = ({ actionType, data, onChange, npcQuests, npcQuestsError }: Props) => {
  const { forms } = useCurrency();
  const set = (patch: Record<string, unknown>) => onChange({ ...(data ?? {}), ...patch });

  switch (actionType) {
    case 'give_quest':
      return (
        <div className="flex flex-col gap-1 min-w-0 w-full sm:w-[260px]">
          <span className={labelCls}>Квест</span>
          <select
            value={num(data, 'quest_id') ?? ''}
            onChange={(e) => onChange(e.target.value ? { quest_id: Number(e.target.value) } : null)}
            className="input-underline !text-sm w-full"
          >
            <option value="" className="bg-site-dark text-white">Выберите квест...</option>
            {npcQuests.map((q) => (
              <option key={q.id} value={q.id} className="bg-site-dark text-white">
                {q.title}
              </option>
            ))}
          </select>
          {npcQuestsError ? (
            <span className="text-site-red text-xs">{npcQuestsError}</span>
          ) : npcQuests.length === 0 ? (
            <span className="text-site-red text-xs">У этого НПС нет квестов</span>
          ) : (
            <span className={hintCls}>Только квесты этого НПС; правила взятия — как у кнопки «Принять»</span>
          )}
        </div>
      );

    case 'open_shop':
      return <span className={hintCls}>Закрывает диалог и открывает магазин этого НПС. Настраивать нечего.</span>;

    case 'teleport':
      return (
        <PickerField label="Куда" hint="Бесплатно. Нельзя из боя, подземелья, тюрьмы; нельзя на палубу и в море">
          <EntityPicker kind="location" value={num(data, 'location_id')} onChange={(id) => onChange(id ? { location_id: id } : null)} />
        </PickerField>
      );

    case 'start_battle':
      return (
        <PickerField
          label="Моб"
          hint="Появится в локации НПС. Проиграл — можно повторить, но живой «вызванный» моб у персонажа один"
        >
          <EntityPicker
            kind="mob"
            value={num(data, 'mob_template_id')}
            onChange={(id) => onChange(id ? { mob_template_id: id } : null)}
          />
        </PickerField>
      );

    case 'train_skill':
      return (
        <PickerField label="Навык" hint="Если навык уже есть — игрок увидит «Вы уже владеете этим навыком»">
          <EntityPicker kind="skill" value={num(data, 'skill_id')} onChange={(id) => onChange(id ? { skill_id: id } : null)} />
        </PickerField>
      );

    case 'give_item':
      return (
        <div className="flex flex-col sm:flex-row sm:items-start gap-3 min-w-0 w-full">
          <PickerField label="Предмет" hint="Один раз на персонажа за эту реплику">
            <EntityPicker kind="item" value={num(data, 'item_id')} onChange={(id) => set({ item_id: id })} />
          </PickerField>
          <NumberField
            label="Количество"
            value={num(data, 'quantity')}
            placeholder="1"
            onChange={(v) => set({ quantity: v })}
            hint={`От 1 до ${ACTION_LIMITS.itemQuantityMax}`}
          />
        </div>
      );

    case 'give_gold':
      return (
        <NumberField
          label={`Сумма (${forms.genitive})`}
          value={num(data, 'amount')}
          onChange={(v) => onChange(v === null ? null : { amount: v })}
          hint={`Один раз на персонажа; из казны региона НПС. До ${ACTION_LIMITS.amountMax.toLocaleString('ru-RU')}`}
        />
      );

    case 'give_xp':
      return (
        <NumberField
          label="Опыт"
          value={num(data, 'amount')}
          onChange={(v) => onChange(v === null ? null : { amount: v })}
          hint={`Один раз на персонажа; без книг опыта. До ${ACTION_LIMITS.amountMax.toLocaleString('ru-RU')}`}
        />
      );

    case 'heal':
      return (
        <div className="flex flex-col sm:flex-row sm:items-start gap-3 min-w-0 w-full">
          <NumberField
            label={`Цена (${forms.genitive})`}
            value={num(data, 'price')}
            placeholder="0"
            onChange={(v) => set({ price: v ?? 0 })}
            hint="0 — бесплатно; плата уходит в казну региона НПС"
          />
          <NumberField
            label="Сколько лечит (HP)"
            value={num(data, 'amount')}
            placeholder="полностью"
            onChange={(v) => set({ amount: v })}
            hint="Пусто — до полного здоровья"
          />
        </div>
      );

    default:
      return null;
  }
};

/** Why this node's action cannot be saved yet (Russian), or null. */
export const actionDataProblem = (actionType: string, data: ActionData): string | null => {
  const n = (key: string) => num(data, key);
  const inRange = (v: number | null, min: number, max: number) => v !== null && Number.isInteger(v) && v >= min && v <= max;
  switch (actionType) {
    case 'give_quest':
      return n('quest_id') ? null : 'выберите квест';
    case 'teleport':
      return n('location_id') ? null : 'выберите локацию телепорта';
    case 'start_battle':
      return n('mob_template_id') ? null : 'выберите моба';
    case 'train_skill':
      return n('skill_id') ? null : 'выберите навык';
    case 'give_item':
      if (!n('item_id')) return 'выберите предмет';
      return inRange(n('quantity') ?? 1, 1, ACTION_LIMITS.itemQuantityMax)
        ? null
        : `количество — от 1 до ${ACTION_LIMITS.itemQuantityMax}`;
    case 'give_gold':
    case 'give_xp':
      return inRange(n('amount'), 1, ACTION_LIMITS.amountMax)
        ? null
        : `сумма — от 1 до ${ACTION_LIMITS.amountMax.toLocaleString('ru-RU')}`;
    case 'heal': {
      if (!inRange(n('price') ?? 0, 0, ACTION_LIMITS.healPriceMax)) {
        return `цена лечения — от 0 до ${ACTION_LIMITS.healPriceMax.toLocaleString('ru-RU')}`;
      }
      const amount = n('amount');
      return amount === null || amount >= 1 ? null : 'лечение — больше 0 или пусто (до полного)';
    }
    default:
      return null;
  }
};

/** The `action_data` the server expects (FEAT-218 §3.1 R14), with defaults filled in. */
export const normalizeActionData = (actionType: string, data: ActionData): ActionData => {
  const n = (key: string) => num(data, key);
  switch (actionType) {
    case 'give_quest':
      return { quest_id: n('quest_id') };
    case 'teleport':
      return { location_id: n('location_id') };
    case 'start_battle':
      return { mob_template_id: n('mob_template_id') };
    case 'train_skill':
      return { skill_id: n('skill_id') };
    case 'give_item':
      return { item_id: n('item_id'), quantity: n('quantity') ?? 1 };
    case 'give_gold':
    case 'give_xp':
      return { amount: n('amount') };
    case 'heal':
      return { price: n('price') ?? 0, amount: n('amount') };
    case 'open_shop':
      return {};
    default:
      return null;
  }
};

export default DialogueActionDataEditor;
