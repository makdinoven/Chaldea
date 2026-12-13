# FEAT-223: Задания из предметов и мест

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Серия «Источники заданий»: FEAT-222 доски (DONE) → **FEAT-223 предметы и места (этот файл)** → FEAT-224 персональные задания от ГМа.

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Ещё два источника заданий, кроме жителей и досок:
1. **Предмет** — записка, карта, окровавленное письмо. Игрок находит его (добыча с моба, сундук подземелья,
   покупка — существующие механики), нажимает «Прочитать» и получает предложение взять задание.
2. **Место** — игрок приходит в определённую локацию и «замечает» что-то: следы у колодца, раненого путника,
   объявление на двери. Ему предлагают задание.

Вся существующая механика заданий (требования, цепочки, этапы, развилки, сроки, провал, групповые, награды на выбор,
сдача из журнала / у жителя / у доски) работает без изменений.

### Бизнес-правила

**Задание из предмета**
- У предмета (шаблона предмета) может быть привязанное задание и **текст для чтения** (содержимое записки).
- В инвентаре у такого предмета есть действие **«Прочитать»**. Открывается окно в стиле пергамента: текст записки,
  ниже карточка задания (цели, награда, метки, «Провал, если…») и кнопка **«Взять задание»** (или «Пока нельзя
  взять» с замком и «Нужно: …», или статус «Задание уже взято / выполнено / провалено, можно взять снова …»).
- Настройка задания: **забирать ли предмет при взятии** (по умолчанию — да, записка «уходит» в задание).
  Если не забирать — предмет остаётся, но повторно взять то же задание нельзя по обычным правилам.
- Прочитать записку можно где угодно, поста не нужно. Брать задание — нельзя в бою, тюрьме и т.п. (как сейчас).
- Групповое задание из предмета берёт лидер отряда, читая записку (как на доске).
- Сдача — по настройке задания: из журнала, у жителя или у доски.
- Край для наград/репутации у задания из предмета — по месту сдачи (житель/доска), иначе по месту, где персонаж
  находится при сдаче.
- Один предмет — одно задание. Одно задание может быть привязано к нескольким предметам.

**Задание из места**
- Задание можно привязать к **локации** как «находку». Текст находки — короткая сцена («Вы замечаете…»).
- Когда персонаж оказывается в этой локации любым способом и задание ему доступно (требования, не взято, не
  выполнено/не на откате), на странице локации появляется блок **«Вы замечаете…»** с текстом сцены и
  кнопками **«Взять задание»** и **«Пройти мимо»**.
- В первый раз, когда находка стала доступна персонажу в локации, приходит уведомление (категория «Прогресс»):
  «В локации «…» вы что-то заметили».
- «Пройти мимо» скрывает находку для этого персонажа **до следующего прихода** в локацию.
- Поста не нужно (находка — это то, что персонаж увидел сам). Брать — нельзя в бою/тюрьме и т.п.
- Скрытые требования: можно настроить, чтобы находка была **невидима**, пока требования не выполнены (по умолчанию
  невидима — тайна не должна светиться замком).
- Групповое задание из места берёт лидер отряда.
- Край — край локации находки.
- Подземелья (комнаты) — не в этом этапе, позже отдельно.

### UX
1. Игрок открывает инвентарь, видит у записки «Прочитать» → окно-пергамент с текстом и заданием → «Взять задание».
2. Игрок приходит в локацию → сверху на странице локации блок «Вы замечаете…» (атмосферный, в стиле лора) →
   «Взять задание» или «Пройти мимо».
3. В журнале у такого задания: «Найдено: записка «…»» или «Найдено в локации «…»».

### Админка
- В редакторе задания источник: житель / доска / **предмет** / **место** (локация).
- Для предмета: выбрать предмет(ы), текст записки (хранится у предмета), «забирать предмет при взятии».
- Для места: выбрать локацию, текст сцены, «показывать, только когда требования выполнены».
- В редакторе предмета видно привязанное задание и текст чтения.

### Edge Cases
- Предмет с заданием продан/передан другому — новый владелец тоже может прочитать и взять.
- Задание удалено/выключено — «Прочитать» показывает только текст записки, без задания.
- Предмет забирается при взятии, но взятие сорвалось (ошибка) — предмет не должен пропасть.
- Находка в локации и персонаж уже взял задание — блока нет.

### Решения по умолчанию (PM — сообщить пользователю в итоговом отчёте)
- Предмет забирается при взятии — по умолчанию да, настраивается.
- Находка невидима до выполнения требований — по умолчанию да, настраивается.
- «Пройти мимо» — до следующего прихода в локацию.
- Для находки и записки пост не нужен.
- Комнаты подземелий — позже.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

All paths relative to `services/`. LS = `locations-service/app/`, INV = `inventory-service/app/`, FE = `frontend/app-chaldea/src/`. Line numbers = working tree with FEAT-222 uncommitted changes (2026-12-13).

### Affected Services

| Service | Type of changes | Files |
|---------|-----------------|-------|
| locations-service | `quests` source 'item' / 'place' (+ columns / mapping table), per-character discovery state, read/discover endpoints, accept branch (item take / place presence), arrival hook in the quest-event batch, anchor/region, admin validation + warnings, journal fields, notifications | LS `models.py`, `schemas.py`, `crud.py`, `main.py`, `quest_anchor.py`, `quest_requirements.py`, `quest_failure.py`, `reputation_read.py`, `quest_notify.py`, new migration `069_*` |
| inventory-service | only if the read text lives on the item template: `items.read_text` (nullable TEXT) in model / `ItemBase` / `Item` schema + migration `039_*` | INV `models.py:19-160`, `schemas.py:553` (`ItemBase`), `:954` (`Item`), `alembic/versions/039_*` |
| character-service | none — the arrival choke point already exists (`location_events.py`) and posts `visit_location` to locations-service | — |
| frontend | inventory «Прочитать» action + parchment modal; location page «Вы замечаете…» block; journal/history source texts; QuestEditor source block (item/place); item admin tab; location admin «Находки» | `components/ProfilePage/InventoryTab/ItemContextMenu.tsx`, `redux/slices/profileSlice.ts`, `components/pages/LocationPage/LocationPage.tsx` (+ new component), `components/pages/LocationPage/QuestBoardModal/BoardNoteDetail.tsx` (reuse), `components/ProfilePage/QuestsTab/QuestDetail.tsx`, `QuestHistoryList.tsx`, `components/AdminNpcsPage/QuestEditor.tsx`, `components/ItemsAdminPage/*`, `components/AdminLocationsPage/EditForms/EditLocationForm/*`, `types/quests.ts`, `api/questBoards.ts` (or new `api/questSources.ts`), `hooks/useWebSocket.ts` |
| user-service | none — no new permission needed (quest CRUD = `get_admin_user`; item read text via `items:update`, see §5) | — |

### Existing Patterns
- locations-service: async SQLAlchemy, ORM + raw `text()`, Pydantic v1, Alembic auto-migration (`alembic_version_locations`), idempotent migrations with `_tables/_columns/_index_names/_fk_names`, FK on existing tables MySQL-only, named FK-backing indexes; SQLite test fixtures built from `models.py` (every new column/table must be in models with `server_default`). Source/turn-in values are VARCHAR validated in Python (`quests.source_type VARCHAR(10)` — `'item'`/`'place'` fit, no migration for the value itself).
- inventory-service: sync SQLAlchemy, Alembic (`alembic_version_inventory`), head `038_item_op_receipts` (INV `alembic/versions/038_item_op_receipts.py:26-27`). `items` has many MySQL ENUMs (`item_type`, `item_rarity`, …, `models.py:28-41`); memory note + model comments (`:118`, `:91`): **new item fields must be VARCHAR/TEXT/BOOL, never ENUM** (ENUM change locks `items`). Admin item update is partial (`item_in.dict(exclude_unset=True)`, INV `main.py:482`) — a new optional field is not wiped by an old form.

### 1. Items

**Templates.** `items` (INV `models.py:19`, owned by inventory-service): `name` unique, `item_type` ENUM (`'scroll'`, `'misc'` are the natural types for notes/maps), `description Text` (`:42`, shown in tooltips/shops/`ItemDetailModal` — **not** suitable for a secret note body), no readable-text or quest field exists (grep `read_text|readable|lore_text`: none). Character stacks: `character_inventory` (`:307`, bag only; equipped / fast slots / backpack `character_backpack` `:323` / house storage are separate tables).

**Inventory UI.** Player bag = `ProfilePage/InventoryTab/` (`ItemGrid`, `ItemCell`, `ItemDetailModal`); actions are built in `ItemContextMenu.tsx:134-490` `getActions(inventoryItem)` → `MenuAction{label, handler}` list: Описание (`:141`), Опознать, Починить, Заточить, Гнёзда, Снять/Надеть, Съесть, В рюкзак, Использовать (`:326/:349`), «Вернуться домой» (`:366`, a flag-driven special dialog — `isHomeTeleportScroll(item)` → `HomeTeleportModal` — **the exact precedent for «Прочитать»**: a flag on the item template + own modal), Изучить (recipe, `:377`), Выбросить, Удалить, Бросить на локацию, Продать. Item payload type `ItemData` / `InventoryItem` in `redux/slices/profileSlice.ts:~20-102`, loaded from `GET /inventory/{character_id}/items` (`profileSlice.ts:513`, INV `main.py:592`, `List[schemas.CharacterInventory]` with nested `Item`). The same menu is also mounted from `ProfilePage/CharacterTab/CharacterTab.tsx:3`; `DungeonPage/DungeonInventory.tsx` has its own action list (out of scope unless wanted).

**How locations-service reads / takes items today (reuse):**
- Read bag by SQL on the shared DB: `crud.get_bag_quantities` (LS `crud.py:5720`), collect counting `crud.py:6404-6415`, requirement kind `has_item` (`quest_requirements.py:19, :467`, bag only). Item names/images: `crud.get_item_infos` (`crud.py:6372`).
- Take: `main._take_items_from_bag(session, character_id, operation_key, items)` (LS `main.py:4617-4649`) → INV `POST /inventory/internal/characters/{id}/items/take` (INV `main.py:742-776`, X-Internal-Token, all-or-nothing, bag only, **exactly-once per `operation_key`**, replay → `replayed: true`, shortage → 409 `shortages` → LS 400 «Не хватает предметов: …»). Keys: `collect_take_key` (`crud.py:9444`), `deliver_take_key` (`:9453`).
- Give back: `POST /inventory/internal/characters/{id}/items` with `operation_key` (used by `_deliver_reward_grants`, `main.py:4667-4705`; refund of a lost deliver race `_refund_delivery` `main.py:4652` via `reward_grants` rows keyed by `character_quest_id`). Compensation precedent without a quest row: NPC shop `_refund` (`main.py:3777-3840`).
- `accept_quest` **commits inside** (`crud.py:8980-9024`, solo; party `_accept_party_quest` `:9027`). So «take item + accept» cannot be one DB transaction. Safe orders: (a) preflight (`_take_block` `crud.py:8896` + bag check) → take with a stable key → `accept_quest`; on any accept exception → give the item back with a derived refund key (must not lose the item — brief edge case); or (b) accept → take; on shortage delete the just-created row. (a) mirrors existing take-then-compensate code and keeps `accept_quest` untouched; recommended. Note the take only sees the **bag** — a note in a fast slot/backpack cannot be "consumed"; reading should require the item in the bag (or the read endpoint reports «Положите записку в сумку»).

**Where the item→quest link + read text should live — options:**

