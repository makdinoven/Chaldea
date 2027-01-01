import { useCallback, useEffect, useState } from "react";
import toast from "react-hot-toast";
import { fetchItemCopies, recountItemCopies } from "../../api/items";
import type { ItemCopies } from "../../api/items";

interface ItemCopiesCounterProps {
  itemId: number;
}

const errorText = (err: unknown, fallback: string) =>
  err instanceof Error && err.message.trim() ? `${fallback}: ${err.message}` : fallback;

/**
 * FEAT-277: read-only «в мире: X / N» under the «Тираж» field of a stored item.
 * The number is counted live by inventory-service (every bag, slot, chest, auction, ground and dungeon);
 * «Пересчитать» rebuilds the cached number players see on the item card.
 */
const ItemCopiesCounter = ({ itemId }: ItemCopiesCounterProps) => {
  const [copies, setCopies] = useState<ItemCopies | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      setCopies(await fetchItemCopies(itemId));
    } catch (err: unknown) {
      setError(errorText(err, "Не удалось узнать, сколько копий в мире"));
    }
  }, [itemId]);

  useEffect(() => {
    void load();
  }, [load]);

  const recount = async () => {
    setBusy(true);
    try {
      const rows = await recountItemCopies(itemId);
      const row = rows.find((r) => r.item_id === itemId);
      if (row) setCopies(row);
      toast.success("Копии пересчитаны");
    } catch (err: unknown) {
      const msg = errorText(err, "Не удалось пересчитать копии");
      setError(msg);
      toast.error(msg);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      {copies && (
        <span className="text-white/60">
          в мире: <span className="text-white">{copies.copies_in_world}</span>
          {" / "}
          {copies.max_copies ?? "∞"}
        </span>
      )}
      {error && (
        <span role="alert" className="text-site-red break-words">
          {error}
        </span>
      )}
      <button type="button" className="site-link text-xs" onClick={recount} disabled={busy}>
        {busy ? "Считаем…" : "Пересчитать"}
      </button>
    </div>
  );
};

export default ItemCopiesCounter;
