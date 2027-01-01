import { useEffect, useState } from "react";
import { fetchCharactersList } from "../../api/charactersPublic";
import { COPIES_EXHAUSTED_CODE, fetchItems, issueItem } from "../../api/items";
import type { ApiError } from "../../api/client";
import useDebounce from "../../hooks/useDebounce";
import toast from "react-hot-toast";
import { itemGrantErrorMessage } from "../../api/errors";
import ModalShell from "../CommonComponents/ModalShell/ModalShell";
/** The modal only needs the id and name of an item (FEAT-210: list rows are slim). */
interface IssuableItem {
  id: number;
  name: string;
}

/* ── Types ── */

interface Character {
  id: number;
  name: string;
}

interface IssueItemModalProps {
  open: boolean;
  onClose: () => void;
  initialItem?: IssuableItem | null;
}

/** Max characters per search (the list endpoint caps page_size at 100) */
const CHARACTER_SEARCH_LIMIT = 100;

/* ── Component ── */

const IssueItemModal = ({ open, onClose, initialItem }: IssueItemModalProps) => {
  const [itemQ, setItemQ] = useState("");
  const [charQ, setCharQ] = useState("");
  const [items, setItems] = useState<IssuableItem[]>([]);
  const [chars, setChars] = useState<Character[]>([]);
  const [selectedItem, setSelectedItem] = useState<IssuableItem | null>(initialItem || null);
  const [selectedChar, setSelectedChar] = useState<Character | null>(null);
  const [qty, setQty] = useState(1);
  const [issuing, setIssuing] = useState(false);
  /** Inline copy of the last failure — the toast alone can be missed. */
  const [issueError, setIssueError] = useState<string | null>(null);

  const debItem = useDebounce(itemQ);
  const debChar = useDebounce(charQ);

  /* Fetch items */
  useEffect(() => {
    if (!open) return;
    fetchItems(debItem)
      .then(setItems)
      .catch((e: Error) => toast.error(e.message || "Не удалось загрузить предметы"));
  }, [debItem, open]);

  /* Preselected item */
  useEffect(() => {
    if (open) setSelectedItem(initialItem || null);
  }, [open, initialItem]);

  /* Fetch characters — `/characters/list` is paginated: search by name on the server */
  useEffect(() => {
    if (!open) return;
    fetchCharactersList({ q: debChar.trim() || undefined, page_size: CHARACTER_SEARCH_LIMIT })
      .then((res) => setChars(res.items))
      .catch((e: Error) => toast.error(e.message || "Не удалось загрузить персонажей"));
  }, [open, debChar]);

  const visibleChars = chars;

  const give = async () => {
    if (!selectedChar || !selectedItem) return;
    setIssuing(true);
    setIssueError(null);
    try {
      try {
        await issueItem(selectedChar.id, selectedItem.id, qty);
      } catch (first: unknown) {
        // FEAT-277: a limited item at its «Тираж» — the admin may still grant it, after confirming
        if ((first as ApiError)?.code !== COPIES_EXHAUSTED_CODE) throw first;
        const reason = first instanceof Error ? first.message : "Тираж предмета исчерпан";
        if (!window.confirm(`${reason}.\n\nВыдать всё равно, сверх тиража?`)) {
          setIssueError(reason);
          return;
        }
        await issueItem(selectedChar.id, selectedItem.id, qty, true);
      }
      toast.success(`Предмет «${selectedItem.name}» выдан персонажу «${selectedChar.name}»`);
      onClose();
    } catch (e: unknown) {
      // FEAT-167: the grant route is now behind `items:update`, so 401/403 are
      // expected outcomes and must be explained in Russian, never swallowed.
      const msg = itemGrantErrorMessage(e);
      setIssueError(msg);
      toast.error(msg);
    } finally {
      setIssuing(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Выдать предмет"
      size="sm"
      footer={
        <>
          <button
            className="btn-blue w-full sm:w-auto !text-base !px-6 !py-2"
            onClick={give}
            disabled={!selectedChar || !selectedItem || issuing}
          >
            {issuing ? "Выдаём…" : "Выдать"}
          </button>
          <button
            className="btn-line w-full sm:w-auto !px-6"
            onClick={onClose}
          >
            Отмена
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {/* ── Item search ── */}
        <div className="flex flex-col gap-2">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Поиск предмета
          </span>
          <input
            className="input-underline"
            placeholder="Название предмета"
            value={itemQ}
            onChange={(e) => setItemQ(e.target.value)}
          />
          <ul className="flex flex-col max-h-[180px] overflow-auto gold-scrollbar border border-white/10 rounded-card">
            {items.map((i) => (
              <li
                key={i.id}
                className={`px-4 py-2.5 cursor-pointer text-sm transition-colors duration-200 ${
                  selectedItem?.id === i.id
                    ? "bg-site-blue/25 text-white"
                    : "text-white/70 hover:bg-white/[0.07]"
                }`}
                onClick={() => setSelectedItem(i)}
              >
                {i.name}{" "}
                <span className="text-white/40">(id {i.id})</span>
              </li>
            ))}
            {items.length === 0 && (
              <li className="px-4 py-2.5 text-sm text-white/30">Ничего не найдено</li>
            )}
          </ul>
        </div>

        {/* ── Character search ── */}
        <div className="flex flex-col gap-2">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Поиск персонажа
          </span>
          <input
            className="input-underline"
            placeholder="Имя персонажа"
            value={charQ}
            onChange={(e) => setCharQ(e.target.value)}
          />
          <ul className="flex flex-col max-h-[180px] overflow-auto gold-scrollbar border border-white/10 rounded-card">
            {visibleChars.map((c) => (
              <li
                key={c.id}
                className={`px-4 py-2.5 cursor-pointer text-sm transition-colors duration-200 ${
                  selectedChar?.id === c.id
                    ? "bg-site-blue/25 text-white"
                    : "text-white/70 hover:bg-white/[0.07]"
                }`}
                onClick={() => setSelectedChar(c)}
              >
                {c.name}{" "}
                <span className="text-white/40">(id {c.id})</span>
              </li>
            ))}
            {visibleChars.length === 0 && (
              <li className="px-4 py-2.5 text-sm text-white/30">Ничего не найдено</li>
            )}
          </ul>
        </div>

        {/* ── Quantity ── */}
        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Количество
          </span>
          <input
            type="number"
            min={1}
            value={qty}
            onChange={(e) => setQty(+e.target.value)}
            className="input-underline w-24"
          />
        </label>

        {/* ── Error ── */}
        {issueError && (
          <p
            role="alert"
            className="text-site-red text-sm leading-snug break-words rounded-card border border-site-red/30 bg-site-red/10 px-3 py-2"
          >
            {issueError}
          </p>
        )}
      </div>
    </ModalShell>
  );
};

export default IssueItemModal;
