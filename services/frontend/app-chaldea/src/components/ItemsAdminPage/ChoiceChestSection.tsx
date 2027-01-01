import { ArrowDown, ArrowUp, Gift, X } from "lucide-react";
import ItemPicker, { type PickedItem } from "../Admin/AdminActivities/ItemPicker";
import type { ChoiceOptionAdmin } from "../../api/choiceChest";

/*
  FEAT-278 — «Сундук с выбором» of a misc item: the variants (by item id, with a quantity). The player opens the
  chest and takes ONE of them. Neither the chest nor its variants may have a «Тираж» (the server refuses both).
*/

export const CHOICE_CHEST_MIN_OPTIONS = 2;
export const CHOICE_CHEST_MAX_OPTIONS = 20;
export const CHOICE_OPTION_MAX_QUANTITY = 100;
export const CHOICE_CHEST_HINT =
  "Игрок нажимает «Открыть», видит карточки всех вариантов и забирает один — сундук исчезает. Можно взять и то, " +
  "что его классу не подходит (например, на продажу); уровень выбор не ограничивает. Неоткрытый сундук — обычный " +
  "предмет: продаётся, передаётся, хранится.";

const labelText = "text-white/50 text-xs font-medium uppercase tracking-[0.06em]";

/** Only a misc item is a chest; the variants are sent for a chest only (an empty list for the rest). */
export const choiceChestPayload = (item: Record<string, unknown>): Record<string, unknown> => {
  const isChest = item.item_type === "misc" && Boolean(item.is_choice_chest);
  const rows = Array.isArray(item.choice_options) ? (item.choice_options as ChoiceOptionAdmin[]) : [];
  return {
    is_choice_chest: isChest,
    choice_options: isChest
      ? rows.map((row) => ({ item_id: Number(row.item_id), quantity: Math.max(1, Math.round(Number(row.quantity) || 1)) }))
      : [],
  };
};

/** The server's checks, said before the request (null = fine). */
export const choiceChestProblem = (item: Record<string, unknown>, ownId?: number): string | null => {
  if (item.item_type !== "misc" || !item.is_choice_chest) return null;
  const rows = Array.isArray(item.choice_options) ? (item.choice_options as ChoiceOptionAdmin[]) : [];
  const maxCopies = item.max_copies;
  if (maxCopies !== null && maxCopies !== undefined && String(maxCopies).trim() !== "") {
    return "У сундука с выбором не может быть тиража — очистите поле «Тираж»";
  }
  if (rows.length < CHOICE_CHEST_MIN_OPTIONS || rows.length > CHOICE_CHEST_MAX_OPTIONS) {
    return `В сундуке с выбором должно быть от ${CHOICE_CHEST_MIN_OPTIONS} до ${CHOICE_CHEST_MAX_OPTIONS} вариантов`;
  }
  if (ownId !== undefined && rows.some((row) => row.item_id === ownId)) return "Сундук не может лежать сам в себе";
  const limited = rows.find((row) => row.max_copies !== null && row.max_copies !== undefined);
  if (limited) return `В сундуке не может лежать предмет с тиражом: «${limited.name ?? `#${limited.item_id}`}»`;
  const badQuantity = rows.find((row) => {
    const q = Number(row.quantity);
    return !Number.isInteger(q) || q < 1 || q > CHOICE_OPTION_MAX_QUANTITY;
  });
  if (badQuantity) return `Количество варианта — от 1 до ${CHOICE_OPTION_MAX_QUANTITY}`;
  return null;
};

interface ChoiceChestSectionProps {
  enabled: boolean;
  options: ChoiceOptionAdmin[];
  /** Id of the edited item — a chest can't hold itself */
  ownId?: number;
  onToggle: (enabled: boolean) => void;
  onChange: (options: ChoiceOptionAdmin[]) => void;
}