| Option | Pros | Cons |
|---|---|---|
| A. On `items` (inventory-owned): `read_text TEXT NULL` + `quest_id INT NULL` | item payload already reaches the inventory UI → «Прочитать» shown with zero extra calls (like `is_home_teleport`); item editor edits it in its own form; read text survives quest deletion | quest link owned by inventory while all quest logic is in locations (cross-service ownership, no FK, dangling ids on quest delete); quest editor (locations) would write `items.quest_id` (ownership breach) or call inventory admin API; inventory migration on the big ENUM-heavy table (ADD COLUMN nullable is fine in MySQL 8, but it is still `items`) |
| B. All in locations: `quest_item_sources(item_id PK, quest_id FK→quests CASCADE, read_text)` | quest domain stays in one service, FK + cascade, quest editor saves natively, one migration in one service | inventory UI needs an extra call to know which items are readable; read text dies with the quest (brief: «задание удалено — Прочитать показывает только текст» → needs `quest_id` nullable / SET NULL, i.e. the row outlives the quest); item editor shows it via a locations call |
| **C. Hybrid (recommended)**: `items.read_text TEXT NULL` (inventory — an item property, a note may be readable even without a quest; brief: «текст записки хранится у предмета») + locations-owned link `quest_source_items(quest_id FK CASCADE, item_id, UNIQUE(item_id))` («один предмет — одно задание; одно задание — несколько предметов») + `quests.consume_source_item BOOL DEFAULT 1` | each service owns its data; «Прочитать» visible from the item payload (`read_text` non-empty); deleting/disabling the quest leaves the text; locations validates `item_id` existence by SQL (`SELECT id FROM items`, as in `crud.py:4965`) | two migrations (inventory 039 + locations 069); the quest editor writes the read text through inventory's `PUT /inventory/admin…/items/{id}` (`items:update`, INV `main.py:467`) or the item editor owns the text and the quest editor only shows it; an item with a quest but empty `read_text` must still show «Прочитать» → either require text when linking, or expose a `has_quest` flag (inventory can't know it without reading `quest_source_items` by SQL) |

### 2. Places

**Arrival detection — single choke point exists.** character-service `location_events.py` (FEAT-218 R10): an ORM `set` listener on `Character.current_location_id` (`:82-97`, players only — NPC/mobs skipped) + `note_arrivals()` for raw-SQL writers (`:100`, caravan escorts), first-old/final-new per transaction, after-commit fire-and-forget POST of `visit_location` events (`build_events` `:181`, target_id = new location, only when it actually changed) to LS `POST /locations/quests/internal/auto-progress/batch` (`main.py:5270-5293` → `crud.process_quest_event_batch` `crud.py:9862-9907`). Every location write lives in character-service (locations-service moves go through `PUT /characters/internal/{id}/update_location`), so walk, move-and-post, fast travel/teleport, ships/sea pass, caravans, party moves, guards→jail are all covered. **This batch handler is the place for a «place discovery» hook** (one `visit_location` event = one arrival). Caveats: fire-and-forget (a lost POST = a lost arrival — acceptable for "reset dismissal"/"notify"), runs after the move commit (slight delay), no event when the final location equals the start one.
- The "left location" cleanup (`/internal/character-left-location`, LS `main.py:5969`, `expire_action_gates` `crud.py:1511`) is **not** universal: called only from teleport (`character-service/crud.py:3996`, `main.py:969`), sea pass (`sea_pass.py:946`) and LS move paths (`main.py:1850, :2094`) — don't base «до следующего прихода» on it.
- **No per-character arrival timestamp exists** (`characters` has only `current_location_id`, character-service `models.py:63`; `arrived_at`/`last_moved_at` belong to caravans/ships). «Пройти мимо до следующего прихода» therefore needs new locations-owned state: e.g. `character_quest_discoveries(character_id, quest_id, notified_at NULL, dismissed_at NULL, PK(character_id, quest_id))` and the arrival hook clears `dismissed_at` for (character, place quests of that location) — or stores `character_location_arrivals(character_id PK, location_id, arrived_at)` and dismissal = `dismissed_at > arrived_at`. Clearing in the hook is simpler and keeps reads cheap.

**Location page data.** `GET /locations/{id}/client/details?character_id=` (LS `main.py:~1462-1509`) → `crud.get_client_location_details` (`crud.py:2708-2896`), public payload, + `boards` via `client_location_boards` (`:2849, :2898`). It already resolves an owned viewer (`faction_read.owned_character`, `main.py:1504`) but the payload is otherwise character-agnostic; FEAT-222 put character-specific board data in separate endpoints (`GET /{location_id}/boards?character_id=`, `require_private_access`). Same approach recommended: `GET /locations/{location_id}/discoveries?character_id=` → [{quest card via `_quest_cards`, scene_text}] (owner/staff only, `_refresh_quests` first), + `POST /locations/quests/{id}/dismiss` (`character_id`).
- Frontend: `LocationPage.tsx` (1328 lines) loads details at `:193`; `isCharacterHere` `:758`; the top area has banners/alerts gated by `isCharacterHere && character?.id` (`PendingInvitationsPanel`/`PendingPartyInvitesPanel` `:904-909`) before `ShipDeckHeader`/`DockedShips`/`LocationHeader` (`:915-946`). A «Вы замечаете…» block fits right after those alert panels (top of page, own fetch, hidden when empty), styled with DESIGN-SYSTEM §16 lore surfaces (`book-page`, `lore-body`, `paper.png`). Refresh it on `QUEST_UPDATED_EVENT` (`types/quests.ts:243`) and after location change.

### 3. FEAT-222 source logic — every place that switches on `source_type` (must learn 'item' / 'place')

| Place | Current behaviour | Needed for item/place |
|---|---|---|
| LS `schemas.py:1886-1888` `QUEST_SOURCE_*`, `QUEST_SOURCES`; `:2012-2013` validator message «npc или board» | binary | add `QUEST_SOURCE_ITEM/PLACE`, message |
| LS `crud.py:7640-7661` admin list `source` filter (`QUEST_SOURCE_FILTERS = QUEST_SOURCES + ('none',)`; `none` = board without board) | auto-extends | `none` semantics per source (item quest w/o items, place quest w/o location) |
| LS `crud.py:7273-7305` `validate_quest_source` — `if npc: … ; else` **treats everything else as board** (requires `board_id`, customer, D13 deliver target) | **breaks**: item/place would be validated as board | explicit branches; D13 (`deliver` needs `target_npc_id`) applies to all giver-less sources (`_DELIVERY_SQL COALESCE(qo.target_npc_id, q.npc_id)` `crud.py:~5173`); NPC turn-in needs `turn_in_npc_id` |
| LS `crud.py:7308` `_check_npc_source_payload`; `:7562-7576` `create_quest` (`if npc … else board`); `:7856-7970` `update_quest` merged source (`if npc … else board`) | binary | 4-way; clear board/customer fields for item/place; item list + place location + texts |
| LS `crud.py:7316-7345` `quest_source_warnings` — board only | — | warnings: item deleted / no items linked; place location deleted; hidden place quest in a chain (see §4) |
| LS `crud.py:7497-7505` `quest_read` board name + `effective_notice_style` only for board | ok | + linked items / place location fields |
| LS `crud.py:7520-7529` list items `source_type/board_name` | ok | + item/location names |
| LS `crud.py:8106-8180` `resolve_turn_ins`: `board` mode uses **the quest's own** `board_id` | item/place quests have no board → `board` mode impossible | brief allows turn-in «у доски» for item quests → needs `quests.turn_in_board_id` (new) or forbid board turn-in for item/place (validation currently allows `turn_in_mode='board'` for any non-NPC source because of the `else` branch!) |
| LS `crud.py:8183-8205` `turn_in_wrong_place_message` / `journal_turn_in_fields` | generic | ok |
| LS `crud.py:8564` `_quest_cards(…, npc_gate_text, board_fields)` | NPC + board cards | **reuse as is** for the read modal and discovery cards (`board_fields=True` gives turn-in board/location keys) |
| LS `crud.py:8730-8740`, `:8754-8800` board quest selection / `_board_card_extras` | board only | analogous `source` extras (item name / scene text) |
| LS `crud.py:8855-8859` `quest_is_board_sourced` + `main.py:4340` accept gate (`if body.board_id is not None or board_sourced`) | only board triggers a place check | generalise to `quest_source()`; **without it an item/place quest is takeable by a bare `POST /quests/{id}/accept` from anywhere without the item** |
| LS `main.py:1188-1210` `_require_board_take`: `if source != board: (board_id → 409) return` | item/place fall into the "NPC, no check" branch | new branches: item → the character holds a linked item in the bag (+ take if `consume`); place → `characters.current_location_id == quest place` (+ the quest is visible, i.e. hidden-requirement rule), both + `check_not_activity_locked` (already in the route, `main.py:4336`) |
| LS `main.py:1140-1147` `_quest_reward_location` (gold treasury) + `main.py:4884, :5063` `quest_reward_region(..., board_id=)`; `reputation_read.py:82-86`; `quest_anchor.py:28-50` (`npc_id` → `board_id` → None) | item/place → None → character's location | brief: item quest = turn-in NPC/board location, else character's location at turn-in; place quest = the place location → extend `quest_anchor` with the place location (e.g. `quests.place_location_id`) and the turn-in NPC/board for item quests |
| LS `quest_requirements.py:355-366, :493, :608` `quest_region(npc_id, board_id)` for `min_reputation_tier` | None → **gate silently dropped** | place → its location region; item → no anchor (decide: character's current region or require explicit `region_id`) |
| LS `quest_failure.py:247-328` fail reputation conditions (npc_id, board_id) | same | pass the new anchor |
| LS `crud.py:9196, :9254-9264` `_journal_source_fields`; `crud.py:8443, :8485` history; `schemas.py:2663-2670` `ActiveQuestRead`, `:2762` `CompletedQuestRead`, `:2227/:2266` QuestRead/ListItem | board fields | + `source_item_name` / `source_location_id/name` («Найдено: записка «…»» / «Найдено в локации «…»») |
| LS `quest_notify.py:191-209` ready push (`board` turn-in), `:297-316` unlock push (`is_board` else NPC place, None-safe) | item/place → «Доступно новое задание «Y»» with no place | see §4 — a hidden place quest must NOT be announced |
| LS `main.py:3027`, `crud.py:4902-4905` dialogue `give_quest` (`quests.npc_id = :n`) | rejects giver-less quests | unchanged (fine) |
| FE `types/quests.ts:12` `QuestSourceType = 'npc' \| 'board'`, `:171, :234, :702` | binary | union + new fields |
| FE `AdminNpcsPage/QuestEditor.tsx:132-227` `QuestEditorSource = {kind:'npc'…} \| {kind:'board'…}`, `initialForm`, `:463, :504` list by `npc_id`/`board_id`, `:650-654`, `:901`, `:994-1070` payload/dirty, `:1243` `setSourceType`, `:1412-1520` source block (radio Житель / Доска), `:1706, :1730` turn-in board | binary | radio + «Предмет» (item multi-picker `EntityListPicker kind='item'` from `Admin/DungeonsPage/editor/pickers.tsx:18`, read text, «забирать предмет») + «Место» (`EntityPicker kind='location'`, scene text, «показывать только когда требования выполнены») ; list param `?source=item&item_id=` / `?location_id=` |
| FE `ProfilePage/QuestsTab/QuestDetail.tsx:72-140`, `QuestHistoryList.tsx:105-108` | «С доски «X»» | «Найдено: записка «…»» / «Найдено в локации «…»» |
| FE `pages/LocationPage/QuestBoardModal/BoardNoteDetail.tsx` (props `quest, boardId, boardName, isCharacterHere, accepting, onAccept`, `:27-49`; turn-in text `:37`) and `api/questBoards.ts:48` `acceptBoardQuest` | board-bound | the card body (objectives/rewards/labels/«Провал, если…»/locked «Нужно: …»/party confirm) is what the parchment read modal and the «Вы замечаете…» block need — extract a source-agnostic `QuestOfferCard` or parametrise `boardId` |

### 4. Notifications
`quest_notify.py` — publishes to RabbitMQ `general_notifications`, category `progress` («Прогресс»), `ws_type='quest_update'`, `ws_data={character_id, quest_id, kind}` (`_publish` `:87-91`); kinds `:48-55`; all entry points open their own session after commit and swallow errors. A new kind (e.g. `KIND_DISCOVERED = "discovered"`, `MSG_DISCOVERED = "В локации «{location}» вы что-то заметили"`) fits as is. Producer: the arrival hook in `process_quest_event_batch` can append discovery rows to the `transitions` list that `main.py:5291` already hands to `quest_notify.notify_transitions` (add a branch like the `failed` one, `:233-239`), «only first time» claimed by a conditional `UPDATE character_quest_discoveries SET notified_at=… WHERE notified_at IS NULL` (same claim pattern as `ready_notified_at`, `quest_notify.py:7-9`).
- Frontend click routing: `hooks/useWebSocket.ts:153-154` sends every `quest_update` to `/profile?tab=quests`; a discovery should open `/location/{id}` → add `location_id` to `ws_data` and branch on `kind` (precedent `customs_alert` `:150-151`).
- Availability can also appear **without an arrival** (prerequisite completed / level-up while standing there). `build_unlock_messages` (`quest_notify.py:243-330`) already runs after a first completion — for place quests it should send the discovery text (only if the character is in that location now) instead of «Доступно новое задание», and **never** announce a hidden place quest elsewhere (currently it would: place quests fall into the non-board branch with no place → «Доступно новое задание «Y»» leaks the secret). Item quests in chains: the generic unlock push is meaningless without the item — skip or keep plain (decision).

### 5. Admin
- Quest editor: `AdminNpcsPage/QuestEditor.tsx` (2099 lines) — mounted per NPC (`NpcExpandedPanel.tsx:85`) and per board (`AdminLocationsPage/EditForms/EditLocationForm/QuestBoardsEditor/QuestBoardsEditor.tsx:200`). There is **no global quests admin page** (App.tsx routes: `admin/locations` `:184` `locations:read`, `admin/items` `:230` `items:read`, `admin/npcs` `:292` `npcs:read`). Natural mount points for the new sources: item quests → a new tab in the item panel (`ItemsAdminPage/ItemExpandedPanel.tsx`, tabs `itemTabKeys.ts` `general/props/…/conversions` — the `conversions` tab already saves through **another** endpoint `putItemConversions`, `api/professions.ts:384`, precedent for a cross-service tab), place quests → a «Находки» sub-editor in `EditLocationForm.tsx` next to `QuestBoardsEditor` (`:777`) / `GatheringNodesEditor` (`:743`), both mounting `QuestEditor` with `source={{kind:'item', itemId…}}` / `{kind:'place', locationId…}`.
- Item editor: `ItemsAdminPage/ItemForm.tsx` (1135 lines; `description` field `:91, :116, :664`; save `createItem/updateItem` from `api/items.ts`, `:480`; INV `PUT` with `items:update`, INV `main.py:467`, partial update). `read_text` (option A/C) = a textarea there, shown for any type (or for `scroll`/`misc`); «привязанное задание» = read-only link fetched from locations (`GET /locations/admin/quests?item_id=`), editing it inside the item panel via the mounted `QuestEditor`.
- RBAC: quest CRUD `Depends(get_admin_user)` (FEAT-222 D16); item text = `items:update`; place quests under location editor = `locations:update`/`get_admin_user`. No new permission needed.

### 6. Migrations
- locations-service head: `068_quest_boards` (LS `alembic/versions/068_quest_boards.py:33-34`, revises `067_quest_fail_party_c`). Next `069_*`, revision id ≤32 chars. Candidate content: `quests.consume_source_item TINYINT(1) DEFAULT 1`, `quests.place_location_id BIGINT NULL` (FK `Locations.id` ON DELETE SET NULL, MySQL-only, named index) — or a separate `quest_place_sources` table —, `quests.source_text TEXT NULL` (scene text; or keep in the place table), `quests.hide_until_available TINYINT(1) DEFAULT 1`, optional `quests.turn_in_board_id`; new `quest_source_items(id, quest_id FK CASCADE, item_id INT NOT NULL UNIQUE, no FK to items — cross-service convention)`; new `character_quest_discoveries(character_id, quest_id FK CASCADE, notified_at, dismissed_at, PK(char, quest))`. `quests.source_type VARCHAR(10)` already fits the new values (no ENUM).
- inventory-service head: `038_item_op_receipts` (INV `alembic/versions/038_item_op_receipts.py:26-27`). Next `039_item_read_text` (≤32 chars): `ALTER TABLE items ADD COLUMN read_text TEXT NULL` — **TEXT, not ENUM**, idempotent column check; downgrade drops the column. Model + `ItemBase`/`Item` schema (`schemas.py:553/:954`) + `ItemCreate` partial update unaffected. photo-service mirror models need no change (they map only the columns they write).
- locations-service SQLite tests don't have `items` in models — tests that read `items` create it by raw SQL; a new `items.read_text` read in locations needs those fixtures updated.

### Risks
1. **Accept bypass** (`main.py:1195`, `:4340`): until generalised, item/place quests are takeable by a bare accept from anywhere without holding the item / being in the place. Must be part of the first backend task + tests.
2. **`validate_quest_source` / create / update treat any non-NPC source as board** (`crud.py:7282-7305, 7563, 7858`): item/place would demand `board_id` and allow `turn_in_mode='board'` without a board.
3. **Item loss on consume** (accept commits inside; take is a separate HTTP call): needs take-with-stable-key → accept → compensating give-back with its own key (and a logged, retryable record if the give-back fails). Party item quest: the leader's item is consumed once, not per member.
4. **Secret leak**: hidden place quests via `build_unlock_messages`, via cards in the read/discovery endpoints (locked quests must not be returned when `hide_until_available`), via admin-only data in public `client/details` (keep discoveries in a separate private endpoint). Read endpoint must check the character holds the item (otherwise any item id reveals note text + quest).
5. **Silent region loss**: item/place quests have no NPC/board → `min_reputation_tier`, fail-reputation conditions, gold treasury and reward region all fall back/drop (`quest_anchor` None). Extend the anchor.
6. **Arrival hook is fire-and-forget** — a lost event = no reset/no push; the block itself must not depend on the hook (computed live on page load: in place + available + not taken + not dismissed-since-arrival).
7. **Turn-in «у доски» for item quests** isn't supported by the data model (board turn-in = the quest's own board) — needs `turn_in_board_id` or descoping (PM/user question).
8. Cross-service ownership if the quest link is put on `items` (option A); ENUM-lock risk only if someone uses ENUM for new item fields.
9. Item quest read UI only sees bag items; `DungeonInventory.tsx` has a separate action list (out of scope unless requested).

