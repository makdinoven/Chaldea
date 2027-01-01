# FEAT-278: Сундук с выбором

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
Новый вид предмета — **сундук с выбором**. В админке у сундука есть список вложенных предметов (по id). Игрок в
инвентаре нажимает «Открыть», видит полные карточки всех вариантов, выбирает ОДИН и подтверждает: сундук исчезает,
выбранный предмет ложится в сумку — всё атомарно.

### Бизнес-правила (решения владельца)
- Выбрать можно ЛЮБОЙ вариант, в том числе тот, что класс/подкласс не может надеть (например, на продажу). Такие
  варианты помечены «Не подходит вашему классу — надеть не сможете» и требуют дополнительного подтверждения.
  Уровень выбор не ограничивает.
- Неоткрытый сундук — обычный предмет: продаётся, передаётся, хранится, выбрасывается; стакается по обычным правилам.
- Сундук можно положить куда угодно, где выдаются предметы: награды заданий, лут мобов и боссов, сундуки и комнаты
  данжей, мировые боссы, боевой пропуск. Особой логики не нужно — только ничего не сломать.
- У содержимого НЕТ тиража: админка отклоняет вложенный предмет с `max_copies` (FEAT-277) и `max_copies` у самого
  сундука. При открытии то же самое: если данные испорчены — отказ на русском, сундук остаётся.
- Учёт тиража FEAT-277 остаётся верным: строка сундука считается и удаляется как обычная.
- Неопознанность (FEAT-272): сундук не снаряжение, неопознанным не бывает; выданный из него предмет — опознанный.
- Бой и расходники не затронуты: сундук не используется в бою и не кладётся в быстрые слоты.

### UX / Пользовательский сценарий
1. Игрок щёлкает по сундуку в сумке → «Открыть».
2. Окно с карточками вариантов; игрок выбирает один → «Забрать» (для неподходящего — «Да, забрать»).
3. Тост «Вы открыли «…» и получили: …», сундук −1, предмет в сумке.

### Edge Cases
- Два одновременных открытия последнего сундука → выдача ровно одна, второй запрос — 404.
- Чужой сундук / не сундук / варианта нет в сундуке → отказ, сундук на месте.
- Вариант получил тираж в обход админки → 409, сундук на месте.

---

## 2. Analysis Report (in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| inventory-service | migration, model, schemas, new module, endpoints, guards | `alembic/versions/046_choice_chest.py`, `models.py`, `schemas.py`, `choice_chest.py`, `main.py`, `crud.py` |
| frontend | new modal, admin section, context menu, type line | see §4 |

### Grant paths checked
Every path that hands out items (locations quest rewards / NPC gifts, battle-service mob & boss loot, dungeon-service
chests / rooms / group loot, battle-pass rewards, admin issue) goes through inventory-service
`POST /inventory/internal/characters/{id}/items` (or the admin twin) by `item_id` — a chest is an ordinary `misc` item
there: stacks by `max_stack_size`, `as_loot` never makes `misc` unidentified, `check_copies` skips it (no limit).
No service inserts into `character_inventory` directly except a move in locations `houses.py`. Only the dungeon
generator (FEAT-177) picks random `misc` items from the catalogue — a chest may land in a generated draft.

