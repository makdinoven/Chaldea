import QuestEditor from "../AdminNpcsPage/QuestEditor";

/* FEAT-223: «Задание» tab of a saved item — the quest this item opens when read («Прочитать» in the inventory).
   The shared quest editor with an item source: it lists the quests linked to the item (one at most — an item
   opens one quest) and creates new ones with this item preselected. Saved by the editor itself, never by the
   item form; must be rendered OUTSIDE the item <form> (its buttons would submit it). */

interface ItemQuestTabProps {
  itemId: number;
  itemName: string;
  onDirtyChange?: (dirty: boolean) => void;
}

const ItemQuestTab = ({ itemId, itemName, onDirtyChange }: ItemQuestTabProps) => (
  <div className="flex flex-col gap-4 min-w-0">
    <p className="text-white/50 text-xs leading-snug">
      Игрок читает предмет в инвентаре («Прочитать») и видит текст записки и это задание. Текст записки — поле
      «Текст для чтения» на вкладке «Основное» (или «Текст записки» в редакторе задания). Один предмет открывает одно
      задание; одно задание может открываться несколькими предметами.
    </p>
    <QuestEditor embedded source={{ kind: "item", itemId, itemName }} onDirtyChange={onDirtyChange} />
  </div>
);

export default ItemQuestTab;