### Recommended approach (for Architect to confirm)
- `quests.source_type` += `'item'`, `'place'`. Item: locations table `quest_source_items(quest_id, item_id UNIQUE)` + `quests.consume_source_item` (default 1); read text = `items.read_text` (inventory migration 039, an item property — survives quest deletion; «Прочитать» shown when `read_text` is set; linking an item to a quest requires a read text). Place: `quests.place_location_id` + `quests.place_text` + `quests.place_hidden_until_available` (default 1) (or one `quest_place_sources` row per quest — one place per quest per brief).
- Endpoints (locations): `GET /locations/items/{item_id}/read?character_id=` (owner; checks the bag; returns `read_text` + the `_quest_cards` card or null), `GET /locations/{location_id}/discoveries?character_id=`, `POST /locations/quests/{id}/dismiss-discovery`; accept gains `item_id` (optional) and a generalised `_require_source_take` (item in bag → optional take with key `quest_item_take:{char}:{quest}:{nonce}` + give-back on failure; place → presence). Party: leader only (as boards).
- Per-character `character_quest_discoveries` (notified_at, dismissed_at); the `visit_location` branch in `process_quest_event_batch` clears `dismissed_at` for the character's place quests of the target location and claims the first «вы что-то заметили» push (new `quest_notify` kind, `ws_data.location_id`, `useWebSocket` routing to the location).
- `quest_anchor` gets the place location / item-quest turn-in place; journal/history get source item/location fields; admin `QuestEditor` source union + item tab in `ItemExpandedPanel` + «Находки» in `EditLocationForm`.
- Open questions for PM: (1) turn-in «у доски» for item/place quests — add `turn_in_board_id` or drop; (2) reputation gate region of an item quest (character's current region vs explicit `region_id` only); (3) should an item linked to a quest without `read_text` be allowed.

---

## 3. Architecture Decision (filled by Architect — in English)

Changes: **locations-service**, **inventory-service**, **frontend**. No new service, no Nginx / Docker / env change, no new
permission (user-service untouched). No new inter-service endpoint is *called* except existing ones: locations →
inventory `POST /inventory/internal/characters/{id}/items/take` and `POST /inventory/internal/characters/{id}/items`
(both X-Internal-Token, exactly-once per `operation_key`). locations-service reads `items.read_text` / `items.name` /
`character_inventory` by raw SQL on the shared DB (existing convention, `crud.get_bag_quantities`, `get_item_infos`).
Dungeon rooms are out of scope.

### 3.1 Core decisions

| # | Decision |
|---|----------|
| D1 | **Sources.** `quests.source_type` ∈ `'npc'` \| `'board'` \| `'item'` \| `'place'` (`schemas.QUEST_SOURCE_ITEM = 'item'`, `QUEST_SOURCE_PLACE = 'place'`, `QUEST_SOURCES` 4-tuple; VARCHAR(10), no migration for the value). Invariants enforced by crud on create and on the **merged** PUT state: **npc** — unchanged (FEAT-222 D1). **board** — unchanged. **item** — `npc_id`, `board_id`, `customer_text`, `customer_npc_id`, `notice_style`, `seal_color`, `place_*` forced NULL; ≥1 linked item (`source_item_ids`, D2) on create and whenever the list is sent (400 «Выберите хотя бы один предмет»); the list may end up empty only because linked items were deleted in inventory («без источника»). **place** — the same fields NULL; `place_location_id` required (NULL only after the location was deleted, FK SET NULL = «без источника»); `discovery_text` required, non-blank (400 «Опишите, что замечает персонаж»). Switching the source away clears the old source's data (item → delete `quest_source_items` rows; place → `place_location_id`/`discovery_text` NULL, hidden flag back to default; board → `board_id`/customer/notice NULL). Taken `character_quests` rows are never touched. Every `if npc … else board` branch in crud/main/quest_notify becomes an explicit 4-way branch (no `else` = board). |
| D2 | **Item link** = locations-owned `quest_source_items(quest_id → quests CASCADE, item_id UNIQUE)`: one item opens at most one quest; one quest may have 1..`QUEST_SOURCE_ITEMS_MAX = 20` items. Item existence checked by `SELECT id, name FROM items WHERE id IN (...)` (400 «Предмет #N не найден»); an item already linked to **another** quest → 400 «Предмет «X» уже открывает задание «Y»». No FK to `items` (cross-service convention). Saving the list = replace (delete + insert) in the quest's transaction. `quests.consume_source_item` BOOL default 1 («забирать предмет при взятии»). |
| D3 | **Read text** = `items.read_text TEXT NULL` (inventory-owned item property; ≤ `ITEM_READ_TEXT_MAX = 5000` chars, stripped, `''` → NULL). Written by the item form (`ItemCreate.read_text`) and by a new narrow admin route `PUT /inventory/admin/items/{item_id}/read-text` (for the quest editor). **Public payloads get only `has_read_text: bool`** (`Item` schema; model `@property`), the full text only through the admin item read (`ItemAdminRead`) and the locations read endpoint (D4), which requires the item in the bag. *Deviation from the PM note «expose read_text in inventory payloads»*: `GET /inventory/items` and `GET /inventory/{character_id}/items` are unauthenticated, so the note body (a lore spoiler / quest hint) would be readable by anyone without holding the note; the boolean gives the UI everything it needs. Text shown when reading: `read_text` → else `items.description` → else `MSG_ITEM_TEXT_EMPTY = «Текст не разобрать.»`. |
| D4 | **Reading** (`GET /locations/quests/items/{item_id}/read?character_id=`): owner/staff (`require_private_access`); the character must hold ≥1 of the item in the **bag** (`character_inventory`), else 404 `MSG_ITEM_NOT_IN_BAG` «Предмет не найден в сумке» — the same answer whether or not the item is linked (no oracle). Allowed anywhere, no post, no busy check (reading is not an action). Returns the text + the quest card (`_quest_cards(..., board_fields=True)`) when the item is linked to an **active** quest with `source_type='item'` that is not faction-hidden; otherwise `quest: null`. Item quests are never hidden by requirements: reading the note *is* the discovery, so a locked card shows «Пока нельзя взять» + «Нужно: …». Also returns `consume_item` and a `bag_hint` when the quest would consume the item. |
| D5 | **Accept gate closes the hole.** `crud.quest_is_board_sourced` → `crud.quest_source(session, quest_id) -> Optional[str]`. The generic `POST /locations/quests/{id}/accept` calls `_require_source_take(session, quest, character_id, board_id, via=None)` when `board_id is not None or source != 'npc'`: npc → unchanged (board_id given → 409 `MSG_TAKEN_FROM_NPC`); board → unchanged FEAT-222 D9; **item → 409 `MSG_TAKE_BY_ITEM` «Это задание можно взять, только прочитав записку»; place → 409 `MSG_TAKE_BY_PLACE` «Это задание можно взять только на месте находки»** (also when `board_id` is sent). The item / place routes (D6 / D9) call the same helper with `via='item'` / `via='place'`, which performs the source-specific checks instead of the 409. An NPC quest without `board_id` keeps byte-for-byte behaviour. The common tail (refresh failures notify, `crud.accept_quest`, party push) is extracted from the accept route into `_accept_and_notify(session, quest_id, character_id) -> dict` and reused by all three routes, so response shape `{detail, character_quest_id, party}` is identical. |
| D6 | **Item take** (`POST /locations/quests/items/{item_id}/take`, body `{character_id}`): `verify_character_ownership` → `check_not_activity_locked` → retry pending refunds of this character (D7) → item in bag (404 `MSG_ITEM_NOT_IN_BAG` — checked first, so a non-holder learns nothing about links; review #1 fix) → linked quest (404 `MSG_ITEM_NO_QUEST` «Эта записка не открывает задания» when no link / quest inactive / source not item) → **preflight** `crud.accept_preflight(session, quest, character_id)` = the checks `accept_quest` does for the caller before writing (refresh, character exists, party: caller is leader, `_take_block` for the caller) so the common refusals never touch the item → if `consume_source_item`: ledger row + take (D7) → `_accept_and_notify` → on **any** exception after a successful take: give the item back (D7) and re-raise the original error → on success: ledger `accepted`, `character_quests.source_item_id = item_id` on the caller's new row. Not consuming: no take, the item stays; retaking follows the normal rules. Party item quest: the leader reads and takes; the leader's item is consumed once; members are processed by `_accept_party_quest` as today. |
| D7 | **Item-loss safety ledger** `quest_item_takes(op_key UUID UNIQUE, character_id, quest_id, item_id, status, character_quest_id, last_error, created_at, updated_at)`. Flow: insert `status='taking'` + **commit** → take with `operation_key = "quest_item_take:{op_key}"` (quantity 1, bag, all-or-nothing). Take answered 400 shortage → `not_taken`, re-raise; take 502 (outcome unknown) → row stays `taking`, re-raise. Accept OK → `accepted` (+ `character_quest_id`). Accept failed → give back `POST /inventory/internal/characters/{id}/items {item_id, quantity:1, operation_key: "quest_item_refund:{op_key}"}` → `refunded`, or `refund_failed` (+ `last_error`) on any failure. **Retry** `quest_sources.retry_item_refunds(session, character_id)` (called at the start of the read, readable-items and take routes and of `GET /quests/active`): rows `refund_failed` → give back again (same refund key = exactly once); rows `taking` older than `ITEM_TAKE_STALE_MINUTES = 5` → if a `character_quests` row of (character, quest, this note) has `accepted_at >= floor(created_at) − 1 s` (accepted_at is whole-second NOW(), the ledger stamp has microseconds / is rounded up by TIMESTAMP(0)) and is not already owned by another ledger row (earliest such row wins) → `accepted`; else **re-call the take with the same take key** (inventory answers `replayed` if it had been taken, or takes it now, or 409 shortage = it never was) and, when taken, give it back → `refunded` / `not_taken`. Inventory checks the receipt before the quantity (dev: confirm in INV `main.py:742-776`; if not, raise it as a blocker). The refund never creates an item that was not taken. |
| D8 | **Place config** on `quests` (one place per quest, per brief): `place_location_id BIGINT NULL` (FK `Locations.id` ON DELETE SET NULL, index `ix_quests_place_location`), `discovery_text TEXT NULL` (≤ `DISCOVERY_TEXT_MAX = 2000`), `discovery_hidden_until_met BOOL NOT NULL DEFAULT 1`. Chosen over a link table: one place per quest, read together with the quest, simplest admin. |
| D9 | **Discovery predicate** (`quest_sources.visible_discoveries(session, character_id, location_id, *, include_dismissed=False)`), single source of truth for GET, take, notifications: quest Q is a discovery of character C at location L iff Q.is_active, `source_type='place'`, `place_location_id = L`, **`C.current_location_id = L`**, C has no active row of Q, the card's `player_status` is not completed-blocked / daily-done / cooldown / final failure, not faction-hidden (`_quest_cards` drops it), and — when `discovery_hidden_until_met` — the quest's requirements are met (the virtual party-leader requirement is **ignored** for hiding: a non-leader sees the card locked with «Нужно: лидер отряда…»). Locked-but-not-hidden → listed with the locked card. Dismissed (`dismissed_at IS NOT NULL`) → not listed by GET. Take (`POST /locations/{location_id}/discoveries/{quest_id}/take`): ownership → activity lock → predicate with `include_dismissed=True` (404 `MSG_DISCOVERY_NOT_FOUND` «Находка не найдена» — same text for «not here», «hidden», «no such quest», no oracle) → `_accept_and_notify` (party: leader in L; members anywhere, as boards). No post needed. |
| D10 | **Per-character state** `character_quest_discoveries(character_id, quest_id → quests CASCADE, notified_at, dismissed_at, PK(character_id, quest_id))`. «Пройти мимо» (`POST /locations/{location_id}/discoveries/{quest_id}/dismiss`) upserts `dismissed_at = now` (idempotent 200, ownership only). **Arrival** — the `visit_location` branch of `crud.process_quest_event_batch` (inside its transaction, cheap) runs `UPDATE character_quest_discoveries SET dismissed_at = NULL WHERE character_id = :c AND quest_id IN (SELECT id FROM quests WHERE source_type='place' AND place_location_id = :l)` (portable SQL, works in SQLite) and appends `(character_id, location_id)` to a new optional `arrivals` out-list; the route hands `arrivals` to a background task `quest_notify.notify_discoveries(arrivals)` after the commit. The block itself never depends on the hook (computed live, analysis risk 6). |
| D11 | **Discovery notification** (category `progress`, `ws_type='quest_update'`, new `KIND_DISCOVERED = "discovered"`, `MSG_DISCOVERED = «В локации «{location}» вы что-то заметили»`, `ws_data` += `location_id`). Sent at most **once per (character, quest) ever**, claimed by `INSERT … / UPDATE character_quest_discoveries SET notified_at = now WHERE … AND notified_at IS NULL` (rowcount = 1 wins; same claim pattern as `ready_notified_at`). Only for **takeable** discoveries (predicate true AND requirements met — party virtual requirement ignored). One message per arrival even with several discoveries (claim all, publish one). Triggers: (a) arrival (D10); (b) first completion of a prerequisite while standing in L (`build_unlock_messages`, D12); (c) `GET /discoveries` claims `notified_at` **silently** for the takeable ones it lists (the player already sees the block — no late push). Availability that appears without these triggers (level-up while standing there) shows on the next page load / `QUEST_UPDATED_EVENT` refresh — documented, acceptable. |
| D12 | **No secret leak.** `quest_notify.build_unlock_messages`: `source_type='item'` → skipped (item quests are discovered by reading); `source_type='place'` → never «Доступно новое задание»; if the character stands in its location now and it is takeable → claim + `MSG_DISCOVERED` (D11), else nothing. `client/details` gets **no** discovery data. NPC lists / dialogue `give_quest` (filter `npc_id`) and board lists (filter `board_id`) never see item/place quests (verify, no change). Discovery and read endpoints are private + presence/bag bound with no-oracle 404s (D4, D9). Admin data only via `get_admin_user` routes. |
| D13 | **Turn-in at any board** — `quests.turn_in_board_id INT NULL` (FK `quest_boards.id` ON DELETE SET NULL, index `ix_quests_turn_in_board`). **Effective turn-in board** = `turn_in_board_id` → else (`source_type='board'` ? `board_id` : NULL) — helper `crud.effective_turn_in_board_id(quest)` / SQL `COALESCE(q.turn_in_board_id, CASE WHEN q.source_type = 'board' THEN q.board_id END)`. `turn_in_mode='board'` is allowed for **every** source and requires an effective board (400 «Выберите доску для сдачи»); existence checked. `turn_in_board_id` is stored only with mode `'board'` (forced NULL otherwise). Existing board quests (`turn_in_board_id` NULL) keep their own board — FEAT-222 unchanged. Effective board missing / inactive → journal fallback + admin warning (FEAT-222 D6 rule). Uses: `resolve_turn_ins`, `get_board_turn_in_offers` SQL, `get_location_boards.ready_turn_ins`, complete route board check, `quest_notify` ready push, `delete_board` (`UPDATE quests SET turn_in_board_id = NULL WHERE turn_in_board_id = :id` next to the `board_id` detach). `turn_in_mode='npc'` on item/place quests requires an explicit `turn_in_npc_id` (no giver — FEAT-222 D6 rule extended). |
| D14 | **Deliver objectives** (FEAT-222 D13) — explicit `target_npc_id` required for every giver-less source (board, item, place), quest and stage objectives; message «Для задания без жителя-источника укажите получателя доставки». |
| D15 | **Region / location anchor** (`quest_anchor.py` generalised): **npc** → giver's location (unchanged); **board** → board location (unchanged); **place** → `place_location_id`; **item** → turn-in mode `npc` → `turn_in_npc_id`'s location; mode `board` → effective turn-in board's location; mode `journal` → **`character_quests.anchor_location_id`** = the character's `current_location_id` at accept (party run: the leader's, written on every participant row); before accept (take gate, read card) → the character's current location. *Note for PM/user:* brief §1 says «по месту, где персонаж находится при сдаче»; per PM decision it is fixed **at accept** — the fail-reputation conditions and the reward region of a taken quest stay stable and cannot be chosen by walking elsewhere before turning in. API: `AnchorRef` (namedtuple: source_type, npc_id, board_id, place_location_id, turn_in_mode, turn_in_npc_id, turn_in_board_id, row_anchor_location_id) built by `anchor_ref(quest, *, row_anchor_location_id=None)`; `anchor_location(session, ref)` / `anchor_region(session, ref)` (cached in `RequirementContext` by ref); the FEAT-222 `anchor_location_id(npc_id, board_id)` stays as a thin wrapper. Routed through it: `_quest_reward_location` (gold treasury), `reputation_read.quest_reward_region`, `quest_requirements` `min_reputation_tier` (params carry the ref fields; ref with `row_anchor_location_id = character's current location` at take/card time), `quest_failure` fail-reputation conditions (`check_fail_conditions` SQL selects the new quest columns + `cq.anchor_location_id`). An anchor that still resolves to None → existing fallback (character's location). |
| D16 | **Journal source fields.** `character_quests.source_item_id INT NULL` (the note read at take, set by D6 on the caller's row; no FK). `ActiveQuestRead`, `CompletedQuestRead`, `FailedQuestRead` (+ `_journal_source_fields`): `source_item_id`, `source_item_name` (item quests; name via `get_item_infos`, fallback the first linked item, then «записка»), `source_location_id`, `source_location_name` (place quests, from `place_location_id`). Frontend: «Найдено: записка «X»» / «Найдено в локации «Y»». |
| D17 | **Admin** — quest CRUD stays `Depends(get_admin_user)`; item read text `items:update`. **No new permission.** Admin list `GET /locations/admin/quests` gains `item_id` (quests linked to the item), `place_location_id`, `source` ∈ `npc|board|item|place|none` (`none` = board w/o board OR item w/o any link OR place w/o location). `quest_admin_warnings` new texts: «Не привязан ни один предмет — задание никому не попадётся», «Предмет #N удалён», «У предмета «X» нет текста для чтения — при чтении покажется описание», «Локация находки удалена — задание никому не попадётся», «Доска сдачи удалена / выключена — взятые сдаются из журнала», «Скрытая находка в цепочке: о ней не придёт «Доступно новое задание»» (info, place quest with prerequisites), FEAT-222 D10 dialogue warning generalised to every non-NPC source. |
| D18 | **Busy checks.** Take routes (item, place) use exactly the accept route's guards: `verify_character_ownership` + `check_not_activity_locked` + everything inside `accept_quest`. Read / discoveries GET / dismiss have no busy check (no game action). |

### 3.2 DB changes

**locations-service — `069_quest_items_places.py`** (`revision = '069_quest_items_places'` (22 chars), `down_revision = '068_quest_boards'`; idempotent with `_tables/_columns/_index_names/_fk_names`; FKs on existing tables MySQL-only; every FK backed by a named index; no ENUM).

```sql
ALTER TABLE quests ADD COLUMN consume_source_item TINYINT(1) NOT NULL DEFAULT 1;
ALTER TABLE quests ADD COLUMN place_location_id BIGINT NULL;
ALTER TABLE quests ADD COLUMN discovery_text TEXT NULL;
ALTER TABLE quests ADD COLUMN discovery_hidden_until_met TINYINT(1) NOT NULL DEFAULT 1;
ALTER TABLE quests ADD COLUMN turn_in_board_id INT NULL;
CREATE INDEX ix_quests_place_location ON quests (place_location_id);
CREATE INDEX ix_quests_turn_in_board ON quests (turn_in_board_id);
-- MySQL only:
ALTER TABLE quests ADD CONSTRAINT fk_quests_place_location FOREIGN KEY (place_location_id) REFERENCES Locations(id) ON DELETE SET NULL;
ALTER TABLE quests ADD CONSTRAINT fk_quests_turn_in_board FOREIGN KEY (turn_in_board_id) REFERENCES quest_boards(id) ON DELETE SET NULL;

ALTER TABLE character_quests ADD COLUMN anchor_location_id BIGINT NULL;   -- D15, no FK (history)
ALTER TABLE character_quests ADD COLUMN source_item_id INT NULL;          -- D16, no FK (cross-service)

CREATE TABLE quest_source_items (
  id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  quest_id BIGINT NOT NULL,
  item_id INT NOT NULL,                     -- inventory items.id, no FK (cross-service convention)
  UNIQUE KEY uq_quest_source_items_item (item_id),
  KEY ix_quest_source_items_quest (quest_id),
  CONSTRAINT fk_quest_source_items_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE CASCADE
);

CREATE TABLE character_quest_discoveries (
  character_id INT NOT NULL,
  quest_id BIGINT NOT NULL,
  notified_at DATETIME NULL,
  dismissed_at DATETIME NULL,
  PRIMARY KEY (character_id, quest_id),
  KEY ix_cqd_quest (quest_id),
  CONSTRAINT fk_cqd_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE CASCADE
);

CREATE TABLE quest_item_takes (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  op_key CHAR(36) NOT NULL,                 -- models.CLAIM_KEY_TYPE, uuid4
  character_id INT NOT NULL,
  quest_id BIGINT NOT NULL,                 -- no FK: the record must outlive a deleted quest
  item_id INT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'taking',  -- taking | not_taken | accepted | refunded | refund_failed
  character_quest_id BIGINT NULL,
  last_error VARCHAR(255) NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NULL,
  UNIQUE KEY uq_quest_item_takes_op_key (op_key),
  KEY ix_qit_character_status (character_id, status)
);
```
New tables are created with their FKs inline (new tables: allowed on every dialect, as `quest_boards` in 068). **Downgrade** (non-lossy for npc/board quests; documented): drop the 3 tables, the 2 `character_quests` columns, FKs/indexes and the 5 `quests` columns; then `UPDATE quests SET is_active = 0 WHERE source_type IN ('item','place')` (they lose their source; NPC/board code would treat them as board-without-board otherwise). **Models**: `Quest` new columns with `server_default`s + `ForeignKey(..., name=...)`, `Index` entries in `__table_args__`; `CharacterQuest.anchor_location_id/source_item_id`; new `QuestSourceItem`, `CharacterQuestDiscovery`, `QuestItemTake` (SQLite test fixtures build from models).

**inventory-service — `039_item_read_text.py`** (`down_revision = '038_item_op_receipts'`): `ALTER TABLE items ADD COLUMN read_text TEXT NULL` (idempotent column check; **TEXT, never ENUM** — no table rebuild of the ENUM-heavy `items`). Downgrade drops the column. photo-service mirror models: no change.

### 3.3 API contracts

#### locations-service — player (router prefix `/locations`; register the static `/quests/...` paths before any `/quests/{quest_id}` GET)

**`GET /locations/quests/items/{item_id}/read?character_id=`** — `get_optional_user` + `require_private_access`; `retry_item_refunds`; `_refresh_quests`. 404 `MSG_ITEM_NOT_IN_BAG`.
```json
{
  "item_id": 812, "item_name": "Окровавленное письмо", "item_image": "https://…",
  "text": "Если ты читаешь это…", "text_is_description": false,
  "consume_item": true,
  "quest": { "...": "QuestAvailableRead card (_quest_cards, board_fields=True) incl. requirements / locked_reason, player_status, objectives, rewards, reward options, fail conditions, time limit, cooldown, is_party, turn-in fields",
             "source_type": "item" }
}
```
`quest: null` when not linked / inactive / faction-hidden. `consume_item` = the quest's flag (false when `quest` is null).

**`GET /locations/quests/readable-items?character_id=`** — same auth; `retry_item_refunds`. `{"item_ids": [812, 901]}` = item ids in the character's **bag** linked to an active `source_type='item'` quest (the UI ORs it with `has_read_text`). One SQL join `character_inventory ⋈ quest_source_items ⋈ quests`.

**`POST /locations/quests/items/{item_id}/take`** — body `ItemQuestTakeRequest{character_id: int}`; `get_current_user_via_http` + ownership + activity lock. D6/D7. 200 = accept response `{detail, character_quest_id, party}`. Errors: 404 `MSG_ITEM_NO_QUEST` / `MSG_ITEM_NOT_IN_BAG`; every `accept_quest` error unchanged (400/403/404); 400 «Не хватает предметов: …» (bag changed between check and take); 502 «Не удалось забрать предметы, попробуйте ещё раз».

**`GET /locations/{location_id}/discoveries?character_id=`** — `get_optional_user` + `require_private_access`; `_refresh_quests`; silent `notified_at` claim (D11c). Character not in the location → `{"location_id": L, "discoveries": []}` (no 403, no oracle). 404 «Локация не найдена».
```json
{ "location_id": 12, "location_name": "Холм Эха",
  "discoveries": [ { "quest": { "...": "same card as above", "source_type": "place" },
                     "discovery_text": "У колодца вы замечаете свежие следы…" } ] }
```

**`POST /locations/{location_id}/discoveries/{quest_id}/take`** — body `{character_id}`; auth as accept; D9. 200 = accept response. 404 `MSG_DISCOVERY_NOT_FOUND`; `accept_quest` errors.

**`POST /locations/{location_id}/discoveries/{quest_id}/dismiss`** — body `{character_id}`; `get_current_user_via_http` + ownership. 200 `{"detail": "Вы прошли мимо"}` (idempotent for a visible discovery). 404 `MSG_DISCOVERY_NOT_FOUND` for anything the character does not see here now — the D9 predicate with `include_dismissed=True`, the same answer as the take for not here / hidden / taken / no such quest (review #1 fix: the former «404 only if not a place quest of L» let a player confirm hidden discoveries by guessing ids).

**`POST /locations/quests/{quest_id}/accept`** — new 409s for item/place quests (D5); otherwise unchanged.

**`POST /locations/quests/{quest_id}/complete`** — `board_id` check now against the **effective** turn-in board (D13); otherwise unchanged.

**Journal / history** (additive nullable fields): `ActiveQuestRead`, `CompletedQuestRead`, `FailedQuestRead` += `source_item_id`, `source_item_name`, `source_location_id`, `source_location_name` (D16); `ActiveQuestRead.turn_in_board_*` now from the effective board. `source_type` already present (`'item'`/`'place'` new values).

**Internal** `POST /locations/quests/internal/auto-progress/batch` — unchanged contract; `visit_location` events also clear dismissals and trigger D11 notifications (background).

**WebSocket / notification** `quest_update` with `ws_data = {character_id, quest_id, kind: "discovered", location_id}`.

#### locations-service — admin (`get_admin_user`, existing routes)

`QuestCreate` / `QuestUpdate` new fields (Pydantic v1): `source_type` ∈ 4 values (validator message «Источник: npc, board, item или place»); `source_item_ids: Optional[conlist(conint(ge=1), max_items=20)]` (duplicates collapsed); `consume_source_item: Optional[bool]` (create default True); `place_location_id: Optional[conint(ge=1)]`; `discovery_text: Optional[constr(strip_whitespace=True, max_length=2000)]`; `discovery_hidden_until_met: Optional[bool]` (create default True); `turn_in_board_id: Optional[conint(ge=1)]`. Cross-field validation in crud (D1, D2, D13, D14) on create and merged PUT; all 400 in Russian.
`QuestRead` += `consume_source_item`, `source_items: [{item_id, name, image, has_read_text, exists}]`, `place_location_id`, `place_location_name`, `discovery_text`, `discovery_hidden_until_met`, `turn_in_board_id`, `turn_in_board_name`. `QuestListItem` += `source_items_count`, `place_location_name`, `turn_in_board_id`.
`GET /locations/admin/quests` += query `item_id`, `place_location_id`, `source` (D17).

#### inventory-service

| Method / path | Auth | Change |
|---|---|---|
| `POST /inventory/items`, `PUT /inventory/items/{id}` | `items:create` / `items:update` (existing) | `ItemCreate.read_text: Optional[constr(max_length=5000)]` (partial update keeps it when not sent); response `ItemAdminRead` (= `Item` + `read_text`) |
| `GET /inventory/admin/items/{id}` | existing | response `ItemAdminRead` |
| `PUT /inventory/admin/items/{item_id}/read-text` (new) | `require_permission("items:update")` | body `{read_text: Optional[str] ≤5000}` → `{"item_id", "read_text"}`; 404 «Предмет не найден» |
| every public / internal `Item` payload (`GET /items`, `/internal/items/{id}`, `/{character_id}/items`, …) | — | `+ has_read_text: bool` (no text) |

### 3.4 Security

- **Auth**: read / readable / discoveries GET — `get_optional_user` + `visibility.require_private_access` (owner/staff, 403 stranger, 404 unknown character). Take / dismiss — `get_current_user_via_http` + `verify_character_ownership` (+ `check_not_activity_locked` for takes). Admin — unchanged deps; new inventory route `items:update`.
- **Anti-cheat (server-side)**: item/place quests cannot be taken via the generic accept (409); item take needs the item in the bag at preflight **and** the inventory take succeeds (all-or-nothing); place take needs `current_location_id == place_location_id`; hidden discoveries are 404 indistinguishable from «not here»; the read endpoint answers 404 for an item not in the bag whatever it is linked to.
- **Item-loss**: D7 ledger, exactly-once take/refund keys, retry; refund only after a confirmed take.
- **Secrets**: `read_text` never in public item payloads; hidden place quests never in unlock pushes, `client/details`, NPC/board lists.
- **Input validation**: lengths (`read_text` 5000, `discovery_text` 2000), id lists ≤20, `ge=1`, existence checks, closed `source_type` set; parameterized SQL only (`text()` binds / `_in_params`). Texts rendered as plain text (`whitespace-pre-wrap`, never `dangerouslySetInnerHTML`).
- **Rate limiting**: none new (global Nginx limits; take routes are as heavy as accept).
- **Errors**: Russian, no internals; inventory failures logged with type only.

### 3.5 Backend internals

- New `app/quest_sources.py`: link helpers (`source_items_of`, `replace_source_items`, `quest_for_item`), `readable_item_ids`, `read_item`, `visible_discoveries` (D9), `claim_discovery_notifications(session, character_id, quest_ids, publish)` (D11), `dismiss_discovery`, `clear_dismissals(session, character_id, location_id)`, ledger helpers + `retry_item_refunds` (D7; the HTTP give/take go through `main`-level helpers or a small shared `inventory_client` function — must reuse `_take_items_from_bag` semantics and `_internal_token_headers`; avoid a `main` import cycle by passing callables or moving those two helpers into a module).
- `schemas.py`: constants D1/D3/D8, messages, request/response schemas, new fields.
- `crud.py`: `quest_source`, `accept_preflight`, `effective_turn_in_board_id`, 4-way `validate_quest_source` / `create_quest` / `update_quest` / `_check_*_payload`, admin list filters, warnings, `quest_read` / list fields, `resolve_turn_ins` (effective board), `get_board_turn_in_offers` SQL, `get_location_boards.ready_turn_ins`, `delete_board`, `_journal_source_fields` + journal/history SQL, `_new_character_quest` writes `anchor_location_id` (item + effective journal turn-in), `process_quest_event_batch(..., arrivals=None)`.
- `main.py`: `_require_source_take` (renamed/generalised `_require_board_take`), `_accept_and_notify`, 5 new routes, messages, `_quest_reward_location` via `anchor_ref`, `retry_item_refunds` in `GET /quests/active`, batch route passes `arrivals` to the background task.
- `quest_anchor.py` (D15), `quest_requirements.py` (`quest_region` by ref), `quest_failure.py` (ref fields), `reputation_read.py` (`quest_reward_region` by ref), `quest_notify.py` (`KIND_DISCOVERED`, `MSG_DISCOVERED`, `_publish(..., extra=None)`, `notify_discoveries`, unlock 4-way, ready push effective board).
- `docs/services/locations-service.md`, `docs/services/inventory-service.md` updated.

### 3.6 Source-switch checklist (analysis §3 table → owner Task 1, tested in Task 5)

| Place | Handling |
|---|---|
| `schemas.py` `QUEST_SOURCE_*`, validator text | 4 values |
| `crud.py` admin list `source` filter | `item`/`place`/`none` semantics (D17) |
| `crud.validate_quest_source`, `_check_npc_source_payload`, `create_quest`, `update_quest` | explicit 4-way (D1, D2, D13, D14) |
| `quest_source_warnings` | D17 texts |
| `quest_read`, list items | D17 fields |
| `resolve_turn_ins`, board offers, `ready_turn_ins`, `turn_in_wrong_place_message`, `journal_turn_in_fields` | effective board (D13) |
| `_quest_cards` | reused unchanged (read + discovery cards) |
| `quest_is_board_sourced` + accept gate + `_require_board_take` | `quest_source` + `_require_source_take` (D5) |
| `_quest_reward_location`, `quest_reward_region`, `quest_anchor`, `quest_requirements.quest_region`, `quest_failure` | `AnchorRef` (D15) |
| `_journal_source_fields`, history SQL, Active/Completed/Failed schemas | D16 |
| `quest_notify` ready / unlock | effective board; item skipped; place → discovery (D12) |
| dialogue `give_quest` (`npc_id = :n`) | unchanged (rejects) + generalised warning |

### 3.7 Frontend

Rules: TypeScript, Tailwind only (no new SCSS), no `React.FC`, `ModalShell` for modals, every API error shown in Russian (`apiErrorMessage` / toast), 360px+. Read `docs/DESIGN-SYSTEM.md` §16 (lore surfaces, quest notice board) before styling; any new class goes to `index.css` `@layer components` + §16.

**Shared**
- `src/types/quests.ts`: `QuestSourceType = 'npc' | 'board' | 'item' | 'place'`; `ItemReadView`, `LocationDiscovery`, `LocationDiscoveriesView`; journal/history `source_item_*`, `source_location_*`; admin `QuestRead/ListItem` new fields; `QuestNotificationKind` += `'discovered'`.
- `src/api/questSources.ts` (new): `fetchReadableItemIds`, `readItem`, `takeItemQuest`, `fetchLocationDiscoveries`, `takeDiscovery`, `dismissDiscovery`; admin: `setItemReadText` (inventory route).
- **`QuestOfferCard`** (new, `components/pages/LocationPage/QuestOfferCard.tsx` or a shared quests folder): the source-agnostic card body extracted from `QuestBoardModal/BoardNoteDetail.tsx` (objectives, rewards + options, labels, «Провал, если…», locked «Нужно: …», status «Задание уже взято / выполнено / провалено, можно взять снова …», «Взять задание» / «Взять для отряда» + party confirm via `QuestPartyDialogs`). Props: `quest`, `accepting`, `onAccept(): Promise<…>`, `canAct` + `cannotActHint`. `BoardNoteDetail` becomes a thin wrapper (board header/customer/notice + `QuestOfferCard`) — **pure move, board behaviour unchanged**.

**Player**
- Inventory: `ProfilePage/InventoryTab/ItemContextMenu.tsx` — action «Прочитать» when `item.has_read_text || readableIds.has(item.id)` (ids from `fetchReadableItemIds`, refetched with the inventory and on `QUEST_UPDATED_EVENT`; keep it in `profileSlice` or a small hook `useReadableItems`) → `ItemReadModal` (new, beside `HomeTeleportModal.tsx`): parchment sheet (`book-page` / `lore-heading` / `lore-body whitespace-pre-wrap`), item image + name, text; below — `QuestOfferCard` when `quest` is present, with the hint «Записка уйдёт в задание» when `consume_item`; on success: toast, close, dispatch `QUEST_UPDATED_EVENT`, refetch inventory. Mobile: fullscreen sheet, scrollable. Also add `has_read_text` to `ItemData` in `redux/slices/profileSlice.ts`. `DungeonPage/DungeonInventory.tsx` — out of scope.
- Location: `components/pages/LocationPage/DiscoveriesPanel.tsx` (new) mounted in `LocationPage.tsx` right after the pending-invitation panels, only when `isCharacterHere && character?.id`; fetches `fetchLocationDiscoveries` on mount, on location change and on `QUEST_UPDATED_EVENT`; hidden when empty. Each discovery: «Вы замечаете…» heading (`font-lore`), scene text (`lore-body whitespace-pre-wrap`) on a light, «airy» lore surface (not a heavy card), quest title; «Взять задание» expands/opens the `QuestOfferCard` (inline on desktop, `ModalShell` on mobile is fine) and takes via `takeDiscovery`; «Пройти мимо» → `dismissDiscovery` → removes the item. 360px: stacked buttons, no horizontal scroll.
- Notifications: `hooks/useWebSocket.ts` — `quest_update` with `kind === 'discovered'` and `location_id` → click opens `/location/{location_id}`; dispatch `QUEST_UPDATED_EVENT` so an open location page refreshes the panel.
- Journal: `ProfilePage/QuestsTab/QuestDetail.tsx` source line «Найдено: записка «X»» / «Найдено в локации «Y»» (link to the location); `QuestHistoryList.tsx` same when no NPC/board. Turn-in at a board for any source already renders from `turn_in_board_*` (verify).

**Admin**
- `AdminNpcsPage/QuestEditor.tsx`: `source` prop union += `{kind:'item', itemId, itemName}` and `{kind:'place', locationId, locationName}`; list by `?item_id=` / `?place_location_id=`; «Источник» radio adds «Предмет» (multi-picker `EntityListPicker kind='item'` from `Admin/DungeonsPage/editor/pickers.tsx`, «Забирать предмет при взятии» checkbox, per linked item its read text — textarea saved via `setItemReadText` (needs `items:update`; on 403 show «Нет прав на редактирование предметов») with a note «Текст хранится у предмета») and «Место» (`EntityPicker kind='location'`, «Что замечает персонаж» textarea ≤2000 with counter, «Показывать, только когда требования выполнены» checkbox, default on). Turn-in radio «У доски» available for every source + board picker (location `EntityPicker` → board select from `fetchAdminBoards(location)`); board-source quests keep «своя доска» as default (empty picker = own board). NPC turn-in picker required for item/place; deliver recipient hint for every non-NPC source. Server `warnings` shown. NPC and board editors unchanged in behaviour.
- `ItemsAdminPage/ItemForm.tsx`: «Текст для чтения» textarea (any item type, ≤5000, counter); loads `read_text` from the admin item read (never blank it from a public payload — partial update keeps it when the field is not sent). `ItemExpandedPanel.tsx` + `itemTabKeys.ts`: new tab «Задание» = linked quest (via `GET /locations/admin/quests?item_id=`) shown with the mounted `QuestEditor source={{kind:'item', itemId, itemName}}` (create a quest from the item, or see/edit the linked one).
- `AdminLocationsPage/EditForms/EditLocationForm/`: new `DiscoveriesEditor/DiscoveriesEditor.tsx` «Находки» next to `QuestBoardsEditor` (saved locations only) = `QuestEditor source={{kind:'place', locationId, locationName}}`.

### 3.8 Data flow

```
Read:   Inventory «Прочитать» → GET /locations/quests/items/{item}/read?character_id
           → retry_item_refunds → bag check (SQL character_inventory) → items.read_text|description (SQL)
           → quest_source_items → _quest_cards (anchor = character location)
Take item: POST /locations/quests/items/{item}/take {character_id}
           → ownership, activity lock, link, bag, accept_preflight
           → [consume] quest_item_takes 'taking' (commit) → INV POST /internal/characters/{c}/items/take (key quest_item_take:{op})
           → crud.accept_quest (solo / party leader; writes anchor_location_id, source_item_id)
              ok  → ledger 'accepted' → notifications (party)        fail → INV POST /internal/characters/{c}/items (key quest_item_refund:{op})
                                                                            → 'refunded' | 'refund_failed' (retried later) → original error
Arrive: character-service location_events → POST /locations/quests/internal/auto-progress/batch [visit_location]
           → (txn) objectives + clear dismissals of place quests at L → commit
           → background quest_notify.notify_discoveries(arrivals) → visible+takeable → claim notified_at → RabbitMQ general_notifications
             (category progress, ws quest_update kind discovered + location_id) → notification-service → SSE/WS → click → /location/{L}
Place:  LocationPage → GET /locations/{L}/discoveries?character_id (presence, predicate, silent claim)
           → «Взять задание» POST /locations/{L}/discoveries/{q}/take → predicate → accept_quest
           → «Пройти мимо» POST /locations/{L}/discoveries/{q}/dismiss → dismissed_at (cleared on next arrival)
Turn-in: complete {board_id} → effective turn-in board (turn_in_board_id ?? own board) → _require_board_gate
           → gold from anchor location treasury, reputation region = anchor region (D15)
```

---

## 4. Tasks (filled by Architect — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | **Backend locations-service: item & place sources end-to-end.** (a) Migration 069 + models (§3.2). (b) 4-way source generalisation of every site in §3.6 (D1, D2, D14, D17): schemas, `validate_quest_source`, create / merged PUT, source switch clean-up, admin list filters, `quest_read` / list fields, warnings. (c) `turn_in_board_id` + effective turn-in board everywhere (D13), `delete_board` detaches it. (d) `quest_anchor` `AnchorRef` and every region/location use routed through it; `anchor_location_id` written on accept for item quests with journal turn-in (D15). (e) Accept gate: `quest_source`, `_require_source_take`, generic accept → 409 for item/place, `_accept_and_notify` extraction, `accept_preflight` (D5). (f) New `quest_sources.py` + routes: read, readable-items, item take with ledger / take / refund / retry (D4, D6, D7), discoveries GET / take / dismiss (D9, D10), `source_item_id` on the caller's row. (g) Arrival hook in `process_quest_event_batch` (clear dismissals, `arrivals`) + background `notify_discoveries`; `KIND_DISCOVERED` with `location_id`; unlock push skips item quests and turns place quests into the discovery claim; ready push uses the effective board (D11, D12). (h) Journal/history fields (D16). (i) Update `docs/services/locations-service.md` (tables, endpoints, rules). Do NOT run git commit / push. | Backend Developer | DONE | `services/locations-service/app/alembic/versions/069_quest_items_places.py` (new), `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_sources.py` (new), `app/quest_anchor.py`, `app/quest_requirements.py`, `app/quest_failure.py`, `app/reputation_read.py`, `app/quest_notify.py`, `docs/services/locations-service.md` | — (reads `items.read_text` by SQL; on MySQL needs #2's migration deployed together) | `python -m py_compile` on all touched files; `alembic upgrade head` → `downgrade -1` → `upgrade head` OK on MySQL (idempotent re-run OK); whole existing locations-service pytest suite passes unchanged (NPC + FEAT-222 board regression); grep shows no remaining binary `npc … else board` source branch; generic accept of an item / place quest → 409; an item quest can be created with items, a place quest with location + text; read / take / discoveries / dismiss behave per §3.3; a failed accept after a successful take gives the item back (ledger `refunded`); a hidden place quest produces no «Доступно новое задание». |
| 2 | **Backend inventory-service: read text.** Migration `039_item_read_text` (TEXT, idempotent, downgrade drops). `Item.read_text` column; `ItemCreate.read_text` (≤5000, strip, `''`→NULL; partial update keeps it when unsent); `Item.has_read_text` (model property, all public/internal payloads, no text); `ItemAdminRead` for `GET /admin/items/{id}`, `POST /items`, `PUT /items/{id}`; new `PUT /inventory/admin/items/{item_id}/read-text` (`items:update`). Confirm that `POST /internal/characters/{id}/items/take` checks the `operation_key` receipt before the quantity (needed by D7 retry) — report if not. Update `docs/services/inventory-service.md`. Do NOT run git commit / push. | Backend Developer | DONE | `services/inventory-service/app/alembic/versions/039_item_read_text.py` (new), `app/models.py`, `app/schemas.py`, `app/main.py`, `docs/services/inventory-service.md` | — (parallel with #1) | `py_compile` passes; migration up/down/up OK on MySQL; inventory pytest suite passes; `GET /inventory/items` and `/inventory/{character_id}/items` contain `has_read_text` and **no** `read_text`; admin read/update round-trips `read_text`; the new route 403 without `items:update`; an old item form PUT without `read_text` keeps the stored text. |
| 3 | **Frontend player.** Types + `api/questSources.ts`; extract `QuestOfferCard` from `BoardNoteDetail` (pure move, board UI unchanged); «Прочитать» in `ItemContextMenu` + readable ids + `ItemReadModal` (parchment, quest card, take, «Записка уйдёт в задание»); `DiscoveriesPanel` at the top of `LocationPage` («Вы замечаете…», «Взять задание», «Пройти мимо», refresh on `QUEST_UPDATED_EVENT` / location change); `useWebSocket` routing of `kind: 'discovered'` to `/location/{id}`; journal / history source lines (§3.7). Read `docs/DESIGN-SYSTEM.md` §16 first; document any new class there. Do NOT run git commit / push. | Frontend Developer | DONE | `src/types/quests.ts`, `src/api/questSources.ts` (new), `src/redux/slices/profileSlice.ts`, `src/components/ProfilePage/InventoryTab/ItemContextMenu.tsx`, `.../InventoryTab/ItemReadModal.tsx` (new), `src/components/pages/LocationPage/QuestOfferCard.tsx` (new), `.../LocationPage/QuestBoardModal/BoardNoteDetail.tsx`, `.../LocationPage/DiscoveriesPanel.tsx` (new), `.../LocationPage/LocationPage.tsx`, `src/hooks/useWebSocket.ts`, `src/components/ProfilePage/QuestsTab/QuestDetail.tsx`, `.../QuestsTab/QuestHistoryList.tsx`, (`src/index.css`, `docs/DESIGN-SYSTEM.md` if a class is added) | #1, #2 (contract §3.3 — may start on mocks) | `npx tsc --noEmit` and `npm run build` pass (in the frontend container); no `React.FC`, no new SCSS, Tailwind + DS classes; every API call shows a Russian error; at 360px the read modal, the discovery block and the card fit without horizontal scroll; reading a note shows text + card, taking works and the note disappears when consumed; a place discovery appears on arrival, «Пройти мимо» hides it until the next arrival; the notification click opens the location; board note modal behaves as before. |
| 4 | **Frontend admin.** `QuestEditor` source union `item` / `place` (pickers, consume flag, per-item read text via `setItemReadText`, scene text + hidden flag), «У доски» turn-in for every source with a board picker, NPC turn-in required for item/place, warnings; `ItemForm` «Текст для чтения» (loaded from the admin read); `ItemExpandedPanel` tab «Задание» with the mounted `QuestEditor`; `EditLocationForm` «Находки» (`DiscoveriesEditor`). NPC and board editors unchanged in behaviour. Do NOT run git commit / push. | Frontend Developer | DONE | `src/components/AdminNpcsPage/QuestEditor.tsx`, `src/components/ItemsAdminPage/ItemForm.tsx`, `.../ItemsAdminPage/ItemExpandedPanel.tsx`, `.../ItemsAdminPage/itemTabKeys.ts`, `src/components/AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx`, `.../EditLocationForm/DiscoveriesEditor/DiscoveriesEditor.tsx` (new), `src/api/questSources.ts`, `src/api/items.ts` (if the item type needs `read_text`), `src/types/quests.ts` | #1, #2 (parallel with #3; #3 creates `api/questSources.ts` / types, #4 extends — coordinate) | `tsc` + `build` pass; an admin can create an item quest from the item panel (link items, set read text, consume flag), a place quest from the location form (location, scene text, hidden flag), move a quest between all four sources, set turn-in «У доски» on an item quest; server 400 texts shown; editing an item in the item form does not wipe its read text; 360px OK. |
| 5 | **QA tests (backend).** locations-service `tests/test_quest_items_places.py` (+ `_qa.py`) on SQLite fixtures (create `items` / `character_inventory` with `read_text` in the raw-SQL helpers; mock inventory HTTP): admin validation (4-way, item uniqueness across quests, ≤20, missing item, place needs location + text, source switch clears old data, `turn_in_board_id` rules, deliver target for item/place, merged PUT, list filters `item_id` / `place_location_id` / `source=none`, warnings); **security** — generic accept of item/place quests 409 (with and without `board_id`), item take without the item in the bag 404, read of an item not in the bag 404 with the same text for linked / unlinked items, foreign character on read / readable / take / discoveries / dismiss 403, place take from another location 404, hidden discovery absent from GET / take 404 / unlock push / `client/details`, item quest never in unlock push, SQL-injection / XSS strings in `discovery_text` stored and returned verbatim; **item refund** — accept fails after take (already active / party too few / race) → give-back called with `quest_item_refund:{op}` and ledger `refunded`; give-back failure → `refund_failed` then `retry_item_refunds` gives it back exactly once; stale `taking` without a quest row → re-take replay + refund, with a row → `accepted`; shortage → `not_taken`, no give-back; non-consume quest → no take; party item quest consumes the leader's item once, non-leader 403 with the item untouched; **place** — predicate (requirements hidden vs locked, cooldown / completed / active excluded, faction-hidden), dismiss hides until a `visit_location` batch clears it, notification claimed once per (character, quest), silent claim on GET, batch with arrivals does not break objective progress; **turn-in board** for an item quest (right board ✓, wrong 409, board deleted → journal), FEAT-222 board quests with `turn_in_board_id` NULL unchanged; **anchor** — place quest region = place location, item quest: NPC/board turn-in location, journal → `anchor_location_id` at accept (party: leader's), gold treasury + reputation reward + fail-reputation condition use it; journal / history source fields; **regression** — NPC and board accept / complete / lists unchanged (existing FEAT-219..222 suites green). inventory-service tests: migration-shaped model, `has_read_text` in public payloads without `read_text`, admin round-trip, read-text route auth 403, partial PUT keeps text. | QA Test | DONE | `services/locations-service/app/tests/test_quest_sources_qa.py` (new; task #1 tests: `test_quest_sources_routes.py`), `services/inventory-service/app/tests/test_item_read_text.py` (task #2) — originally planned: `services/locations-service/app/tests/test_quest_items_places.py` (new), `.../tests/test_quest_items_places_qa.py` (new), `.../tests/quest219_sqlite.py` (fixture helpers if needed), `services/inventory-service/app/tests/test_item_read_text.py` (new) | #1, #2 | All new tests pass; full locations-service and inventory-service suites pass in their containers; every D-rule in §3.1 with a server-side effect has at least one test. |
| 6 | **Review.** §3.6 checklist item by item, migrations up/down on MySQL (locations 069, inventory 039), py_compile, both pytest suites, `tsc` + `build`, CLAUDE.md frontend rules (Tailwind, TS, no `React.FC`, DS, 360px, Russian errors), security list §3.4. Live: admin creates an item quest (note with read text) and a place quest (hidden + visible) → issue the note to a character → «Прочитать» → take (note consumed) → progress → turn in at a board; walk into the place location → notification → «Вы замечаете…» → «Пройти мимо» → leave and return → block back → take; generic accept of both via curl → 409; NPC and board quest flows unchanged; zero console / 500 errors. | Reviewer | DONE | all | #1–#5 | Checklist passed, live verification without console / 500 errors. |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS (after the three QA findings were fixed in this round, per PM decision)

#### Fixes made in this round
| # | File | Fix |
|---|------|-----|
| 1 | `services/locations-service/app/quest_sources.py` `_accepted_row` (+ `_accepted_since`, `ACCEPT_CLOCK_SLACK_SECONDS`) | The accept is matched by (character, quest, `source_item_id`) with `accepted_at >= floor(created_at) − 1 s` (whole-second `NOW()` vs a microsecond / rounded-up TIMESTAMP(0) ledger stamp), excluding character quests already owned by another ledger row, earliest first. A stale row can no longer grab a later retake's row or an old run of a repeatable quest; two stale rows with one accept now settle as `accepted` + `refunded` (replay-confirmed) instead of both `accepted` (which could lose a note). Live evidence: the take done in this review wrote ledger `created_at 13:59:34` for `accepted_at 13:59:33` — exactly the case the old `>=` missed. |
| 2 | `services/locations-service/app/main.py` `take_item_quest` | Bag checked before the link: a non-holder always gets 404 «Предмет не найден в сумке» (no item→quest oracle); a holder of an unlinked item gets «Эта записка не открывает задания» (they can read it anyway). |
| 3 | `quest_sources.dismiss_discovery` + `main.dismiss_location_discovery` | Dismiss uses the D9 predicate (`visible_discoveries(include_dismissed=True, quest_ids=[q])`) after `_refresh_quests`: hidden / elsewhere / taken / switched-off / non-place / unknown → the same 404 «Находка не найдена», no state row written; a visible one stays idempotent 200. No busy check (unchanged). |
| — | tests | `test_quest_sources_qa.py`: both xfail tests are normal passing tests; new `test_non_holder_cannot_tell_linked_from_unlinked_over_http`, `test_dismiss_answers_one_identical_404_over_http`, `test_dismiss_of_a_hidden_discovery_once_it_shows`, `test_stale_rows_each_claim_their_own_accept`, `test_stale_row_without_its_own_accept_is_refunded`; split held / not-held in the unlinked test. `test_quest_sources_routes.py`: bag-first order and the one-accept-one-ledger-row semantics. |
| — | docs | §3.1 D6/D7 and §3.3 dismiss contract updated; `docs/services/locations-service.md` (take order, retry matching, dismiss 404). |

#### Review findings (code)
- §3.6 checklist: 4-way source everywhere (`_require_source_take` has explicit npc/item/place/board branches; generic accept → 409 for item/place with or without `board_id`; the only other `accept_quest` caller, dialogue `give_quest`, filters `npc_id` so item/place quests are rejected). Unlock push skips item quests and turns place quests into the discovery claim only while the character stands there; ready push uses the effective turn-in board. `client/details` carries no discovery data.
- Security: new routes authenticated (read / readable / discoveries GET = `require_private_access`; take / dismiss = JWT + ownership; takes add `check_not_activity_locked`); `read_text` absent from public inventory payloads (verified live: `/inventory/items`, `/inventory/items/1189`, `/inventory/761/items`); all SQL parameterised; texts rendered as plain text (`whitespace-pre-wrap`, no `dangerouslySetInnerHTML`); errors in Russian.
- Migrations: 069 idempotent (schema checks), FK-backing named indexes, MySQL-only FKs on existing tables, inline FKs on new tables, no ENUM, revision id 22 chars, downgrade switches off item/place quests and drops FKs before indexes; 039 plain nullable TEXT, idempotent. Both are applied on local MySQL (`069_quest_items_places`, `039_item_read_text`). Up/down/up was verified by Backend Dev; not repeated here to keep the local test data (a downgrade drops `quest_source_items`).
- Frontend: TS only, Tailwind + DS classes (`book-page`, `lore-*`, `btn-line`, `rounded-card`), no `React.FC`, no new SCSS, every API call has a Russian toast / inline error, `ModalShell` for the read modal.
- Pre-existing, not FEAT-223: `tests/test_houses.py` is flaky inside the running dev container (`test_a_cellar_is_a_storage`, `test_a_sale_writes_the_guests_out` fail intermittently in a full run, pass alone); see the clean-container run below.

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS (0 errors)
- [x] `npm run build` (frontend container) — PASS
- [x] `py_compile` (all touched locations / inventory files, migrations, tests) — PASS
- [x] `pytest` inventory-service — PASS (2677 passed, 1 skipped)
- [x] `pytest` locations-service — FEAT-223 files 101 passed; full suite in a clean python:3.10 container, `--asyncio-mode=auto`: PASS — 4833 passed, 3 skipped, **0 xfailed**, 0 failed (QA: 4820 passed / 9 skipped / 2 xfailed; +5 new tests, the 2 former xfails now pass; skip count differs by environment)
- [x] `docker compose config` — PASS
- [x] Live verification (Chrome, localhost) — PASS

#### Live Verification Results
- Character Аэлис (761), location 197 «Холм Эха», item 1189, quests 990036 / 990037 / 990038.
- Location page: «Вы замечаете…» block rendered; card expands; «Пройти мимо» → block hidden; API probes after the fix: repeat dismiss 200, dismiss of a taken / unknown / wrong-location discovery 404 «Находка не найдена», generic accept of a place quest 409, item take of a non-held item 404 «Предмет не найден в сумке»; after the dismissal was cleared (simulated arrival) the block came back and «Взять задание» → `POST /discoveries/990037/take` 200.
- Inventory: «Прочитать» on the note → parchment modal with text + quest card → «Взять задание» → 200, note left the bag, ledger `accepted` with the new character quest.
- Admin: item 1189 «Основное» shows «Текст для чтения (98/5000)»; tab «Задание» lists the linked quest, editor opens with source «Предмет (записка)», «Текст записки» editor opens (nothing saved). Location 197 → «Находки» section lists 990037 / 990038; editor opens with source «Место (находка)», location chip, scene text, hidden-flag checkbox (nothing saved).
- Board modal (Доска старосты) and a board note (shared `QuestOfferCard`) render as before.
- 360px (same-origin iframe): location page `scrollWidth == clientWidth`, discovery block with the expanded card has no element past the viewport.
- Console errors: NONE; all `/locations/*` requests 200 (expected 404/409 only for the deliberate probes).
- Local test data touched: the review took 990037 and 990036 once; 990037's row was deleted afterwards so the discovery is visible again; 990036 is active with note 1189 consumed (re-issue the note to repeat the read flow).

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-13 — PM: фича создана. Пользователю очень понравились задания из предметов и мест; делать по этапам, решения по умолчанию записаны в §1.
[LOG] 2026-12-13 — Codebase Analyst: анализ готов (§2). Точка прихода в локацию уже есть (visit_location из character-service → batch в locations-service); главный риск — принятие задания сейчас проверяет место только для досок, предмет/место пришлось бы обобщить; рекомендован гибрид: текст записки у предмета (inventory), связь предмет→задание и состояние находок — в locations-service.
[LOG] 2026-12-13 14:10 — Architect: спроектировано 6 задач и 8 новых/изменённых API-контрактов (locations 069 + inventory 039). Обычное «взять задание» больше не принимает задания из предметов и мест; записка забирается через журнал операций с возвратом при сбое; скрытые находки не светятся ни в уведомлениях, ни в ответах; край задания из записки со сдачей в журнале фиксируется при взятии; текст записки отдаётся только держателю предмета (в публичных данных предмета — лишь флаг has_read_text).
[LOG] 2026-12-13 — Backend Developer: задача 2 (inventory-service) готова. Миграция 039_item_read_text (items.read_text TEXT NULL, ENUM не трогали) применена локально, проверено up→down→up. В публичных и внутренних данных предмета — только флаг has_read_text, сам текст — в админском чтении/создании/правке предмета (ItemAdminRead) и в новом PUT /inventory/admin/items/{id}/read-text (право items:update). Подтверждено тестом: изъятие сначала проверяет ключ операции, потом количество — повтор того же ключа после ухода записки даёт replayed, а не нехватку. Добавлен tests/test_item_read_text.py (57 тестов, включая 401/403, XSS/SQL-строки хранятся как есть, текст не утекает); два старых теста обновлены под новую голову миграций и тело админского чтения. Весь набор: 2677 passed, 1 skipped. Документация inventory-service обновлена.
[LOG] 2026-12-13 — Backend Developer: задача 1 (locations-service) готова. Миграция 069_quest_items_places применена локально (проверено up→down→up и повторный прогон поверх готовой схемы). Источник задания — явный выбор из четырёх (житель/доска/записка/находка); обычное «взять задание» для записок и находок закрыто (409). Записка: чтение только держателю, забор через журнал quest_item_takes с возвратом и добором при сбое (ключи quest_item_take/quest_item_refund). Находка: блок считается при каждом чтении, «Пройти мимо» сбрасывается приходом в локацию, уведомление «вы что-то заметили» — один раз на задание; скрытые находки нигде не светятся. Доска сдачи теперь у любого источника (turn_in_board_id), край задания из записки со сдачей в журнале фиксируется при взятии. Новые тесты tests/test_quest_sources_routes.py (34). Весь набор: 4762 passed, 9 skipped. Документация locations-service обновлена.
[LOG] 2026-12-13 — Frontend Developer: задача 4 (админка) готова. Редактор заданий: источник из четырёх (житель / доска / предмет-записка / место-находка); для предмета — выбор предметов (до 20), «Забирать предмет при взятии», у каждого предмета значок «Есть текст / Нет текста / Удалён» и редактор «Текст записки» (сохраняется сразу у предмета, отдельный маршрут inventory); для места — локация, текст сцены (до 2000) и «Показывать, только когда требования выполнены». «У доски» доступно для любого источника с выбором доски (для задания с доски пусто = своя доска). В форме предмета — «Текст для чтения» (до 5000; отправляется только если правили, иначе хранимый текст не затирается); новая вкладка «Задание» у сохранённого предмета. В редакторе локации — раздел «Находки». Список «Задания без доски» переименован в «Задания без источника» с причиной. tsc и build проходят; проверено вживую на localhost (создано задание из предмета, текст записки сохранён, сохранение формы предмета текст не стёрло; тестовые данные удалены).
[LOG] 2026-12-13 — Frontend Developer: задача 3 (игрок) готова. Карточка задания вынесена в общий QuestOfferCard (доска выглядит и работает как раньше); в инвентаре у записок действие «Прочитать» → окно-пергамент с текстом и заданием, «Взять задание»/«Взять для отряда», подсказка «Записка уйдёт в задание»; на странице локации блок «Вы замечаете…» с «Взять задание»/«Пройти мимо»; уведомление «вы что-то заметили» ведёт в локацию; в журнале, истории и проваленных — «Найдено: записка «…»» / «Найдено в локации «…»». tsc и сборка в контейнере проходят. Живая проверка на Аэлис (761) в Холме Эха: записка прочитана и взята (ушла из сумки), находка «Пройти мимо» → после прихода снова видна + уведомление со ссылкой на локацию → взята; 360px без горизонтальной прокрутки, ошибок в консоли нет. Тестовые данные: предмет 1189, задания 990036 (записка), 990037/990038 (находки в локации 197).
[LOG] 2026-12-13 — QA Test: задача 5 готова. Добавлен tests/test_quest_sources_qa.py в locations-service (60 тестов: 58 проходят, 2 помечены xfail как найденный баг). Покрыто: обычное «взять» закрыто для записок/находок по HTTP (с доской и без); взятие записки — чужой персонаж, непривязанный/выключенный предмет одним 404, забирать/не забирать, возврат записки ровно один раз при любой ошибке, 502 оставляет «taking», добор устаревших строк (нехватка/неизвестно/свежие/чужие), повтор через журнал; групповое — лидер тратит записку один раз, не-лидеру отказ без касания записки; занятость (взять нельзя, читать и «пройти мимо» можно). Находки: один и тот же 404 на «не здесь/скрыто/нет такого/чужая локация», скрытая находка не светится ни в GET, ни в уведомлениях, ни в client/details; видимая закрытая — с замком и без пуша; «Пройти мимо» до прихода именно в эту локацию; пуш один раз навсегда; групповые находки. Край задания, доска сдачи для житель/записка/находка, валидация админки по HTTP, поля источника в журнале/истории/проваленных, регрессия НПС (эталон FEAT-222) и досок, безопасность (SQLi/XSS как есть, отрицательные/огромные id, без токена/чужой). Тесты inventory-service не добавлял — test_item_read_text.py уже покрывает всё из §4. Весь набор locations-service: 4820 passed, 9 skipped, 2 xfailed.
[LOG] 2026-12-13 — QA Test: найден баг (не исправлял, тесты xfail): quest_sources._accepted_row сравнивает accepted_at (NOW(), целые секунды) с created_at журнала записок (python, микросекунды; в MySQL TIMESTAMP(0) ещё и округляется вверх) — принятие в ту же секунду не распознаётся, и записка возвращается, хотя задание взято (записка + задание). Сценарии: исключение после коммита принятия; зависшая строка «taking», добираемая через 5 минут.
[LOG] 2026-12-13 15:00 — Reviewer: начал проверку; по решению PM исправляю три находки QA в этом же раунде.
[LOG] 2026-12-13 15:20 — Reviewer: баг с возвратом записки исправлен — принятие ищется с запасом в секунду и только среди строк, не занятых другой записью журнала; оба xfail-теста теперь обычные и проходят.
[LOG] 2026-12-13 15:20 — Reviewer: закрыты две утечки: взятие по записке сначала проверяет сумку (чужой предмет — всегда «Предмет не найден в сумке»), «Пройти мимо» отвечает одним 404 на скрытое / не здесь / взятое / несуществующее. Тесты и документация обновлены.
[LOG] 2026-12-13 16:30 — Reviewer: проверка завершена, результат PASS. tsc и сборка проходят; locations-service 4833 passed (0 xfail), inventory-service 2677 passed; вживую на Аэлис: находка (пройти мимо → вернулась → взята), записка (прочитана, взята, ушла из сумки), вкладка «Задание» у предмета и «Находки» в локации открываются, доска работает, 360px без прокрутки, ошибок в консоли нет.
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Задания из предметов и мест готовы (ревью PASS после исправлений).

- Записка = обычный предмет с «Текстом для чтения» (до 5000 знаков). В инвентаре «Прочитать» → окно-пергамент с текстом и заданием → «Взять задание». Записка по умолчанию уходит в задание (настраивается); при сбое взятия возвращается в сумку ровно один раз.
- Текст записки не попадает в публичные данные предметов — читать может только владелец.
- Находка в локации: блок «Вы замечаете…» с «Взять задание» / «Пройти мимо» (до следующего прихода), уведомление «В локации «…» вы что-то заметили» один раз. Тайные находки не видны и не угадываются ни через один ответ сервера.
- Сдача у доски доступна заданиям любого источника (любая доска).
- Край для наград/репутации: место находки; для записки — место сдачи, при сдаче из журнала — место персонажа при взятии.
- Админка: источники «Предмет»/«Место» в редакторе задания, вкладка «Задание» и «Текст для чтения» у предмета, раздел «Находки» в локации, «Задания без источника».
- Исправлено на ревью: возврат записки при взятом задании (совпадение в одну секунду), перебор id предметов, угадывание тайных находок через «Пройти мимо».
- Тесты: locations 4833 passed, inventory 2677 passed, tsc/build чистые, живая проверка в Chrome.

Решения по умолчанию: записка забирается при взятии; находка невидима до выполнения требований; «Пройти мимо» — до следующего прихода; пост не нужен; комнаты подземелий — позже. Если находка стала доступна, пока персонаж уже стоит в локации, блок появится после обновления страницы, без уведомления.
Порядок деплоя: inventory 039 вместе с locations 069 (один коммит).