### DB Changes
- `items.is_choice_chest BOOL NOT NULL DEFAULT 0`; table `item_choice_options` (FK CASCADE both ways, unique
  chest+variant). No `item_type` ENUM change. Migration `046_choice_chest` (after FEAT-279's 045), idempotent, reversible.

### Risks
- MySQL REPEATABLE READ lost update on the stack the pick lands on — found live, fixed with `FOR UPDATE` in
  `choice_chest._place_in_bag`. The generic grant path has the same shape (added to `docs/ISSUES.md`).

---

## 3. Architecture Decision (in English)

### API Contracts
- `GET /inventory/{character_id}/choice-chest/{inventory_item_id}` (JWT, own character) →
  `{inventory_item_id, chest: Item, options: [{item_id, quantity, fits_class, item: Item}]}`.
- `POST /inventory/{character_id}/choice-chest/{inventory_item_id}/open` `{item_id}` →
  `{success, message, chest_item_id, item_id, item_name, quantity, fits_class}`.
  Errors: 404 no row / foreign, 400 not a chest / variant not in chest / in battle / gathering, 409 bad data (limit) /
  bag closed (dungeon).
- Item editor: `ItemCreate.is_choice_chest`, `ItemCreate.choice_options: [{item_id, quantity}]` (replace-all, omitted =
  kept); `ItemAdminRead.choice_options` (editor-only).

### Security Considerations
- Player routes: JWT + `verify_character_ownership`; the row is matched by id AND character.
- Editor: existing `items:create` / `items:update` / `items:read` permissions.
- Atomicity: chest row and target stacks `SELECT … FOR UPDATE`, one commit.

### Frontend Components
- `ChoiceChestModal` (new), `ChoiceChestSection` (new), `api/choiceChest.ts` (new); hooks in `ItemContextMenu`,
  `ItemForm`, `ItemTypeLine`, `InventoryDndContext`, `profileSlice` (type field).

---

## 4. Tasks

| # | Description | Agent | Status | Files |
|---|-------------|-------|--------|-------|
| 1 | Migration, model, schemas, `choice_chest.py`, endpoints, use/equip guards | Backend Developer | DONE | inventory-service |
| 2 | Open modal, context menu, admin section, type line | Frontend Developer | DONE | frontend |
| 3 | Tests: admin validation, open, race/locking, foreign/invalid, wrong class, accounting, migration | QA Test | DONE | `tests/test_feat278_choice_chest.py` |
| 4 | Review | Reviewer | TODO | all |

---

## 5. Review Log

Independent review (Reviewer, 2027-01-01) — **PASS** (with the follow-ups below fixed in the review).
- Checked OK: open is one transaction (chest row `FOR UPDATE` + `populate_existing`, −1 / delete, pick placed, one
  commit; HTTPException → rollback, chest kept); no double grant / lost quantity; FEAT-277 accounting (chest and
  variants can never be limited — schema 422 on the body, 400 on the stored state, variant-side 400 naming the chest;
  open refuses bad data with 409); wrong-class pick allowed (`fits_class` is a hint, the UI asks once more with
  «Да, забрать»); `use_item` 400, fast slot 400 + `getCompatibleSlots` returns []; grant paths treat it as a plain
  misc item (identified, stacks); migration 046 idempotent, reversible, single head; player routes JWT + ownership,
  row matched by id AND character; frontend — TS, Tailwind, no `React.FC`, design-system classes, Russian toasts.
- Live (dev MySQL + Chrome, character 763): admin create refused with a limit / with one variant; PUT `max_copies` on a
  variant → 400 naming the chest; opened a chest from the bag in the modal (toast, item in the bag); 4 parallel opens of
  a stack of 2 → 200, 200, 404, 404, potions +6 exactly; 12 parallel common grants of +2 → +24 exactly. Test item and
  rows deleted, inventory restored.
- Fixed in review — dungeon generator could pick a chest: `_GEN_ITEMS_SQL` now has `is_choice_chest = 0`
  (dungeon-service `crud.py`; test `test_catalog_leaves_out_unique_recipes_and_choice_chests`). No other service
  samples items from the catalogue at random (battle-pass activities, caravans, markets use explicit ids / groups).
- Fixed in review — ISSUES entry «lost update on the stack» (common grant path): new `crud.lock_open_stacks` (plain
  probe → `FOR UPDATE` by primary key with `populate_existing`, record locks only, so two grants that both insert do
  not deadlock on gap locks; `db.flush()` first because autoflush is off). Used by `main._add_item_to_inventory_core`,
  `crud._add_items_to_inventory` (trade, craft, refine, backpack, house storage, shop) and `choice_chest._place_in_bag`.
  Tests: `tests/test_grant_stack_lock.py` (7). ISSUES entry removed.
- Residual: a pure UI check of the «Не подходит вашему классу» confirmation was not done live (no wrong-class variant on
  the dev character); it is covered by the tests and the code path is a local state toggle.

---

## 6. Logging

```
[LOG] 2027-01-01 — PM: фича создана по готовому дизайну владельца
[LOG] 2027-01-01 — Backend Dev: миграция 046_choice_chest, модуль choice_chest.py, эндпоинты просмотра и открытия
[LOG] 2027-01-01 — QA: 38 тестов FEAT-278, весь inventory-service — 2943 passed, 1 skipped
[LOG] 2027-01-01 — Backend Dev: живой прогон на MySQL поймал потерю начисления при параллельном открытии — исправлено блокировкой стопок
[LOG] 2027-01-01 — Backend Dev: обнаружен баг (та же потеря в общем пути выдачи), добавлен в ISSUES.md
[LOG] 2027-01-01 — Frontend Dev: окно выбора, блок в админке; tsc и build проходят; проверено в Chrome на 1568px и 360px
[LOG] 2027-01-01 — Reviewer: генератор данжей больше не берёт сундуки с выбором (фильтр в выборке каталога) + тест
[LOG] 2027-01-01 — Reviewer: баг исправлен — потеря количества при параллельных выдачах (блокировка стопок в общем пути выдачи), удалён из ISSUES.md; 7 тестов
[LOG] 2027-01-01 — Reviewer: живая проверка на MySQL и в Chrome, тестовые данные удалены; вердикт PASS
```

---

## 7. Completion Summary

_(filled on close)_