const ChoiceChestSection = ({ enabled, options, ownId, onToggle, onChange }: ChoiceChestSectionProps) => {
  const full = options.length >= CHOICE_CHEST_MAX_OPTIONS;

  const add = (picked: PickedItem | null) => {
    if (!picked || full) return;
    if (options.some((row) => row.item_id === picked.id)) return;
    // The picker shows no limit: a limited pick is refused by the server with its name
    onChange([...options, { item_id: picked.id, quantity: 1, name: picked.name, image: picked.image ?? null }]);
  };

  const move = (index: number, delta: number) => {
    const next = [...options];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    onChange(next);
  };

  const setQuantity = (index: number, raw: string) =>
    onChange(options.map((row, i) => (i === index ? { ...row, quantity: raw === "" ? 0 : Number(raw) } : row)));

  return (
    <fieldset className="border border-white/10 rounded-card p-4 bg-white/[0.03] min-w-0">
      <legend className={`${labelText} px-2`}>Сундук с выбором</legend>
      <label className="flex items-center gap-3 mt-2">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => onToggle(e.target.checked)}
          className="w-5 h-5 accent-site-blue shrink-0"
        />
        <span className="text-sm text-white flex items-center gap-2">
          <Gift size={16} strokeWidth={1.8} className="text-gold shrink-0" />
          Это сундук с выбором
        </span>
      </label>

      {enabled && (
        <div className="flex flex-col gap-3 mt-4 min-w-0">
          <p className="text-white/40 text-xs leading-snug">{CHOICE_CHEST_HINT}</p>

          {options.length === 0 ? (
            <p className="text-white/50 text-sm">
              Вариантов пока нет — добавьте от {CHOICE_CHEST_MIN_OPTIONS} до {CHOICE_CHEST_MAX_OPTIONS}.
            </p>
          ) : (
            <ul className="flex flex-col gap-2 min-w-0">
              {options.map((row, index) => {
                const limited = row.max_copies !== null && row.max_copies !== undefined;
                const self = ownId !== undefined && row.item_id === ownId;
                return (
                  <li
                    key={row.item_id}
                    className="flex flex-wrap sm:flex-nowrap items-center gap-2 sm:gap-3 p-2 rounded-card border border-white/10 min-w-0"
                  >
                    <span className="text-white/40 text-xs w-5 text-center shrink-0">{index + 1}</span>
                    {row.image ? (
                      <img src={row.image} alt="" className="w-9 h-9 object-contain shrink-0" />
                    ) : (
                      <span className="w-9 h-9 shrink-0 flex items-center justify-center text-white/30">?</span>
                    )}
                    <span className="flex flex-col min-w-0 flex-1 basis-32">
                      <span className="text-white text-sm truncate">{row.name ?? `Предмет #${row.item_id}`}</span>
                      <span className="text-white/40 text-xs">#{row.item_id}</span>
                      {(limited || self) && (
                        <span className="text-site-red text-xs">
                          {self ? "Сундук не может лежать сам в себе" : "У предмета есть тираж — в сундук нельзя"}
                        </span>
                      )}
                    </span>
                    <label className="flex items-center gap-1.5 shrink-0">
                      <span className="text-white/50 text-xs">Кол-во</span>
                      <input
                        type="number"
                        min={1}
                        max={CHOICE_OPTION_MAX_QUANTITY}
                        step={1}
                        value={row.quantity || ""}
                        onChange={(e) => setQuantity(index, e.target.value)}
                        className="w-16 text-center bg-transparent border-b border-white/30 text-white text-sm outline-none focus:border-site-blue transition-colors"
                      />
                    </label>
                    <span className="flex items-center gap-1 shrink-0 ml-auto sm:ml-0">
                      <button
                        type="button"
                        onClick={() => move(index, -1)}
                        disabled={index === 0}
                        aria-label="Выше"
                        className="p-2 text-white/60 hover:text-gold disabled:opacity-30 transition-colors"
                      >
                        <ArrowUp size={16} />
                      </button>
                      <button
                        type="button"
                        onClick={() => move(index, 1)}
                        disabled={index === options.length - 1}
                        aria-label="Ниже"
                        className="p-2 text-white/60 hover:text-gold disabled:opacity-30 transition-colors"
                      >
                        <ArrowDown size={16} />
                      </button>
                      <button
                        type="button"
                        onClick={() => onChange(options.filter((_, i) => i !== index))}
                        aria-label="Убрать из сундука"
                        className="p-2 text-white/60 hover:text-site-red transition-colors"
                      >
                        <X size={16} />
                      </button>
                    </span>
                  </li>
                );
              })}
            </ul>
          )}

          {full ? (
            <p className="text-white/50 text-xs">В сундуке уже {CHOICE_CHEST_MAX_OPTIONS} вариантов — это максимум.</p>
          ) : (
            <div className="flex flex-col gap-1 min-w-0">
              <span className={labelText}>Добавить вариант</span>
              <ItemPicker value={null} onChange={add} placeholder="Найти предмет по названию…" />
            </div>
          )}
        </div>
      )}
    </fieldset>
  );
};

export default ChoiceChestSection;
