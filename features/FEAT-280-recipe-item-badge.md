# FEAT-280: Значок результата на иконке предмета-рецепта

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2027-01-01 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Предметы-рецепты (FEAT-276, на проде id 2043–2495) скоро получат ~25 общих картинок — свиток или книга на профессию
и качество. Чтобы рецепты всё равно различались, в правом нижнем углу иконки рецепта показывается маленькая иконка
предмета, который он создаёт (~40 % размера, тёмная скруглённая подложка, тонкая рамка, читаемо в мелких ячейках).

---

## 2–5. Technical (English)

- **Link:** `items.blueprint_recipe_id → recipes.result_item_id → items.image / items.name`.
- **Backend (inventory-service):** `Items.recipe_result_image` / `recipe_result_name` as correlated scalar subquery
  `column_property`s (`models._recipe_result_column`) — loaded in the same SELECT as the item, no N+1, no schema change,
  no migration. Exposed in `schemas.Item` and `AuctionItemInfo` (+ both auction dict builders in `crud.py`).
- **Backend (locations-service):** `crud.get_npc_shop_items_player` resolves results with one batched query
  `crud.get_recipe_results` (run only when a recipe is on sale — a JOIN broke 83 tests whose SQLite fixtures lack `recipes`);
  `NpcShopItemPublicRead` and `NpcShopItemPreview` carry the two fields; `_SHOP_SUBCLASS_KEYS` normalises them for mocks.
- **Frontend:** `CommonComponents/RecipeResultBadge.tsx` (+ `recipeResultTitle`), used in `ItemCell`, `ItemArtwork`
  (item detail, shop preview, auction lot detail), `NpcShopModal` (buy + sell tabs), `AuctionListingCard`.
- **Skipped:** `ItemSlot` (backpack strip, dungeon inventory), location loot, quest/chest rewards, trade window,
  fast slots / battle, auction «my listings» and storage tabs.
- **Tests:** `inventory-service/app/tests/test_feat280_recipe_result_badge.py` (5 tests, incl. one-statement check);
  `locations-service/app/tests/test_econ_locations_flows.py::test_shop_window_carries_recipe_result`.

---

## 6. Logging (Russian)

[LOG] 2027-01-01 12:00 — Backend Dev: связь рецепт → результат найдена (blueprint_recipe_id → recipes.result_item_id)
[LOG] 2027-01-01 12:20 — Backend Dev: в inventory-service добавлены поля recipe_result_image/name (подзапросы в том же SELECT, без N+1), в витрину торговца — один пакетный запрос get_recipe_results
[LOG] 2027-01-01 12:40 — Backend Dev: тесты написаны, inventory-service 2955 passed
[LOG] 2027-01-01 13:00 — Frontend Dev: компонент RecipeResultBadge, подключён в инвентаре, окне предмета, магазине и аукционе; tsc и build прошли
[LOG] 2027-01-01 13:20 — Frontend Dev: проверено вживую на localhost (инвентарь Ашари 763, окно предмета, API витрины и превью); тестовые данные убраны
[LOG] 2027-01-01 14:30 — Backend Dev: JOIN в витрине ронял 83 теста locations (в SQLite-фикстурах нет recipes) — заменён на отдельный пакетный запрос только при рецептах в продаже
