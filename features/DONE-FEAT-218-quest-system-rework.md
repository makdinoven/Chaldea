# FEAT-218: Ремонт системы квестов

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-12 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Квесты бедны по механикам, а существующие «трекеры» в основном сломаны (см. анализ, раздел 2). Пользователь решил: **эта фича — только ремонт существующего**; новые механики (цепочки, этапы, выбор награды, условия в диалогах, новые цели, ежедневные/таймеры/провал, уведомления, групповые квесты) — отдельной фичей потом. Общий принцип квестов (взять у НПС через диалог, цели, журнал, награды) сохраняется.

### Бизнес-правила (ремонт)
1. **Счётчики целей** доходят ровно до цели (N из N), без застревания на N-1; кнопка сдачи появляется.
2. **Без двойного счёта** убийств для «любой моб» / «любой противник».
3. **Убийства засчитываются** и за морских монстров, охрану караванов, мобов абордажа и т.п. (все бои с мобами); засчитываются и союзникам, павшим в выигранном бою.
4. **Сохранение квеста в админке не стирает прогресс** игроков (правка названия/описания/наград не трогает цели; изменение целей сохраняет прогресс совпадающих целей).
5. **«Собрать»**: считаются предметы, которые лежат в инвентаре (из любого источника — ремесло, сбор, торговля, аукцион, магазин, награды); при сдаче квеста предметы забираются.
6. **«Поговорить с НПС»**: засчитывается, когда игрок открыл диалог с этим НПС (то есть после поста «Диалог с НПС»).
7. **«Доставить»**: игрок приносит предмет нужному НПС — в диалоге с ним предмет забирается, цель засчитывается.
8. **«Особое»**: отмечается вручную — админ/модератор ставит «выполнено» в админке (например, за удачный отыгрыш).
9. **«Убить»** без уточнения убирается из админки; уже созданные такие цели превращаются в «Убить конкретного моба», если моб указан, иначе — в «любого моба».
10. **«Посетить локацию»** засчитывается при любом способе попасть в локацию (переход, быстрый переход, корабль, караван, группа, телепорт и т.д.).
11. **Ежедневные** квесты обнуляются раз в сутки, как и задумано.
12. **Повторяемые**: история всех выполнений хранится; повторное взятие не стирает отметку о прошлом выполнении (перки и фракции не слетают).
13. **Награда-предмет** не теряется молча: если выдача не удалась — игрок видит ошибку, выдачу можно повторить (как с деньгами/опытом — один раз, без дублей). В журнале у предметов-наград видны название и картинка.
14. **Действия в диалогах НПС** работают все:
    - магазин — открывает торговлю этим НПС;
    - телепорт — переносит в указанную локацию;
    - начать бой — бой с указанным мобом;
    - обучение навыку — выдаёт навык;
    - выдать предмет / деньги / опыт — **один раз на персонажа** за каждую реплику; деньги — из казны края, как остальные выплаты;
    - **лечение — настраиваемое**: админ в реплике задаёт, бесплатно или за плату (и сколько лечит).
15. **Прод**: разово починить зависший прогресс (цели, застрявшие на N-1, и т.п.).

### UX / Пользовательский сценарий
- Игрок берёт квест, выполняет цели — счётчики идут честно до конца, появляется «Сдать задание», награды приходят полностью.
- В диалоге с НПС кнопки действий реально что-то делают; бесплатные выдачи — только один раз.

### Edge Cases
- Игрок сдаёт «Собрать», а предметов уже меньше, чем нужно (продал/использовал) — сдать нельзя, счётчик показывает текущее количество.
- Админ удалил цель, по которой у игроков был прогресс — прогресс этой цели пропадает, остальные целы.
- Выдача предмета-награды упала посреди сдачи — квест сдан, предмет довыдаётся при повторе, без дублей.

### Вопросы к пользователю
- [x] Что не так → бедное по механикам, принцип нравится; сначала починить имеющееся, механики потом.
- [x] Решения по ремонту 1–7 → «как предлагаешь»; лечение — настраиваемое.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### 2.0 TL;DR

- The quest core lives entirely in **locations-service** (async SQLAlchemy + raw SQL): 4 tables (`quests`, `quest_objectives`, `character_quests`, `character_quest_progress`), admin CRUD, player accept / journal / complete / abandon, and one generic event sink `crud.auto_progress_quests` (`crud.py:6090`).
- Of the **16 objective types** the admin UI offers, **4 have no emitter at all** (`kill` — the default for a new row, `talk_to`, `deliver`, `custom`). Of the 12 "live" ones, **every objective with `target_count > 1` is effectively broken** by an off-by-one in the progress UPDATE (verified live on MySQL 8, see 2.2.1), and `kill_mob_any` / `defeat_any` are **double-counted** per kill.
- Editing a quest in the admin **wipes the progress of every player who has it active** (objectives are deleted+recreated, progress rows cascade away) — see 2.2.4.
- Quest type `daily` is cosmetic (never resets); `repeatable` works but erases the previous completion record.
- 6 of the 9 dialogue-node actions in the dialogue editor have no implementation anywhere; `open_shop` only shows a toast and `heal` shows a fake «Вы исцелены!». Only `give_quest` works.

### Affected Services

| Service | Role in quests | Files |
|---------|----------------|-------|
| locations-service | owner: tables, admin CRUD, accept/journal/complete/abandon, progress engine, dialogue trees, post/move emitters | `app/models.py:465-605`, `app/schemas.py:1298-1530`, `app/crud.py:4511-4590, 5515-6275`, `app/main.py:116-137, 1163-1178, 1741-1763, 1998-2004, 2779-2876, 3571-4083, 4671-4690`, `app/houses.py:1843-1844`, migrations `017`, `019`, `054`, `056`, `058` |
| battle-service | emitter: `defeat_any` / `kill_mob` / `kill_mob_any` / `defeat_npc` after PvE/PvP | `app/main.py:703-900` (`_track_cumulative_stats`) |
| inventory-service | emitter: `collect` on item grant (only one of several grant paths) | `app/main.py:650-710` (`_add_item_to_inventory_core`) |
| character-service | reward sink: reputation / fame / faction points (idempotent); reads `character_quests` for faction conditions | `app/faction_api.py:244`, `app/faction_crud.py:127-146`, `app/faction_core.py:213, 316, 366` |
| character-attributes-service | consumer: perk condition `quest` (by id via HTTP, by count via `quests_completed` cumulative stat) | `app/perk_evaluator.py:98-115, 168-180`, `app/models.py:186` |
| battle-pass-service | `quest_complete` mission type exists but is a **stub (always 0)** | `app/crud.py:22`, `app/schemas.py:285` |
| frontend | admin QuestEditor + DialogueEditor in NPC panel; player NpcDialogueModal, NpcQuestsModal, Profile «Задания» tab | see 2.4 / 2.5 |

### Existing Patterns
- Sync/Async: locations-service async (aiomysql); quest code mixes ORM (`Quest`, `QuestObjective` with `selectinload`) and raw `text()` SQL (all player-side reads/updates).
- Auth: admin quest/dialogue routes `Depends(get_admin_user)` (no granular `quests:*` permission); player routes JWT + `verify_character_ownership` + `check_not_activity_locked` (accept/complete); journal/NPC list `visibility.require_private_access`; event sink `/quests/internal/*` gated by `verify_internal_token` + nginx 403.
- Cross-service reward calls are made **after** the DB commit, with one retry and idempotency keys (`quest_reward:cq:{id}`, `fame:quest:cq:{id}`, `faction:quest:cq:{id}`); item rewards have neither retry nor idempotency.
- Alembic is set up (`alembic_version_locations`), latest quest-related revision `058_quest_faction_vouchers`.

### Cross-Service Dependencies
```
battle-service ──HTTP──> locations-service  POST /locations/quests/internal/auto-progress   (per winner x per defeated enemy x 2-3 events)
inventory-service ──HTTP──> locations-service POST /locations/quests/internal/auto-progress  (event collect, per item grant via _add_item_to_inventory_core)
locations-service (BackgroundTasks) ──in-process──> crud.auto_progress_quests  (posts, moves, quest completion)
locations-service ──HTTP──> inventory-service  POST /inventory/internal/characters/{id}/items  (reward items; this itself fires `collect` back)
locations-service ──HTTP──> character-service  POST /characters/internal/reputation/apply | /fame/apply | /factions/quest-completed
locations-service ──HTTP──> character-attributes-service POST /attributes/cumulative_stats/increment (quests_completed, total_gold_earned)
character-attributes-service ──HTTP──> locations-service GET /locations/quests/internal/check-completed  (perk condition)
character-service ──SQL (shared DB)──> character_quests / quests  (faction conditions, rank requirements)
```

---

### 2.1 Data model

**`quests`** (`models.py:519-546`; migration `019_add_quest_tables.py`, extended by `054_reputation_gates`, `056_quest_fame`, `058_quest_faction_vouchers`)

| Column | Meaning |
|---|---|
| `npc_id` INT (no FK) | quest giver (`characters.id` of the NPC). One giver, no separate turn-in NPC |
| `title`, `description` | text |
| `quest_type` VARCHAR(50) | free string; UI offers `standard` / `daily` / `repeatable` (`QuestEditor.tsx:109-113`). Only `repeatable` has backend semantics (`crud.py:5868`); `daily` behaves exactly like `standard` (never resets, cannot be retaken) |
| `min_level` | gate; quests above the level are **silently hidden** from the NPC list (`crud.py:5761`), not shown as locked |
| `reward_currency`, `reward_exp`, `reward_items` JSON `[{item_id, quantity}]` | rewards |
| `is_active` | admin toggle |
| `reputation_reward` / `min_reputation_tier` (FEAT-197) | region reputation reward (NULL = action default +10) and tier gate |
| `min_fame_tier` / `fame_reward` (FEAT-199) | fame gate and reward |
| `faction_id` / `min_faction_rank_id` / `faction_points_rewards` (FEAT-205) | members-only quest, rank gate, faction points |

**`quest_objectives`** (`models.py:549-560`): `quest_id` FK CASCADE, `description`, `objective_type` VARCHAR(50) (free string, **no validation** server-side — `schemas.py:1346-1351`), `target_id` INT NULL (single target), `target_count`, `sort_order`. No location filter, no AND/OR, no stage semantics, no optional flag.

**`character_quests`** (`models.py:563-578`): `character_id`, `quest_id`, `status` VARCHAR(20) in {`active`, `completed`, `abandoned`} (no `failed`/`expired`), `accepted_at`, `completed_at`; `UNIQUE(character_id, quest_id)` -> **one row per character per quest ever**; re-taking a repeatable/abandoned quest **DELETEs** the previous row (`crud.py:5871-5874`), so completion history of repeatables is lost (perk / faction conditions "quest X completed" become false while it is re-active).

**`character_quest_progress`** (`models.py:581-591`): `character_quest_id` FK CASCADE, `objective_id` FK **ON DELETE CASCADE**, `current_count`, `is_completed`.

**Dialogue** (`models.py:465-491, 594-605`; migration `017`): `dialogue_trees(npc_id, title, is_active)`, `dialogue_nodes(npc_text, is_root, sort_order, action_type, action_data JSON)`, `dialogue_options(node_id, text, next_node_id, sort_order)`. No conditions on options/nodes (no "if quest X active/completed", no stat/reputation checks), no per-character dialogue state.

**Requirements that exist:** level, NPC reputation tier + quest reputation tier, fame tier, faction membership + rank (secret-faction quests hidden). **Missing:** prerequisite quest, class/race/subclass, item possession, time window, max active quests, cooldown.

**Rewards that exist:** gold (econ ledger, from the giver's region treasury, `main.py:3882-3896`), XP (direct SQL into `character_attributes.passive_experience` with XP-book multiplier, `crud.py:6251`), items (inventory-service HTTP), reputation, fame, faction points. **Missing:** reward choice, skill/recipe/title/perk unlock, house voucher (exists for faction ranks only), next-quest unlock.

### 2.2 Objective trackers — who advances what

Event -> objective-type matching is in `crud.auto_progress_quests` (`crud.py:6090-6234`): event `kill_mob` matches types `kill_mob, kill_mob_any, defeat_any` (+`kill_mob_tier` if `meta.tier`); event `defeat_npc` matches `defeat_npc, defeat_any`; events `visit_location, write_posts, write_post_in_location, write_chars, write_chars_in_location, talk_to, collect, complete_quest, kill_mob_any, defeat_any` match only their own type (`crud.py:6146-6161`); any other event returns `[]`. Target filter = `target_id` equality, NULL target = any (`crud.py:6182-6207`).

| # | objective_type (UI label) | Admin can create? | Who emits the event (file:line) | Verdict |
|---|---|---|---|---|
| 1 | `kill` «Убить» — **default type of a new objective row** (`QuestEditor.tsx:339`) | yes | nobody; not in the matcher | **DEAD** |
| 2 | `kill_mob` «Убить моба (конкретного)» (target = mob template) | yes (mob picker -> template id) | battle-service `main.py:870-875` (`target_id = active_mobs.mob_template_id`) | **PARTIAL** — off-by-one (2.2.1); not counted for sea-raid monsters / caravan guards / boarding mobs (2.2.3); only alive winners |
| 3 | `kill_mob_any` «Убить любого моба» | yes | battle-service `main.py:870-879` — sent as event `kill_mob` **and** as event `kill_mob_any` | **BROKEN** — +2 per kill (2.2.2) + off-by-one |
| 4 | `kill_mob_tier` «Убить моба тира» (target 1/2/3) | yes (fixed select) | battle-service via `kill_mob` + `meta.tier`; `tier_map` (`crud.py:6191`) matches `mob_templates.tier` enum | **PARTIAL** — off-by-one; same mob gaps as #2 |
| 5 | `defeat_npc` «Победить НПС» (target = NPC character) | yes (NPC picker) | battle-service `main.py:880-885` (enemy `is_npc` without an `active_mobs` row) | **PARTIAL** — off-by-one; also fires for despawned raid mobs (other target, harmless) |
| 6 | `defeat_any` «Победить любого противника» | yes | battle-service `main.py:866` (always) **and** via `kill_mob`/`defeat_npc` matching | **BROKEN** — +2 per mob/NPC, +1 per PvP player |
| 7 | `collect` «Собрать» (target = item) | yes (item picker) | inventory-service `main.py:697-707`, only in `_add_item_to_inventory_core` | **PARTIAL** — 2.2.5: counts receipt not possession; misses crafting/gathering/trade/auction/refining/unpacking; counts shop purchases and quest-reward items; off-by-one |
| 8 | `talk_to` «Поговорить» (target = NPC) | yes (NPC picker) | **nobody** — `get_npc_dialogue` (`main.py:2779`) and `choose_dialogue_option` (`main.py:2828-2876`) never emit | **DEAD** |
| 9 | `visit_location` (target = location) | yes | `move_and_post` `main.py:1742-1746`, `quick_move` `main.py:1999-2003` | **PARTIAL** — works (target_count 1) via these 2 routes only; sea travel, caravans/escort, party moves, teleports, jail transfers etc. (~15 other writers of `current_location`) don't emit |
| 10 | `write_posts` | yes | `create_post` `main.py:1164-1166`, `move_and_post` `main.py:1750-1752`, house posts `houses.py:1843` | **PARTIAL** — off-by-one for count > 1 |
| 11 | `write_post_in_location` | yes | `main.py:1167-1170`, `main.py:1753-1756` | **PARTIAL** — off-by-one |
| 12 | `write_chars` (increment = chars) | yes | `main.py:1171-1174`, `main.py:1757-1760`, `houses.py:1844` | **MOSTLY WORKS** — big increments usually jump past the window, but a post ending in `[target-inc, target-1]` is flagged done below target and freezes |
| 13 | `write_chars_in_location` | yes | `main.py:1175-1178`, `main.py:1761-1764` | same as #12 |
| 14 | `complete_quest` (target = quest) | yes (quest picker) | `complete_quest` `main.py:3967` | **PARTIAL** — counts only if the chain quest is already active when the target quest is turned in; no retroactive check; no "requires quest X" accept gate, so not a real chain |
| 15 | `deliver` «Доставить» | yes | nobody | **DEAD** |
| 16 | `custom` «Особое» | yes | nobody; the manual route `POST /quests/internal/progress/update` (`main.py:4671-4690`) is internal-only with **zero callers**, no admin UI to tick it | **DEAD** (quest can never be completed) |

Also: `get_available_quests_for_npc` drops `target_id` from objectives (`crud.py:5794-5796`), so the player never sees *which* mob/location/item is meant except via free-text description.

#### 2.2.1 Off-by-one in the progress UPDATE (main cause of "trackers don't work") — VERIFIED
`crud.py:6211-6218` (identical in `update_quest_progress`, `crud.py:6009-6014`):
```sql
SET current_count = LEAST(current_count + :inc, :target),
    is_completed  = CASE WHEN current_count + :inc >= :target THEN 1 ELSE 0 END
```
MySQL evaluates single-table UPDATE assignments **left to right**, so `is_completed` sees the *already incremented* `current_count`. Verified on local MySQL 8 with a TEMPORARY table: rows with count 0 / 3 / 4, inc 1, target 5 -> `(1, 0)`, `(4, 1)`, `(5, 1)` — count 4 is flagged completed. Consequences:
1. With `inc = 1` and `target_count = N > 1`, the objective is flagged `is_completed = 1` at `N-1`.
2. The sink's query filters `cqp.is_completed = 0` (`crud.py:6137`) -> the objective **never advances again** and stays at `N-1/N` forever.
3. The frontend decides readiness by `current_count >= target_count` (`questModel.ts:56-58`) and only then shows «Сдать задание» (`QuestDetail.tsx:166`) -> the player sees "4/5" and no button, forever. (The backend would accept `/complete`, it checks `is_completed`.)
4. Combined with double counting (2.2.2): `kill_mob_any` with target 2 or 3 freezes after **one** kill.
Tests did not catch it: no test runs the progress engine against MySQL (SQLite evaluates SET with the old values).
The local DB has 1 quest and 0 objectives (stale seed; real content is on prod — not queried), so affected live rows were not counted. Query to find them: `SELECT ... FROM character_quest_progress p JOIN quest_objectives o ON o.id = p.objective_id WHERE p.is_completed = 1 AND p.current_count < o.target_count`.

#### 2.2.2 Double counting from battle-service
Per defeated mob battle-service posts 3 events (`main.py:866-879`): `defeat_any`, `kill_mob`, `kill_mob_any`. Event `kill_mob` already matches `kill_mob_any` and `defeat_any` (`crud.py:6146-6150`) -> those two objectives get +2 per mob; per defeated plain NPC `defeat_any` gets +2 (`defeat_any` event + `defeat_npc` matching). Response codes are not checked (`main.py:887-893`, only exceptions logged); calls are sequential HTTP requests inside the battle-finish path (winners x enemies x 3).

#### 2.2.3 Mob identification gaps
battle-service resolves a mob via `active_mobs` (`main.py:739-753`) inside `_track_cumulative_stats`, which runs **after** `_notify_caravan_battle_end` / `_notify_sea_battle_end` / `_notify_sea_boarding_end` (`main.py:3519-3523` vs `3591`). Sea raids despawn their monsters synchronously (character-service `sea_raid_crud.py:411-424` -> `crud.despawn_dungeon_mobs` deletes the `active_mobs` rows), so those kills are classified as plain NPC -> `defeat_npc`/`defeat_any`, never `kill_mob*`. Caravan guards (`caravan_raid_crud.py:918 despawn_guards`) and boarding mobs (`sea_boarding.py:436`) very likely behave the same (not traced to the line). Dungeon mobs are fine (dungeon callback runs later, `main.py:3627`). Only participants with `hp > 0` on the winning side progress (`main.py:773-777`): a party member who fell in a won fight gets nothing.

#### 2.2.4 Editing a quest wipes active progress
`update_quest` (`crud.py:5675-5690`) deletes all `quest_objectives` and re-inserts them whenever `objectives` is in the payload — and `QuestEditor` **always** sends `objectives` (`QuestEditor.tsx:447-452`). `character_quest_progress.objective_id` is `ON DELETE CASCADE` (migration 019) -> every active player's progress rows vanish. Afterwards the journal shows the quest with 0 objectives; `isQuestComplete` requires `objectives.length > 0` (`questModel.ts:57`) -> no turn-in button, while `check_quest_completable` (`crud.py:6040-6070`, counts incomplete rows = 0) would let the API complete it instantly. Fixing a typo in a title bricks the quest for everyone holding it (only abandon + re-accept recovers).

#### 2.2.5 `collect` semantics
Fires only from `_add_item_to_inventory_core` (inventory `main.py:650-707`), used by: battle loot (`battle-service main.py:594`), dungeon loot (`dungeon-service http_clients.py:318`), ground-loot pickup (`locations main.py:2526`), NPC shop **buy** (`main.py:3283`), shop sell-failure refund (`main.py:3000`), **quest reward items** (`main.py:3927`), battle-pass rewards, caravan raid loot, faction rewards, admin give. NOT from: crafting (`crud.py:1924 execute_craft`), gathering (`crud.py:4257 award_gathering`), refining (`crud.py:2336`), trade (`crud.py:1159`), auction/storage claim (`crud.py:3684`), backpack unpack (`main.py:4086`, `backpack.py:141`), house storage (`house_storage.py:253`). Items are never checked or consumed at turn-in; nothing counts what the player already holds.

#### 2.2.6 Silent-failure risks
- `_auto_progress_quest` swallows every exception with a warning (`main.py:134-137`) — by design, no metric.
- battle-service ignores response codes (`main.py:887-893`); inventory-service ignores the response entirely (`main.py:699-705`).
- Unknown `objective_type` strings are accepted (`schemas.py:1348` is a comment, not a validator) and silently never match.
- Reward items: non-200 from inventory is only `logger.warning`'d (`main.py:3933-3939`); the player still gets «Квест выполнен! Награды получены.» and the item is lost (no retry, no idempotency, no compensation).
- Journal reward chips read `item_name` / `item_image` (`QuestDetail.tsx:148-153`, type `questModel.ts:12-17`) but the API returns only `{item_id, quantity}` (`crud.py:5926-5931`) -> rewards render as a nameless «?» with «×N».

### 2.3 Flow end to end

1. **Discover.** Location page -> NPC -> `NpcQuestsModal` loads `GET /locations/npcs/{npc}/quests?character_id=` (`main.py:3645` -> `crud.py:5721`) + `GET /npcs/{npc}/dialogue-quest-ids` (`crud.py:4511`). Quests above `min_level` are filtered out; reputation/fame/faction gates come back as `locked_reason`; secret-faction quests hidden. Quests linked to a `give_quest` dialogue node show "take via dialogue" instead of an accept button (`NpcQuestsModal.tsx:226`) — UI only; the API accepts them directly.
2. **Dialogue.** `GET /npcs/{npc}/dialogue?character_id=` (`main.py:2779`) requires an `npc_dialogue` intent post on the NPC's location (`crud.check_action_gate`) + NPC reputation tier. `POST /npcs/{npc}/dialogue/{node}/choose` (`main.py:2828`) is pure navigation: no gate re-check, no check that the node belongs to `npc_id`, no side effects, no events. Node actions run **client-side** in `NpcDialogueModal.handleAction` (`NpcDialogueModal.tsx:95-125`): `give_quest` -> `POST /quests/{id}/accept`; `open_shop` -> toast only; `heal` -> fake success toast; `teleport`, `give_item`, `give_gold`, `give_xp`, `start_battle`, `train_skill` (offered in `DialogueEditor.tsx:68-77`) -> nothing (button shows the raw code, click does nothing).
3. **Accept.** `POST /quests/{id}/accept` (`main.py:3662` -> `crud.py:5816`): ownership, activity lock, level, faction, reputation, fame gates; no location / NPC-proximity / intent-post check; no prerequisite quest; no active-quest limit. Creates `character_quests` + one progress row per objective.
4. **Journal.** Profile -> «Задания» tab (`QuestsTab.tsx:54`) -> `GET /quests/active` (`crud.py:5901`) — active quests only; no completed history, no map/location tracking, NPC location not shown.
5. **Progress.** Event sink (2.2). No player notification on progress or "ready to turn in" (no RabbitMQ / SSE publish in quest code, although `locations-service/app/rabbitmq_publisher.py` exists).
6. **Turn-in.** From the **journal**, anywhere (`QuestsTab.tsx:87` -> `main.py:3829`): no need to return to the NPC. Order: XP-book lookup -> conditional `active->completed` (`crud.py:6073`) -> gold via ledger with idempotency key -> XP -> **commit** -> items (HTTP, no retry) -> reputation / fame / faction (HTTP, 1 retry, idempotent, never fail the completion) -> cumulative stats `quests_completed` -> `complete_quest` event. Concurrency-safe for gold/XP (FEAT-181, tested).
7. **Abandon.** `POST /quests/{id}/abandon` (`crud.py:6237`) -> status `abandoned`; progress rows kept; re-accept deletes the row and starts over.
8. **Fail / timers / expiry:** none. No deadline columns, no scheduled job, no failure conditions (death, leaving region, NPC death).

### 2.4 Admin tooling
- Admin -> NPCs -> expandable NPC panel -> tabs «Диалоги» / «Задания» (`AdminNpcsPage/NpcExpandedPanel.tsx:83-85`).
- `QuestEditor.tsx` (1005 lines, Tailwind): title, description, type (standard/daily/repeatable), min level, gold/XP, reward items (item search), active flag, reputation reward + tier gate, fame reward + tier gate, faction + rank + faction-points rows (client validation `QuestEditor.tsx:400-433`); objective rows: description, type select (16 types), contextual `EntityPicker` target (mob template / NPC / location / quest / item — `Admin/DungeonsPage/editor/pickers.tsx`), tier select for `kill_mob_tier`, count. No validation that a type needs a target, no warning that a type does nothing, no explanation of how progress is counted.
- `DialogueEditor.tsx` (645 lines): tree per NPC, nodes with text, action select (9 actions; only `give_quest` has an `action_data` picker, limited to that NPC's quests, `DialogueEditor.tsx:512-537`), options with next node.
- Server: `POST/GET/PUT/DELETE /locations/admin/quests[/{id}]` (`main.py:3573-3640`) with `get_admin_user`; delete / switch-to-repeatable blocked when the quest is a faction condition (`crud.py:5636-5640, 5712-5714`). No `quests:*` RBAC permission.

### 2.5 Player frontend
- `components/pages/LocationPage/NpcDialogueModal.tsx` — dialogue UI + action button.
- `components/pages/LocationPage/NpcQuestsModal.tsx` — NPC quest board: status chips, locked reason, accept.
- `components/pages/LocationPage/NpcProfileModal.tsx` — entry point.
- `components/ProfilePage/QuestsTab/{QuestsTab,QuestJournalList,QuestDetail}.tsx`, `questModel.ts` — journal: type filter chips, «N готово к сдаче», progress bars, rewards, turn-in, abandon (`window.confirm`).
- No quest notifications, no tracker widget, no completed-quests history, no quest markers on NPCs/locations.

### 2.6 Other consumers
- **Perks** (character-attributes-service `perk_evaluator.py:168-180`): condition `quest` with `stat=completed_count` (cumulative `quests_completed`) or `stat=quest_id` (HTTP `GET /locations/quests/internal/check-completed`, `main.py:4003`). Re-accepting a repeatable deletes the completed row -> a `quest_id` condition reads false until re-completed.
- **Factions** (character-service): entry conditions / rank `required_quest_id` read `character_quests.status='completed'` directly from the shared DB (`faction_crud.py:127-146`); `/characters/internal/factions/quest-completed` (`faction_api.py:244`) pays points and re-checks ranks.
- **Reputation / fame**: `reputation/apply` (`main.py:3698-3740`), `fame/apply` (`main.py:3746-3785`).
- **Battle pass**: separate system — seasonal missions `kill_mobs, write_posts, level_up, visit_locations, earn_gold, spend_gold, quest_complete, dungeon_run, resource_gather` (`battle-pass-service/app/schemas.py:283-286`), progress computed from cumulative stats/snapshots, not from quest events. `quest_complete` is in `STUB_MISSION_TYPES` (`crud.py:22`) -> always 0, although the `quests_completed` cumulative stat exists and is incremented on every completion. No overlap in code with NPC quests.
- **Cumulative stats**: `quests_completed`, `total_gold_earned` (`main.py:3961-3964`; column `character-attributes-service models.py:186`, migration `005_add_posts_quests_stats`).
- `GET /quests/internal/completed-count` — no callers (`main.py:4030`).

### 2.7 Known issues & tests
- `docs/ISSUES.md`: only closed quest entries — FEAT-169 progress route made internal (lines 236-243), FEAT-170 internal token (line 672), auto-progress session leak fixed (line 1490). **None of the defects in 2.2.1-2.2.6 are recorded**; they belong to this feature's scope (not added to ISSUES.md by the analyst).
- Tests (locations-service): `test_quest_complete_real_session.py` (completion, gold idempotency, XP book, concurrency, incomplete -> nothing), `test_quest_fame.py`, `test_quest_factions.py`, `test_reputation_gates.py`, `test_quest_progress_session.py` (own session + error swallowing), `test_internal_auth*.py`. battle-service `test_cumulative_stats.py` covers the emitter with mocks.
- **Coverage gaps:** no test of `auto_progress_quests` matching/counting (event->type matrix, target filters, `target_count > 1`, double counting) on MySQL; no test that `update_quest` keeps progress; nothing for `collect` sources; no frontend tests.

### 2.8 Gaps / limitations in mechanics (tied to code)

| Gap | Code fact |
|---|---|
| No quest chains / prerequisites | no prerequisite column; `accept_quest` checks only level/rep/fame/faction (`crud.py:5816-5866`); `complete_quest` objective is not retroactive |
| No "talk to NPC" | type exists, no emitter; dialogue choose has no events (`main.py:2828-2876`) |
| No delivery (bring item X to NPC Y) | `deliver` dead; `collect` never consumes or checks inventory; no turn-in NPC field |
| Turn-in anywhere | `/complete` has no NPC/location check; journal button completes remotely |
| No stages / sequential objectives | objectives are flat, `sort_order` only for display |
| No branching / choices | no reward choice, no dialogue conditions, no outcome variants |
| Dialogue actions mostly fake | 6/9 actions not implemented, `heal` lies (`NpcDialogueModal.tsx:110-115`) |
| Dailies / timers / expiry | `daily` never resets; no `expires_at`, time limit, fail state or scheduler |
| Repeatables lose history | `DELETE` on re-accept (`crud.py:5871-5874`), `UNIQUE(character, quest)` |
| No RP-specific objective | `write_*` counts any post; nothing reads post intents/gates for quests |
| Visit only via 2 routes | `visit_location` from `move_and_post` / `quick_move` only; no region/district/area targets |
| No location filter on kills/collect | single `target_id`, no "kill X in location/region Y" |
| No party/shared quests | progress per character; party-service not involved |
| No gathering/crafting/profession objectives | those paths do not emit (2.2.5) |
| No notifications / tracker | no publish to `general_notifications`, no SSE event |
| No completed-quest log | only `/quests/active` |
| `min_level` hides instead of "locked" | `crud.py:5761` |

**Building blocks already in the codebase that new mechanics can reuse:**
- **Event sink** `crud.auto_progress_quests` + internal route — a new event type is one matcher branch + an emitter (after fixing the UPDATE).
- **Intent posts / action gates** (`create_action_gates`, `check_action_gate`, `consume_action_gate`, `crud.py:1380-1460`; `GATED_POST_TYPES = {combat, pvp, gathering, dungeon, npc_dialogue, caravan}` `crud.py:41`) and **moderated gate requests** (`PostGateRequest`, `models.py:411`) — natural hooks for RP objectives ("intent post of type X targeting Y") and for admin-approved `custom` steps.
- **Dialogue trees** with `action_type/action_data` — add server-side execution in `choose` + node/option conditions; `talk_to` can be emitted from `get_npc_dialogue` / `choose`.
- **Post creation hooks** (`main.py:1163-1178`, `move_and_post`, `quick_move`, `houses.py:1843`) already carry character, location, char count and gates.
- **Movement**: ~15 writers of `characters.current_location_id` in character-service (sea, caravan escort, customs, patrol, law/jail) — a shared "location changed" hook would make `visit_location` reliable.
- **Caravans / escort / customs / contraband** (character-service `economy_caravan_crud.py`, `caravan_escort_crud.py`, `customs_crud.py`) — ready delivery/escort gameplay for "deliver"/"escort" objectives.
- **Inventory internal API** (`/inventory/internal/characters/{id}/items` add/list) — for real delivery (check + consume at turn-in).
- **Gathering / crafting** (`award_gathering`, `execute_craft`) — emit `gather` / `craft` events.
- **Dungeons** (battle callback, run completion in dungeon-service) — "clear dungeon X" objective (BP `dungeon_run` is a stub as well).
- **Reputation / fame / faction apply** with idempotency keys and **econ ledger** `pay_character` — reward plumbing is solid and reusable.
- **Cumulative stats** + **battle-pass track-event** — can wire BP `quest_complete`.
- **Game calendar** (`game_time_config`, seasons/holidays) — for seasonal/daily resets (lore-year offset, don't hardcode).
- **Scheduler**: Celery beat exists only in battle-service; locations-service has none -> timers/daily resets need lazy evaluation on read/accept or a new periodic job.
- **Notifications**: `locations-service/app/rabbitmq_publisher.py` (`general_notifications`) — "objective done / quest ready" pushes.

### DB Changes (for the rework — Architect decides)
- Likely: prerequisites (column or requirements table), turn-in NPC, time limit + `failed`/`expired` statuses, daily reset, objective extensions (location filter, consume-on-turn-in, stage/order, optional, JSON params), completion history instead of deleting rows, dialogue node/option conditions.
- Alembic in locations-service is ready (`alembic_version_locations`).

### Risks
- **Prod data**: real quests live only on prod; the off-by-one has probably frozen progress rows there — the fix needs a one-off repair (`is_completed = 0` where `current_count < target_count`), and players hit by 2.2.4 hold quests without progress rows (recreate them).
- **Objective identity**: a new `update_quest` must keep objective ids stable (diff by id) or migrate progress.
- **Cross-service events**: battle-service / inventory-service emitters must stay compatible with `QuestAutoProgressRequest` (`schemas.py:1468`); fix double counting in one place (matcher or emitter), not both.
- **Faction / perk coupling**: changing `character_quests` uniqueness or the DELETE-on-reaccept affects `faction_crud.completed_quests` and the perk check (both query `status='completed'` directly).
- **Performance**: battle finish does winners x enemies x 3 sequential HTTP calls; more event types there should be batched.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Verification of the analysis & scope

Re-checked in code before designing (all confirmed):
- Off-by-one: `crud.update_quest_progress` (`crud.py:6009-6014`) and `crud.auto_progress_quests` (`crud.py:6211-6218`) assign `current_count` before `is_completed`; MySQL evaluates single-table SET left to right.
- Double counting: battle-service `_track_cumulative_stats` (`main.py:861-893`) posts `defeat_any` + `kill_mob` + `kill_mob_any` per enemy while the matcher (`crud.py:6146-6150`) already fans `kill_mob` out to `kill_mob_any`/`defeat_any`.
- Mob gaps: `_track_cumulative_stats` runs (`main.py:3591`) after `_notify_caravan_battle_end` / `_notify_sea_battle_end` / `_notify_sea_boarding_end` (`main.py:3519-3524`), which despawn the `active_mobs` rows. Only `hp > 0` winners progress (`main.py:773-777`).
- Admin save: `update_quest` deletes + re-inserts objectives (`crud.py:5675-5690`); `QuestEditor.tsx:266-271` does not even keep objective ids.
- Repeatables: `accept_quest` DELETEs the old row (`crud.py:5871-5874`), `UNIQUE(character_id, quest_id)` (`models.py:574-576`).
- Item rewards: `main.py:3916-3939` — non-200 only logged, no retry/idempotency. Inventory has **no** item-grant idempotency today.
- Dialogue: actions are client-only (`NpcDialogueModal.tsx:95-125`); `choose` does not check that the node belongs to `npc_id`; **`update_dialogue_tree` deletes and re-creates every node on each save (`crud.py:4455-4495`)** — node ids are not stable, which matters for "once per character per node".
- All `characters.current_location_id` writers are in character-service (ORM sets + one raw UPDATE `caravan_escort_crud.py:732`); locations-service moves go through `PUT /characters/internal/{id}/update_location`. No DB triggers exist in the project (and they would need `log_bin_trust_function_creators` on prod) — **triggers rejected**.

Scope = rules 1–15 only. Not done (left for the "new mechanics" feature): chains/prerequisites, retroactive `complete_quest`, turn-in at NPC, stages, reward choice, dialogue conditions, timers/expiry/fail, notifications, quest markers, completed-quests history UI, `min_level` shown as locked.

### 3.1 Per-rule design

#### R1 — counters reach exactly N/N (off-by-one)
- One shared SQL constant in `crud.py`, used by **every** progress write (`auto_progress_quests`, `update_quest_progress`, the new batch path):
  ```sql
  UPDATE character_quest_progress
  SET is_completed  = CASE WHEN current_count + :inc >= :target THEN 1 ELSE 0 END,
      current_count = LEAST(current_count + :inc, :target)
  WHERE id = :pid AND is_completed = 0
  ```
  `is_completed` is assigned **first**: MySQL (left-to-right) and SQLite (old values) then give the same, correct result. Comment in code explains why the order matters.
- The returned/`updated` values are computed from the same formula (already the case) — no extra read.
- Frontend readiness uses the server's per-objective `is_completed` (not `current_count >= target_count`) so live types (collect) are honoured; `objectives.length === 0` no longer blocks turn-in visually (server decides).
- `increment` validated `ge=1, le=1_000_000` in `QuestAutoProgressRequest`.

#### R2 — no double counting
Fix in **one place: the emitter** (battle-service). Per defeated enemy exactly one event:
| enemy | event | matcher fan-out (unchanged) |
|---|---|---|
| mob (template resolved) | `kill_mob` (+`meta.tier`) | kill_mob, kill_mob_any, kill_mob_tier, defeat_any |
| NPC (non-mob) | `defeat_npc` | defeat_npc, defeat_any |
| player (PvP) | `defeat_any` | defeat_any |
The matcher keeps accepting the legacy `kill_mob_any` / `defeat_any` events (backward compatible), but battle-service no longer sends the redundant ones.

#### R3 — kills from every mob battle + fallen allies
- battle-service: new helper `_resolve_defeated_enemies(battle_state, winner_team, db)` (body = today's resolution loop, `main.py:722-755`) is called **right after the winner is known and before** `_notify_law/_caravan/_sea/_sea_boarding_battle_end` (they despawn the mobs). The result is passed into `_track_cumulative_stats(..., defeated_enemies=...)`. Sea raids, caravan guards, boarding mobs and dungeon mobs are then all `kill_mob`.
- Quest credit goes to every **player** on `winner_team` (alive or fallen) — `quest_credit = team == winner_team`. Cumulative stats (`pve_kills`, `pve_points`, win streak) keep the old `is_winner` (alive) rule — out of scope.
- All quest events of one battle go in **one** request to the new batch endpoint (R-cross below) with `source_key = "battle:{battle_id}"` → a repeated battle-end never counts twice, and winners×enemies×3 sequential calls become 1.

#### R4 — saving a quest in admin keeps progress
`update_quest` diffs objectives instead of delete+insert:
- `QuestObjectiveCreate` gains optional `id`. Payload items with an `id` that belongs to this quest → update in place.
  - `objective_type` or `target_id` / `target_npc_id` changed → that objective's progress rows reset to `0 / not completed` (it is a different goal now).
  - only `target_count` changed → keep `current_count`, clamp to the new target, recompute `is_completed = current_count >= target_count`.
  - description / sort_order → no progress change.
- Items without `id` → INSERT + create a `0`-progress row for every **active** `character_quests` of this quest.
- Existing objectives missing from the payload → DELETE (their progress cascades away; other objectives untouched — matches the edge case in §1).
- Legacy payload with **no ids at all** (stale frontend) while the quest has objectives → match pairwise in order by `(objective_type, target_id)`; unmatched → insert/delete as above. Never a blanket delete.
- `objectives` absent / `null` → objectives untouched (unchanged behaviour).
- `GET /locations/admin/quests/{id}` already returns objective ids; frontend keeps and sends them back.

#### R5 — `collect` counts what is held, taken on turn-in
- `collect` becomes a **live** objective: progress = `SUM(character_inventory.quantity)` for `target_id` of this character (bag only — equipped items in `equipment_slots`, the camp backpack, house storage and auction storage do **not** count; stated in the admin hint). Read by locations-service via raw SQL on the shared DB (same pattern as its other cross-table reads), one grouped query per journal read.
- Journal (`GET /quests/active`): collect objectives report `current_count = min(held, target)`, `is_completed = held >= target`, plus `held` (new optional field). The stored progress row is not used for collect (kept for FK/shape; never advanced).
- inventory-service stops emitting `collect` (`main.py:697-707` removed) — the matcher ignores `collect` events (returns `[]`).
- Turn-in (`POST /quests/{id}/complete`): see R13 flow — items are taken **all-or-nothing** through the new inventory take endpoint, idempotency key `quest_collect:cq:{cq_id}`, **before** the conditional completion. Fewer than needed → `400 «Не хватает предметов: <name> (N из M)»`; nothing is taken, the quest stays active.
- Taking order inside inventory: plain stacks first (no enhancement, no gems, full durability), then the rest, smallest stacks first.

#### R6 — `talk_to`
- Emitted in-process by `GET /locations/npcs/{npc_id}/dialogue` **only when** `character_id` is given, the gate (`npc_dialogue` intent) and NPC tier checks passed, and the caller **owns** the character (an admin reading someone's dialogue via `require_private_access` must not progress their quest). Event `talk_to`, `target_id = npc_id`, awaited in its own session (`_auto_progress_quest`), errors swallowed. The plain `hasDialogue` probe (no `character_id`) never emits.

#### R7 — `deliver`
- New nullable column `quest_objectives.target_npc_id` (NULL = the quest giver `quests.npc_id`). `target_id` = item, `target_count` = quantity. Admin: item picker (required) + optional NPC picker.
- `GET /npcs/{npc_id}/dialogue` (with own `character_id`) returns `deliveries[]`: the character's active, not-completed `deliver` objectives whose resolved NPC is `npc_id`, with item name/image, required and held count.
- `POST /locations/npcs/{npc_id}/deliver` (below) takes the items via the inventory take endpoint (key `quest_deliver:cqp:{progress_id}`), then `UPDATE … SET is_completed = 1, current_count = target WHERE id = :pid AND is_completed = 0`. A replay after a crash re-uses the key (no second take).

#### R8 — `custom` completed manually
- New permission `quests:progress` (user-service migration `0036`; moderator role 3; admin automatically).
- `GET /locations/admin/quests/{quest_id}/progress` — players holding the quest **active** + their objectives (paginated, search by character name).
- `POST /locations/admin/quests/progress/{progress_id}` `{completed: bool}` — only for `objective_type = 'custom'` on an **active** quest; sets `current_count = target|0`, `is_completed`. Audit: `logger.info` with admin user id + progress id (no new table).
- Admin UI: «Игроки с заданием» panel inside QuestEditor, visible with `hasPermission('quests:progress')`.

#### R9 — `kill` removed
- Data migration (`064`): `UPDATE quest_objectives SET objective_type = IF(target_id IS NULL, 'kill_mob_any', 'kill_mob') WHERE objective_type = 'kill'`. (`kill` never had a picker, so in practice → `kill_mob_any`.)
- Server-side whitelist on write (`QuestObjectiveCreate` validator, 422 in Russian): `kill_mob, kill_mob_any, kill_mob_tier, defeat_npc, defeat_any, collect, talk_to, visit_location, write_posts, write_post_in_location, write_chars, write_chars_in_location, complete_quest, deliver, custom`. Target required for `kill_mob, kill_mob_tier (1-3), collect, deliver, talk_to, complete_quest, write_post_in_location, write_chars_in_location`; optional (NULL = any) for `defeat_npc, visit_location`; must be NULL for the rest. `target_count` 1..100000. Existence of the target (mob template / NPC / location / item / quest) checked in crud (404-style 422 message).
- Admin dropdown drops `kill`; new rows default to `kill_mob`.

#### R10 — `visit_location` on every way in (single choke point)
Choke point = **character-service ORM layer**, because every location write lives there:
- New module `character-service/app/location_events.py`:
  - SQLAlchemy attribute listener `@event.listens_for(Character.current_location_id, "set", active_history=True)` → for non-NPC characters records `session.info["quest_arrivals"][character_id] = new_location_id` (keeps the **first** old value too, so a "moved and moved back in one transaction" — or a guard sending you straight to jail — reports only the final, actually different location).
  - `after_commit` session listener → if arrivals exist, hands them to a **fire-and-forget** background thread that POSTs one batch to `POST /locations/quests/internal/auto-progress/batch` (`visit_location`, `target_id = location`); `after_rollback` / `after_soft_rollback` clears them. Never blocks or fails the request; errors logged.
  - Helper `note_arrivals(db, character_ids, location_id)` for raw-SQL writers — used at `caravan_escort_crud.py:732` (the only raw `UPDATE characters SET current_location_id` found; the dev re-greps all services).
- locations-service removes its own `visit_location` emits in `move_and_post` (`main.py:1742-1746`) and `quick_move` (`main.py:1999-2003`) — otherwise those moves would count twice.
- Covers: move, quick move, sea travel/landing, caravans & escort, customs, party moves, Teleport Master, home/admin/dialogue teleports, jail transfers, patrols (NPCs filtered out), character creation (no quests yet).

#### R11 — daily quests reset once per day
- Lazy check-on-read/accept (locations-service has no scheduler; a lazy rule needs no job, no catch-up after downtime, and is exact at the boundary). Day boundary = **00:00 UTC (03:00 МСК)** — the same UTC day the reputation / guild / faction daily caps already use.
- `accept_quest`: a `daily` quest is refused (`400 «Задание уже выполнено сегодня, приходите после 03:00 МСК»`) only if a `completed` row has `completed_at >= today 00:00 UTC`; otherwise a new row is created (R12).
- NPC quest list: `player_status = 'completed'` for a daily done today (with new optional `available_again_at` ISO timestamp), `'available'` otherwise.
- An **active** daily accepted yesterday is not wiped (no expiry/fail mechanics in scope) — see question Q1.

#### R12 — repeatables keep history
- `character_quests` keeps **every** row; re-accept never deletes. New stored generated column `active_slot = CASE WHEN status = 'active' THEN 1 ELSE NULL END` and `UNIQUE (character_id, quest_id, active_slot)` replace `uq_character_quest` → at most one active row per character/quest (NULLs don't collide), enforced by the DB even under concurrent accepts (IntegrityError → `400 «Квест уже принят»`).
- Accept rules: active exists → 400; `standard` with a completed row → 400 «Квест уже выполнен»; `daily` → R11; `repeatable` or only abandoned rows → new row.
- Consumers keep working unchanged: faction conditions (`faction_crud.py:130`), perk `check-completed` (`main.py:4020`), `completed-count`, NPC list — all query `status='completed'` EXISTS / COUNT. All other player reads/updates already filter `status = 'active'`. The dev must re-grep `character_quests` for anything assuming one row per pair (`check_quest_completable`, `update_quest_progress`, abandon — all filter active; OK).
- `get_available_quests_for_npc`: status priority active > completed(non-repeatable / daily-today) > available.

#### R13 — item rewards never silently lost; name + image in the journal
- inventory-service: new table `item_operation_receipts (operation_key PK)`; the internal add route accepts optional `operation_key` — receipt INSERT and item rows in **one** transaction; a duplicate key → 200, nothing added (exactly-once even if locations-service loses the response).
- locations-service: new table `quest_reward_grants` (one row per reward item per completion). Completion flow (`POST /quests/{id}/complete`):
  1. ownership + activity lock; completable check (stored rows + live collect counts).
  2. xp-multiplier lookup (unchanged position).
  3. **collect take** (HTTP, key `quest_collect:cq:{cq_id}`) — only if the quest has collect objectives; 409 from inventory → 400 to the player, nothing changes.
  4. conditional `active → completed` (FEAT-181), gold (ledger key unchanged), XP, **INSERT `quest_reward_grants` rows (status `pending`)** → one commit.
  5. after commit: grant each pending row (`operation_key = "quest_reward:grant:{grant_id}"`), mark `granted` (`WHERE status <> 'granted'`); failure → `failed` + `attempts++` + `last_error` (no secrets; HTTP status only); 404 item → `failed_permanent` («Предмет больше не существует»).
  6. reputation / fame / faction / cumulative stats / `complete_quest` event — unchanged.
  Response gains `reward_items` with `item_name/item_image`, `pending_rewards: [...]` and a message `«Квест выполнен, но часть наград не выдана — повторите выдачу в журнале»` when any grant failed.
- `GET /locations/quests/rewards/pending?character_id=` and `POST /locations/quests/rewards/retry {character_id}` — the journal shows a banner «Невыданные награды» with a retry button. Retry re-sends with the same `operation_key` → no duplicates even under concurrent retries.
- Journal / NPC list / completion response: `reward_items[]` enriched with `item_name`, `item_image` (one `SELECT id, name, image FROM items WHERE id IN (...)`).

#### R14 — all dialogue actions work (server-side)
- New endpoint `POST /locations/npcs/{npc_id}/dialogue/{node_id}/action` executes the node's action **on the server**. Common checks (in this order): JWT → ownership → activity lock (409) → node belongs to an **active** tree of `npc_id` (404) → node has an action (400) → `npc_dialogue` gate on the NPC's location for this NPC (403, same message as GET dialogue) → NPC reputation tier (403).
- `choose` hardened: node must belong to an active tree of `npc_id` (404 otherwise).
- **Stable node identity**: new column `dialogue_nodes.claim_key CHAR(36)` (uuid). `update_dialogue_tree` accepts optional node `id` in the payload and copies the old node's `claim_key` to its re-created node (only ids of the same tree); new nodes get a new uuid. DialogueEditor sends node ids back. Backfill in migration.
- Once-per-character claims: table `dialogue_node_claims`, `UNIQUE(character_id, claim_key)`.
- `action_data` validated per action on tree save (422, Russian), targets checked to exist:

| action_type | action_data | server effect |
|---|---|---|
| `give_quest` | `{quest_id}` (quest of this NPC) | `crud.accept_quest` (same rules as `/accept`) |
| `open_shop` | `{}` | none — client closes the dialogue and opens `NpcShopModal` for this NPC (the shop endpoints keep their own checks); no server call |
| `teleport` | `{location_id}` | character-service `POST /characters/internal/{cid}/npc-teleport` (mirror of home-teleport: battle / dungeon / jail / lock → 409; deck or sea zone target → 409; faction territory refusal; cleanup via `_prepare_move`; journal row `event_type="npc_teleport"`). Free. Arrival counts for `visit_location` via R10. |
| `start_battle` | `{mob_template_id}` | see below |
| `train_skill` | `{skill_id}` | skills-service `POST /skills/internal/assign_multiple` (idempotent: already known → «Вы уже владеете этим навыком») |
| `give_item` | `{item_id, quantity 1..100}` | claim `pending` (commit) → inventory add with `operation_key = "dialogue_gift:{claim_id}"` → claim `done`. Failure → 502 «Не удалось выдать предмет, попробуйте ещё раз»; a repeat click retries the same pending claim (no duplicate). `done` → 409 «Вы уже получили это». |
| `give_gold` | `{amount 1..100000}` | claim + `pay_character(op = npc_dialogue_gift, location = NPC location → region treasury, idempotency_key = "dialogue_gift:{claim_id}")` in one commit |
| `give_xp` | `{amount 1..100000}` | claim + `add_experience` (no XP-book multiplier) in one commit |
| `heal` | `{price ≥ 0 (0 = free), amount: int > 0 or null = to full}` | full HP → 400 «Вы полностью здоровы»; price > 0 and balance < price → 400; character-attributes `POST /attributes/{cid}/recover {health_recovery}` (amount or `max_health`); then, if price > 0, `charge_character(op = npc_heal, NPC region treasury, key "npc_heal:{uuid4}")`. Heal-then-charge is deliberate (no refund op): the worst race is one free heal, logged as a warning. |

- `start_battle` flow (no transaction held across HTTP):
  1. claim row `(character_id, claim_key)` with `action_type='start_battle'`, `ref_id = mob character id` — re-used, not "once": if the referenced mob is still alive and not in a battle, it is re-used (a lost fight can be retried, but only one live dialogue mob per character per node — no infinite spawning);
  2. otherwise character-service `POST /characters/internal/mobs/spawn {mob_template_id, location_id = NPC location, spawn_type = "dialogue"}` → `mob_character_id`; claim `ref_id` updated;
  3. battle-service `POST /battles/internal/dialogue-battle {character_id, mob_character_id, location_id}` — same validations as `/battles/mob-attack` except the combat-post gate (the dialogue gate replaces it): mob at that location, character not in battle / not locked, mob not in battle → `BattleCreated`.
  A mob left alive after a lost fight stays a normal location mob (others may fight it).
- New econ ops (all 4 byte-identical `econ_core.py` copies + 4 identical `tests/econ_contract_cases.py` copies, + frontend `economyLabels.ts`): `npc_dialogue_gift` (region treasury → character, like `quest_reward`) and `npc_heal` (character → region treasury, taxed like `teleport`). `econ_operations.op_type` must accept them (dev verifies it is VARCHAR, not ENUM).

#### R15 — one-off prod repair
Alembic **data** migration `064_quest_progress_repair` (runs automatically on deploy, idempotent, logs counts via `print`/logger):
1. `kill` → `kill_mob` / `kill_mob_any` (R9).
2. Frozen rows on **active** quests (`is_completed = 1 AND current_count < target_count`) → per Q2 default: `current_count = target_count` (credited, the player was blocked by our bug). Rows of non-active quests untouched.
3. Active `character_quests` missing progress rows for some objectives (victims of 2.2.4) → INSERT `(0, not completed)`.
4. `deliver`/`custom` rows untouched; `collect` rows are now live (no change needed).
Downgrade: no-op for data (documented — the frozen state is not worth restoring).

#### Battle pass `quest_complete` (trivial → in scope)
`battle-pass-service/app/crud.py`: remove `quest_complete` from `STUB_MISSION_TYPES`; `_progress_quest_complete(db, char_ids, season.start_date)` = `SELECT COUNT(*) FROM character_quests WHERE character_id IN (...) AND status='completed' AND completed_at >= :start` (same shape as `_progress_write_posts`). With R12 every repeat counts. No migration.

### 3.2 API Contracts

All locations-service paths are under the `/locations` prefix; Pydantic v1.

#### Changed (backward compatible)
- `QuestObjectiveCreate`: + `id: Optional[int]`, + `target_npc_id: Optional[int]`; `objective_type` whitelist validator; `target_count: conint(ge=1, le=100000)`.
- `QuestObjectiveRead` / admin quest GET: + `target_npc_id`.
- `ObjectiveProgressRead` (journal): + `held: Optional[int]` (collect / deliver), + `target_name: Optional[str]` (not required — omit unless cheap).
- Journal / NPC list / complete: `reward_items: [{item_id, quantity, item_name, item_image}]`.
- NPC list item: + `available_again_at: Optional[datetime]`.
- `QuestCompleteResponse`: + `pending_rewards: List[RewardGrantRead] = []`. Message changes only on failure.
- `QuestAutoProgressRequest.increment`: `conint(ge=1, le=1000000)`.
- `DialogueNodeCreate`: + `id: Optional[int]` (to keep `claim_key`); `action_type` whitelist (`give_quest, open_shop, heal, teleport, give_item, give_gold, give_xp, start_battle, train_skill`) + per-type `action_data` validator.
- `DialogueNodeResponse`: + `deliveries: List[DeliveryOffer] = []` (filled only by GET dialogue with own `character_id`).
- inventory `InventoryItem` (internal add): + `operation_key: Optional[constr(max_length=128)]` — honoured **only** by the internal route; the admin route ignores it.

#### New — player (JWT, ownership, activity lock unless stated)

`POST /locations/npcs/{npc_id}/dialogue/{node_id}/action`
```json
// request
{ "character_id": 12 }
// 200
{ "action_type": "give_gold", "success": true, "message": "Вы получили 50 золотых",
  "quest_id": null, "location_id": null, "battle_id": null, "skill_id": null,
  "item": null, "gold": 50, "xp": null, "healed": null, "price_paid": null, "new_balance": 1250 }
```
Errors: 401, 403 (not owner / no intent post / reputation tier), 404 (node not in an active tree of this NPC), 409 (activity lock, already claimed, in battle, mob busy, teleport refused), 400 (action misconfigured, full HP, not enough money), 502 (a downstream grant failed — retryable).

`POST /locations/npcs/{npc_id}/deliver`
```json
// request
{ "character_id": 12, "progress_id": 345 }
// 200
{ "objective_id": 77, "quest_id": 9, "current_count": 3, "target_count": 3, "is_completed": true,
  "message": "Предмет передан" }
```
Errors: 403 (owner / gate), 404 (no such active deliver objective for this character and NPC), 400 «Не хватает предметов: … (N из M)», 409 (already delivered / activity lock).

`GET /locations/quests/rewards/pending?character_id=12` → `[{ "grant_id", "character_quest_id", "quest_id", "quest_title", "item_id", "item_name", "item_image", "quantity", "status": "pending|failed|failed_permanent", "attempts" }]` (private: `visibility.require_private_access`).

`POST /locations/quests/rewards/retry` `{ "character_id": 12 }` → `{ "granted": [grant_id...], "still_pending": [RewardGrantRead...] }`.

#### New — admin
`GET /locations/admin/quests/{quest_id}/progress?search=&page=1&page_size=20` — `require_permission("quests:progress")`
```json
{ "total": 3, "items": [ { "character_quest_id": 5, "character_id": 12, "character_name": "…", "accepted_at": "…",
  "objectives": [ { "progress_id": 345, "objective_id": 77, "description": "…", "objective_type": "custom",
                    "current_count": 0, "target_count": 1, "is_completed": false } ] } ] }
```
`POST /locations/admin/quests/progress/{progress_id}` `{ "completed": true }` — `require_permission("quests:progress")`; 400 if not `custom`, 404 if the quest is not active → returns the updated objective.

#### New — internal (`X-Internal-Token`; all under prefixes nginx already blocks)
- `POST /locations/quests/internal/auto-progress/batch` `{ "source_key": "battle:123" | null (≤128), "events": [QuestAutoProgressRequest] (1..500) }` → `{ "duplicate": false, "updated": N }`. One transaction; `source_key` stored in `quest_event_receipts` (duplicate → no-op, `duplicate: true`). The single-event route stays.
- `POST /inventory/internal/characters/{cid}/items/take` `{ "operation_key": "quest_collect:cq:5", "items": [{ "item_id": 3, "quantity": 5 }] }` → 200 `{ "taken": [...], "replayed": false }`; 409 `{ "detail": "…", "shortages": [{ "item_id", "required", "held" }] }`. All-or-nothing, rows `FOR UPDATE`, bag only.
- `POST /characters/internal/{cid}/npc-teleport` `{ "location_id": 10, "npc_id": 55 }` → like `HomeTeleportResponse`.
- `POST /characters/internal/mobs/spawn` `{ "mob_template_id": 4, "location_id": 10, "spawn_type": "dialogue" }` → `{ "mob_character_id": 901 }`.
- `POST /battles/internal/dialogue-battle` `{ "character_id": 12, "mob_character_id": 901, "location_id": 10 }` → `BattleCreated` (201).

### 3.3 Security Considerations
- **AuthN/AuthZ**: every new player route — JWT + `verify_character_ownership` (+ `check_not_activity_locked` for state-changing ones); pending-rewards GET uses `require_private_access`. Admin routes — `require_permission("quests:progress")`; existing quest/dialogue admin routes unchanged (`get_admin_user`). Internal routes — `verify_internal_token`, and they sit under `/locations/quests/internal/`, `/inventory/internal/`, `/characters/internal/`, `/battles/internal/`, all already 403 in both nginx configs.
- **Server-side authority**: dialogue actions no longer trust the client — node ↔ NPC ↔ active tree, gate and tier are re-checked on every action; the deliver target NPC is resolved server-side; `progress_id` must belong to the caller's character.
- **Rate limiting** (DevSecOps): new nginx zone `npc_action_limit` 20 r/m, burst 10, on `^/locations/npcs/[0-9]+/(dialogue/[0-9]+/action|deliver)$` and `^/locations/quests/rewards/retry$` in `nginx.conf` **and** `nginx.prod.conf`.
- **Input validation**: objective/action whitelists, target existence, bounded counts/amounts (gold/xp ≤ 100000, quantity ≤ 100, heal price ≥ 0 ≤ 1000000), `source_key`/`operation_key` ≤ 128, batch ≤ 500 events. All SQL parameterised; dynamic `IN (...)` lists built from bound params only.
- **Errors**: Russian, no internals; downstream failures logged with status codes only (no tokens, no bodies with personal data).

### 3.4 Anti-abuse / concurrency
| Risk | Guard |
|---|---|
| Double accept / two active rows | `UNIQUE(character_id, quest_id, active_slot)` |
| Double completion / double gold | unchanged FEAT-181 conditional UPDATE + ledger idempotency |
| Duplicate reward items on retry / lost response | inventory `item_operation_receipts` PK + `quest_reward_grants` status |
| Turn-in without the items / sell-after-check | all-or-nothing take `FOR UPDATE` before completion, keyed per `cq_id` |
| Double deliver | take keyed per `progress_id` + conditional `is_completed = 0` UPDATE |
| Dialogue gifts farmed | `dialogue_node_claims UNIQUE(character_id, claim_key)`; `claim_key` survives tree edits; gold/xp + claim in one commit; item via pending claim + operation key |
| Battle-end replay double kills | `quest_event_receipts(source_key)` |
| Mob farming through `start_battle` | one live dialogue mob per (character, node), re-used; rate limit |
| Free heal race | balance pre-check + charge after heal; worst case one free heal, logged |
| Admin marking custom on a finished quest | only `custom` + `status='active'` |

### 3.5 DB Changes

**locations-service** (head `062_pirate_havens`):

`063_quest_rework_schema` (schema, each step checks the schema first so a half-applied run can be repeated; mind the MySQL FK-index gotcha — `character_quests.quest_id` FK must keep an index when `uq_character_quest` is dropped: create the new unique / an explicit `ix_character_quests_quest_id` **before** dropping the old one):
```sql
ALTER TABLE quest_objectives ADD COLUMN target_npc_id INT NULL;
ALTER TABLE character_quests
  ADD COLUMN active_slot TINYINT GENERATED ALWAYS AS (CASE WHEN status = 'active' THEN 1 ELSE NULL END) STORED,
  ADD UNIQUE KEY uq_character_quest_active (character_id, quest_id, active_slot);
-- then DROP INDEX uq_character_quest (after ensuring quest_id has its own index for the FK)
CREATE TABLE quest_reward_grants (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  character_quest_id BIGINT NOT NULL,           -- FK character_quests.id ON DELETE CASCADE
  character_id INT NOT NULL,
  quest_id BIGINT NOT NULL,
  item_id INT NOT NULL,
  quantity INT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'pending', -- pending | granted | failed | failed_permanent
  attempts INT NOT NULL DEFAULT 0,
  last_error VARCHAR(255) NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  granted_at TIMESTAMP NULL,
  KEY ix_qrg_character_status (character_id, status)
);
CREATE TABLE quest_event_receipts (
  source_key VARCHAR(128) PRIMARY KEY,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE dialogue_nodes ADD COLUMN claim_key CHAR(36) NULL;  -- backfill UUID() per row, then NOT NULL + index
CREATE TABLE dialogue_node_claims (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  character_id INT NOT NULL,
  claim_key CHAR(36) NOT NULL,
  node_id BIGINT NULL,                 -- informational (ids change on tree save)
  action_type VARCHAR(30) NOT NULL,
  status VARCHAR(20) NOT NULL,         -- pending | done (start_battle: active)
  ref_id BIGINT NULL,                  -- start_battle: mob character id
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NULL,
  UNIQUE KEY uq_dialogue_claim (character_id, claim_key)
);
```
Models updated accordingly (`Computed(...)` for `active_slot`, portable `CASE` so SQLite test schemas work). Downgrade: drop new tables/columns; restoring `uq_character_quest` requires deleting history duplicates first (downgrade keeps the newest row per pair — documented as lossy).

`064_quest_progress_repair` (data, R9 + R15), revises `063_quest_rework_schema`.

**inventory-service** (head `037_stolen_bales`): `038_item_op_receipts`
```sql
CREATE TABLE item_operation_receipts (
  operation_key VARCHAR(128) PRIMARY KEY,
  kind VARCHAR(10) NOT NULL,         -- grant | take
  character_id INT NOT NULL,
  payload JSON NULL,                 -- items/quantities of the operation (for the replay answer)
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY ix_ior_character (character_id)
);
```

**user-service** (head `0035`): `0036` — permission `quests:progress` («Задания: отметка особых целей игроков»), role 3 (Moderator); pattern of `0035_faction_economy_perm.py`.

No changes in character-service / battle-service / battle-pass-service schemas. All revision ids ≤ 32 chars.

### 3.6 Frontend Components
- `AdminNpcsPage/QuestEditor.tsx` — drop `kill`, default `kill_mob`; keep objective `id` in form state and send it; `deliver` = item picker + optional NPC picker («По умолчанию — квестодатель»); one-line «как засчитывается» hint per type (collect = «предметы в сумке, забираются при сдаче», custom = «отмечает модератор»…); surface 422 messages.
- New `AdminNpcsPage/QuestProgressPanel.tsx` — «Игроки с заданием»: search, paginated list, per custom objective a toggle; `hasPermission('quests:progress')`.
- `AdminNpcsPage/DialogueEditor.tsx` — keep node `id` on save; `action_data` editors for every action (location / item / mob / skill pickers from `Admin/DungeonsPage/editor/pickers`, number inputs for gold / xp / quantity, heal: price + amount with "пусто = полностью"); surface 422.
- `LocationPage/NpcDialogueModal.tsx` — every action → `POST …/action` (except `open_shop`); new props `onOpenShop()` (wired in `NpcProfileModal.tsx` to close dialogue and open `NpcShopModal`); teleport → navigate to the new location; start_battle → navigate to the battle page; labels for all 9 actions (heal shows the price / «бесплатно»); «Передать: <item> (N из M)» buttons from `deliveries`; all errors via toast in Russian; buttons disabled while processing.
- `ProfilePage/QuestsTab/{QuestDetail,QuestsTab,questModel}.tsx` — readiness from server `is_completed`; collect shows «в сумке: N из M»; reward chips with name + image; pending-rewards banner + «Повторить выдачу»; completion response warnings shown.
- `LocationPage/NpcQuestsModal.tsx` — daily «выполнено, доступно снова …» from `available_again_at`.
- `Admin/EconomyPage/economyLabels.ts` — labels for `npc_dialogue_gift`, `npc_heal`.
All: TypeScript, Tailwind + design-system classes, no `React.FC`, works at 360px, every API error visible.

### 3.7 Data Flow
```
Battle end (battle-service)
  winner known → _resolve_defeated_enemies (before caravan/sea/boarding despawn)
  → ... notify_* (despawn) ... → _track_cumulative_stats
  → POST /locations/quests/internal/auto-progress/batch {source_key: battle:ID, events: 1 per (player on winning team × enemy)}
  → locations: receipt INSERT → matcher → SQL_ADVANCE_PROGRESS → commit

Any location change (character-service, ORM listener / note_arrivals)
  → commit → after_commit thread → POST …/auto-progress/batch (visit_location)

Dialogue (player)
  GET /npcs/{npc}/dialogue?character_id → gate+tier → talk_to progress (owner only) → node + deliveries
  POST /npcs/{npc}/dialogue/{node}/action → checks → claim / ledger / HTTP:
      inventory add (operation_key) | char-attrs recover + ledger charge | character-service npc-teleport
      | character-service mobs/spawn → battle-service internal dialogue-battle | skills assign | accept_quest
  POST /npcs/{npc}/deliver → inventory take (key) → progress UPDATE

Turn-in
  POST /quests/{id}/complete → completable (stored + live collect) → inventory take (collect)
  → conditional complete + gold + XP + reward_grants(pending) → commit
  → inventory add per grant (operation_key) → granted/failed → rep/fame/faction/stats/complete_quest event
  Journal: GET /quests/active (+held, item names) ; GET/POST /quests/rewards/pending|retry
```

### 3.8 Cross-service effects
| Service | Change | Compatibility |
|---|---|---|
| battle-service | emitter: 1 event/enemy, fallen allies, early resolution, batch call; new internal `dialogue-battle` | locations must ship the batch route in the same deploy (single push → fine); single-event route kept |
| inventory-service | receipts table, `operation_key` on internal add, new take route, `collect` emitter removed | `operation_key` optional; other callers unaffected |
| character-service | `location_events` listener + raw-SQL helper; internal `npc-teleport`, `mobs/spawn` | additive; listener is fire-and-forget |
| character-attributes-service | none (uses existing `/attributes/{id}/recover`); perk `quest` check keeps working (history rows) | — |
| skills-service | none (existing `/skills/internal/assign_multiple`) | — |
| user-service | migration `0036` | additive |
| battle-pass-service | `quest_complete` computed | additive |
| locations / character / inventory / dungeon | `econ_core.py` + `econ_contract_cases.py` copies stay byte-identical | 2 new op types |
| frontend | see 3.6 | additive fields only |

### 3.9 Test plan (QA)
- **Progress engine** (locations): event→type matrix incl. target filters; `target_count > 1` reaches exactly N and only then `is_completed`; a static guard that `SQL_ADVANCE_PROGRESS` assigns `is_completed` before `current_count` (SQLite cannot reproduce the MySQL order bug) + an optional test against MySQL when `MYSQL_TEST_URL` is set (skipped otherwise); write_chars big increments; batch route: one transaction, duplicate `source_key` no-op, 500-event cap, internal token required.
- **Admin update**: title edit keeps progress; target_count change clamps; type change resets only that objective; added objective creates rows for active holders; removed objective drops only its rows; legacy payload without ids; whitelist/target validation 422; `kill` rejected.
- **History / daily**: re-accept repeatable keeps completed row; faction/perk `completed` checks stay true while re-active; concurrent double accept → one active row; daily refused same UTC day, allowed after midnight (freeze time); NPC list statuses.
- **Collect / deliver / custom / talk_to**: live counts; turn-in refused when short (nothing taken), succeeds and takes (mocked inventory); take replay; deliver happy path / wrong NPC / short / double; custom admin toggle needs `quests:progress`, non-custom → 400; talk_to only for owner with gate.
- **Rewards**: grant failure → pending + message; retry grants once; concurrent retries do not duplicate (operation_key); 404 item → failed_permanent; item names/images in journal.
- **Dialogue actions**: each of 8 server actions incl. security (other's character 403, node of another NPC 404, inactive tree 404, no gate 403, activity lock 409); gift once per character per node and **after a tree re-save** (claim_key preserved); give_item pending retry; gold through ledger op `npc_dialogue_gift` from the NPC region treasury; heal free/paid/full-HP/insufficient; start_battle re-uses the live mob; teleport refusals propagated.
- **Migrations**: `063` up/down idempotence on SQLite where possible, `064` repair cases (frozen active → credited; missing rows inserted; completed quests untouched; `kill` mapped).
- **inventory**: receipts — duplicate grant key adds nothing; take all-or-nothing, plain stacks first, replay, 409 shortages; collect emitter gone.
- **battle-service**: one event per enemy; sea/caravan/boarding mobs resolved before despawn (call order); fallen allies credited; one batch call with `source_key`; `dialogue-battle` validations.
- **character-service**: listener records final location only for players, nothing on rollback, raw-SQL helper, batch posted after commit (mocked); `npc-teleport` refusals; `mobs/spawn`.
- **user-service**: `quests:progress` seeded in `test_rbac_permissions.py` as its own section (CLAUDE.md §10.13), moderator has it, editor not, admin count updated.
- **battle-pass**: `quest_complete` counts completions since season start (incl. repeats).
- **econ**: new contract cases pass in all 4 services (byte-identical files).

### 3.10 Questions for the user (non-blocking; defaults are used unless the user says otherwise)
- **Q1 — незаконченный ежедневный квест.** Если игрок взял ежедневное задание вчера и не сдал — оставить его висеть с прогрессом до сдачи (по умолчанию), или сбрасывать прогресс в полночь? *Рекомендация: оставить — сброс незаконченного это уже механика «таймеров/провала», которую договорились делать потом.* Сброс «можно взять снова» — в 03:00 МСК (00:00 UTC), как остальные суточные лимиты.
- **Q2 — ремонт на проде.** Цели, застрявшие на N-1 из-за бага: засчитать как выполненные (по умолчанию — игроки, скорее всего, продолжали играть, а счётчик стоял) или просто «разморозить», чтобы досчитали сами?
- **Q3 — «Начать бой» в диалоге.** По умолчанию можно повторять (проиграл — попробуй ещё раз), но одновременно у персонажа только один «вызванный» моб от одной реплики; оставшийся в живых моб остаётся обычным мобом локации. Ок?
- **Q4 — «Собрать».** Считаются только предметы в сумке; надетые, в походном рюкзаке, в доме и на аукционе — не считаются. Ок?

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | locations-service migrations + models: `063_quest_rework_schema` (target_npc_id, active_slot + unique swap with FK-index care, quest_reward_grants, quest_event_receipts, dialogue_nodes.claim_key backfill, dialogue_node_claims) and `064_quest_progress_repair` (kill→kill_mob/kill_mob_any, frozen active rows credited per Q2, missing progress rows inserted). Idempotent steps, documented downgrade. | Backend Developer | DONE | `locations-service/app/alembic/versions/063_quest_rework_schema.py`, `064_quest_progress_repair.py`, `app/models.py` | — | `alembic upgrade head` on local MySQL passes twice-safe; `py_compile` OK; models match schema; SQLite test schemas still build |
| 2 | inventory-service: `038_item_op_receipts`; `operation_key` on internal add (receipt + items in one transaction, duplicate → 200 nothing added; admin route ignores it); new `POST /inventory/internal/characters/{cid}/items/take` (all-or-nothing, FOR UPDATE, bag only, plain stacks first, replay by key, 409 with shortages); remove the `collect` emitter. | Backend Developer | DONE | `inventory-service/app/alembic/versions/038_item_op_receipts.py`, `app/models.py`, `app/schemas.py`, `app/main.py` (+`crud.py` if logic goes there) | — | py_compile OK; contract per §3.2; existing inventory tests pass |
| 3 | locations-service progress engine: `SQL_ADVANCE_PROGRESS` (is_completed first) used everywhere; matcher ignores `collect`/`deliver`/`custom` events; `increment` bounds; batch route `/quests/internal/auto-progress/batch` with `quest_event_receipts`; objective whitelist + target validation; `talk_to` emit in GET dialogue (owner only, after gate/tier); remove `visit_location` emits from `move_and_post`/`quick_move`; live collect counts in journal + `check_quest_completable`; journal/NPC list/complete `reward_items` with `item_name/item_image`; `held` field. | Backend Developer | DONE | `locations-service/app/crud.py`, `app/main.py`, `app/schemas.py` | #1 | py_compile OK; §3.1 R1/R2(matcher)/R5(read)/R6/R9(validation)/R10(locations side)/R13(names) behave as specified |
| 4 | locations-service admin & lifecycle: `update_quest` diff by id (R4, incl. legacy no-id payload); accept without DELETE + daily UTC-day rule + `available_again_at` + NPC list status priority (R11/R12); custom manual completion endpoints with `require_permission("quests:progress")` (R8). | Backend Developer | DONE | `locations-service/app/crud.py`, `app/main.py`, `app/schemas.py` | #1, #3 | py_compile OK; admin save keeps progress; history rows kept; daily rule; custom endpoints per §3.2 |
| 5 | locations-service turn-in & rewards: completion flow with collect take (`quest_collect:cq:{id}`), `quest_reward_grants` pending→granted/failed with `operation_key`, response `pending_rewards` + message; `GET /quests/rewards/pending`, `POST /quests/rewards/retry`. | Backend Developer | DONE | `locations-service/app/main.py`, `app/crud.py`, `app/schemas.py` | #1, #2, #3 | py_compile OK; FEAT-181 guarantees intact (existing `test_quest_complete_real_session.py` passes); no duplicates on retry |
| 6 | Econ ops `npc_dialogue_gift` (region treasury → character, like quest_reward) and `npc_heal` (character → region treasury, taxed like teleport) in all 4 `econ_core.py` copies + contract cases in all 4 `tests/econ_contract_cases.py` copies (byte-identical, md5 equal); confirm `econ_operations.op_type` accepts them. | Backend Developer | DONE | `{locations,character,inventory,dungeon}-service/app/econ_core.py`, `.../app/tests/econ_contract_cases.py` | — | md5 of the 4 copies equal (each pair); contract tests pass in all 4 services |
| 7 | character-service: `location_events.py` (ORM `set` listener on `Character.current_location_id`, players only, final location per txn, after_commit fire-and-forget batch POST, cleared on rollback; `note_arrivals` for raw SQL at `caravan_escort_crud.py:732` + any other raw writer found); internal `POST /characters/internal/{cid}/npc-teleport` (mirror of home-teleport, `event_type="npc_teleport"`); internal `POST /characters/internal/mobs/spawn` (spawn_type `dialogue`). | Backend Developer | DONE | `character-service/app/location_events.py`, `app/main.py`, `app/database.py` or app startup (listener registration), `app/caravan_escort_crud.py`, `app/schemas.py` | #3 (batch route contract) | py_compile OK; every move path triggers exactly one visit event after commit; request latency unaffected; internal token on both new routes |
| 8 | battle-service: `_resolve_defeated_enemies` before the `_notify_*` despawning calls; one event per enemy (`kill_mob`+tier / `defeat_npc` / `defeat_any` for players); credit all players on the winning team (alive or fallen) for quests only; single batch call with `source_key="battle:{id}"`; new internal `POST /battles/internal/dialogue-battle` (mob-attack validations minus combat gate). | Backend Developer | DONE | `battle-service/app/main.py` (+ schemas if separate) | #3 | py_compile OK; existing `test_cumulative_stats.py` updated/passing; sea/caravan/boarding mobs counted as `kill_mob` |
| 9 | locations-service dialogue: `action_type` whitelist + per-type `action_data` validation on tree save; `claim_key` preservation via node `id`; `choose` hardening (node ∈ active tree of npc); `POST /npcs/{npc}/dialogue/{node}/action` for give_quest, teleport, start_battle, train_skill, give_item, give_gold, give_xp, heal per §3.1 R14; `deliveries` in GET dialogue; `POST /npcs/{npc}/deliver` (R7). | Backend Developer | DONE | `locations-service/app/main.py`, `app/crud.py`, `app/schemas.py` | #1, #2, #5, #6, #7, #8 | py_compile OK; each action works against mocked downstreams; once-per-character survives a tree re-save |
| 10 | user-service migration `0036` — permission `quests:progress`, moderator (role 3); admin automatic. | Backend Developer | DONE | `user-service/alembic/versions/0036_quest_progress_perm.py` | — | idempotent SELECT-then-INSERT like `0035`; py_compile OK |
| 11 | battle-pass-service: implement `quest_complete` (count completed `character_quests` since season start, incl. repeats); remove from `STUB_MISSION_TYPES`. | Backend Developer | DONE | `battle-pass-service/app/crud.py` | #1 | py_compile OK; mission progress non-zero after completions |
| 12 | Nginx: zone `npc_action_limit` (20 r/m, burst 10) for `^/locations/npcs/[0-9]+/(dialogue/[0-9]+/action\|deliver)$` and `^/locations/quests/rewards/retry$`, declared before the `/locations/` prefix block, in **both** `nginx.conf` and `nginx.prod.conf`; confirm the new internal paths are covered by existing internal blocks. | DevSecOps | DONE | `docker/api-gateway/nginx.conf`, `docker/api-gateway/nginx.prod.conf` | — | `nginx -t` passes in the gateway container; routes reachable; internal paths 403 from outside |
| 13 | Admin frontend: QuestEditor (no `kill`, default `kill_mob`, objective `id` round-trip, deliver item + optional NPC, per-type hints, 422 display) + new `QuestProgressPanel` (custom manual completion, `hasPermission('quests:progress')`) + DialogueEditor (node `id` round-trip, action_data editors for all actions incl. heal price/amount) + `economyLabels.ts` new ops. | Frontend Developer | DONE | `components/AdminNpcsPage/QuestEditor.tsx`, `components/AdminNpcsPage/QuestProgressPanel.tsx` (new), `components/AdminNpcsPage/DialogueEditor.tsx`, `components/Admin/EconomyPage/economyLabels.ts` | #4, #9 (contracts in §3.2 — can start in parallel against the spec) | TS + Tailwind + design-system classes, no `React.FC`, 360px OK; `npx tsc --noEmit` and `npm run build` pass; errors visible |
| 14 | Player frontend: NpcDialogueModal (all actions via the action endpoint, `onOpenShop` wiring in NpcProfileModal, teleport/battle navigation, deliveries block, labels, errors) + QuestsTab/QuestDetail/questModel (readiness from `is_completed`, collect «в сумке», reward names/images, pending-rewards banner + retry, completion warnings) + NpcQuestsModal daily status. | Frontend Developer | DONE | `components/pages/LocationPage/NpcDialogueModal.tsx`, `NpcProfileModal.tsx`, `NpcQuestsModal.tsx`, `components/ProfilePage/QuestsTab/{QuestsTab,QuestDetail,QuestJournalList,questModel}.tsx/.ts` | #3, #5, #9 (spec-parallel) | same frontend checks as #13; no silent failures; mobile layout |
| 15 | QA locations-service: progress engine (matrix, N/N, order guard, optional MySQL test), batch + receipts, admin diff, history/daily, collect/deliver/custom/talk_to, rewards pending/retry, dialogue actions (incl. security + claim after re-save), migrations 063/064 repair cases, econ contract cases. | QA Test | DONE | `locations-service/app/tests/test_quest_rework_*.py` | #1, #3, #4, #5, #6, #9 | all new + existing locations tests pass |
| 16 | QA other services: inventory receipts + take; battle-service emitter (one event/enemy, early resolution order, fallen allies, batch/source_key) + `dialogue-battle`; character-service location hook + `npc-teleport` + `mobs/spawn`; user-service RBAC seeding for `quests:progress` in `test_rbac_permissions.py` (own section, counts updated); battle-pass `quest_complete`. | QA Test | DONE | `inventory-service/app/tests/…`, `battle-service/app/tests/…`, `character-service/app/tests/…`, `user-service/tests/test_rbac_permissions.py`, `battle-pass-service/app/tests/…` | #2, #7, #8, #10, #11 | all tests pass in each touched service |
| 17 | Review: static checks (py_compile, tsc, build, pytest per service), econ copies md5, migrations on local MySQL, live verification: take a quest with count>1 kill objective → N/N + turn-in; collect turn-in takes items; dialogue gift once (also after editing the tree); heal paid; teleport; start_battle; admin save keeps progress; custom manual tick; reward retry. | Reviewer | PASS | all | #1–#16 | checklist §5 passed, live verification done, no console/500 errors |

Task statuses: `TODO` → `IN_PROGRESS` → `DONE` / `FIX_REQUIRED`

#### Frontend notes (#13 / #14) — spec details the frontend had to assume

Coded against §3.2 while the backend routes were not there yet; the reviewer should check these against the final backend:
1. **`DialogueNodeResponse.deliveries[]` (`DeliveryOffer`)** — §3.1 R7 lists the content but not the field names. Frontend reads `progress_id` (required, sent to `POST …/deliver`), `item_id`, `item_name`, `item_image`, `held`, `required` (falls back to `target_count`), optional `quest_title`, `description`, `quest_id`, `objective_id`. Deliveries are taken only from `GET …/dialogue` (not from `choose`), per §3.2.
2. **Action response** — teleport navigates to `location_id`; start_battle navigates to `battlePath(location_id ?? character's current location, battle_id)`. Backend should fill `location_id` for `start_battle` too (NPC location) to be safe.
3. **`available_again_at`** — read as UTC; a naive ISO string (Pydantic v1 default for naive datetimes) gets a `Z` appended before formatting.
4. **Admin progress toggle response** — `POST /admin/quests/progress/{id}` «returns the updated objective»: frontend reads `is_completed` / `current_count` from it if present, otherwise applies `completed ? target : 0` locally.
5. **Objective `sort_order`** — QuestEditor now sends `sort_order = row index` (was always 0); per R4 this does not reset progress.
6. **Skill picker** — `train_skill` uses a new `skill` kind in `Admin/DungeonsPage/editor/pickers.tsx` (search `GET /skills/admin/skills/?q=&mob=false`, lookup `GET /skills/admin/skills/{id}`), which needs `skills:read`; an editor without it sees «Не удалось выполнить поиск».
7. **`heal` action_data** — saved as `{price: int ≥ 0 (default 0), amount: int | null}`; `give_item` as `{item_id, quantity (default 1)}`; `open_shop` as `{}`; the others exactly as in the R14 table.
8. **Collect readiness** — the journal trusts per-objective `is_completed` (falls back to `current_count >= target_count` if absent) and shows «в сумке: held из target» only when `held` is present; a quest with 0 objectives is no longer blocked visually.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS (one MEDIUM recommendation, non-blocking for a one-way deploy; see issue 1)

#### Checks
- [x] Types match (Pydantic ↔ TS interfaces): DeliveryOffer, DialogueActionResponse, DeliverResponse, RewardGrantRead, AdminProgressObjectiveRead, QuestAvailableRead.available_again_at, `held`, `item_name`/`item_image` all match the "Frontend notes (#13/#14)" and the TS models.
- [x] API contracts consistent (backend ↔ frontend ↔ tests). Cross-service: battle → `/locations/quests/internal/auto-progress/batch` (source_key `battle:{id}`); character location hook → batch `visit_location`; inventory `items/take` + `operation_key` receipts; dialogue actions → `/characters/internal/{id}/npc-teleport`, `/characters/internal/mobs/spawn`, `/battles/internal/dialogue-battle`, skills assign. `scripts/check_econ_copies.sh`: all 4 econ copies identical.
- [x] No stubs/TODO without tracking (battle-pass `quest_complete` is no longer a stub).
- [x] `python -m py_compile`: OK on all 53 changed Python files.
- [x] `npx tsc --noEmit` (frontend container): 0 errors.
- [x] `npm run build` (frontend container): OK (1m28s).
- [x] `pytest` (in containers): locations 3752 passed / 8 skipped (`--asyncio-mode=auto`); inventory 2594 / 1 skipped; battle 2429 / 10 skipped; user 810 / 5 skipped; battle-pass 182 passed; dungeon econ contract (`-k econ`) 475 passed; character 11459 passed / 2 skipped (22 min).
- [x] Migrations on local MySQL: locations 064→062→064 (repair 0/0/0; second upgrade is a no-op), inventory 038→037→038, user 0036→0035→0036. Single heads; head pins match. `docker compose config`: OK.
- [x] Security: the new player routes check ownership (403 for another user's character, 401/403 without a token), the gate and tier, and not-in-battle. The internal routes (batch, items/take, npc-teleport, mobs/spawn, dialogue-battle) return 403 through the gateway, checked live. Admin progress needs `quests:progress` (401 without a token). Nginx `npc_action_limit` (20r/m, burst 10) is in both configs and identical to the running gateway; `nginx -t` OK. Inputs are validated (422 with Russian messages, ranges on amounts and counts); SQL is parameterized.
- [x] Frontend displays all errors to the user (toasts and inline errors; 409 «Вы уже получили это», 400 «Вы полностью здоровы», 422 with the task or node number).
- [x] User-facing strings are in Russian.
- [x] Frontend rules: no `React.FC`, no new SCSS/JSX, no `any`; the new components use Tailwind. PendingRewardsBanner checked at 360px: no horizontal overflow (scrollWidth 343).

#### Live verification (localhost, Chrome; char 763, NPC 33, quest 990005)
- **Admin.** A quest with kill_mob 49×3, collect 13×2, custom, deliver 12×1, talk_to 33 and visit_location 198 was created through the same contract as the UI. Legacy `kill` is rejected with 422 «Неизвестный тип задачи». A dialogue tree with all 9 action types was saved, including heal with price 5 and no amount; give_gold with amount 0 is rejected with 422. In the QuestEditor UI the title was edited after progress existed: progress was kept and the objective ids were unchanged. In QuestProgressPanel «Особое» was ticked and shows «Выполнено — снять».
- **Player.**
  - give_quest from the dialogue: «Квест принят».
  - Delivery offer «Передать: … 1 из 1» delivered; talk_to 1/1.
  - give_gold, give_item, give_xp and train_skill: each worked once, and the repeat returned 409. After the tree was re-saved in the admin DialogueEditor (node ids changed 38–47 → 48–57), gold and item still returned 409: the claim_key carried over.
  - Paid heal: «Вы исцелены (+675 HP) за 5 марок». Heal at full HP returned 400.
  - Guards: open_shop 200; a wrong NPC returns 404; a character without the gate returns 403.
  - start_battle ×3 against Бакэзори (battles 337/338/339), all won in the battle UI. kill_mob went 1/3 → 2/3 → **3/3** (no N-1). One receipt per battle. A start_battle during a fight returns 409 «Действие недоступно во время боя».
  - Teleport: «Вы прибыли в локацию «Ройбширские Дороги»»; visit_location 1/1 through the character-service hook.
  - collect showed held 2/2 live.
  - Turn-in from the profile journal: both collect items (13×2) were taken under receipt `quest_collect:cq:990009`. Gold +10, xp +5. Reward item «Зелье маны (малое)» was shown by name and granted (grant status `granted`, key `quest_reward:grant:1`). Repeat complete returns 404; re-accept returns 400 «Квест уже выполнен».
  - Pending-reward banner: an injected `failed` grant showed «Невыданные награды» with the item name. «Повторить выдачу» granted it (attempts 2) and showed the toast «Награды выданы».
- **Console and server errors.** No console errors. No 5xx from locations, battle or inventory. character-service logged 9× 500 on `/characters/internal/evaluate-titles`, called from character-attributes and inventory for character id 1, which does not exist locally (FK failure). This is a local-data artefact unrelated to FEAT-218.
- **Cleanup.** The test quest, progress, grants and receipts, dialogue tree 8, its claims, the intent post and gate, the learned skill and the given items were removed. The dead dialogue mobs (active_mobs 180–182) remain as normal state. Balance (+12) and passive xp (+8) were left so the econ ledger stays consistent.

#### Issues Found
| # | File:line | Description | Assigned To | Status |
|---|-----------|-------------|-------------|--------|
| 1 | `services/locations-service/app/main.py:2978`, `:3001`, `:4239` | Idempotency keys come from AUTO_INCREMENT ids (`dialogue_gift:{claim_id}`, `quest_reward:grant:{grant_id}`), but the ledger and `item_operation_receipts` that store them outlive those tables. If the ids restart, a new claim or grant collides with an old key: a 063 downgrade/upgrade (rollback) or any table rebuild restarts them, and here it happened after the review's own 063 down/up. Effects: give_gold was refused live with «Вы уже получили это» and the claim rolled back. A grant would be marked `granted` from an old receipt without the item ever being given. A normal one-way deploy does not hit this (fresh tables, no old keys). Fix: build the keys from stable values, e.g. `dialogue_gift:{character_id}:{claim_key}` and a UUID column per grant, and update the tests that pin the key format. | Backend Developer | RECOMMENDED (non-blocking) |
| 2 | `QuestProgressPanel.tsx` / admin progress API | The admin panel shows the stored collect counter (0/2) instead of the live bag count the player sees. | Frontend/Backend | LOW |
| 3 | `PendingRewardsBanner` / `failed_permanent` grants | A `failed_permanent` grant (e.g. a deleted item) keeps the banner forever, and «Повторить» cannot help. Needs a dismiss or admin resolution. | Backend/Frontend | LOW |
| 4 | `main.py` `_action_heal` | The full-HP check uses stored `current_health` without settling regeneration first, so it may charge for a heal that regeneration would have done anyway. | Backend Developer | LOW |
| 5 | `main.py` `deliver_to_npc` | No not-in-battle check (the other dialogue actions have one). | Backend Developer | LOW |
| 6 | `QuestEditor.tsx` reward list | Shows «Предмет #2» instead of the item name (probably pre-existing). | Frontend Developer | LOW |

---

## 6. Logging (filled by all agents — in Russian)

Running log of progress updates. Each agent writes brief Russian entries here.

[LOG] 2026-12-13 — Backend Dev: задача #2 завершена (inventory-service): миграция 038_item_op_receipts (таблица item_operation_receipts); выдача по internal-роуту с operation_key — ровно один раз (повтор → 200 и пусто, админский роут ключ игнорирует); новый POST /inventory/internal/characters/{cid}/items/take — «всё или ничего», FOR UPDATE, только сумка, сначала чистые стопки, повтор по ключу, 409 со списком нехватки; событие collect из выдачи удалено. Alembic up/down/up в контейнере OK, полный pytest 2572 passed / 1 skipped, живой прогон на MySQL OK; доки обновлены
[LOG] 2026-12-13 — Backend Dev: задача #7 завершена (character-service): новый модуль location_events.py — ORM-слушатель смены current_location_id (только игроки, итоговая локация за транзакцию, после коммита пакет visit_location в locations-service фоновым потоком с таймаутом, при откате сбрасывается, ошибки только в лог); note_arrivals для сырого UPDATE — единственный такой писатель во всех сервисах caravan_escort_crud.move_escorts; внутренние POST /characters/internal/{id}/npc-teleport (зеркало home-teleport, event_type=npc_teleport, + отказ территории фракции) и POST /characters/internal/mobs/spawn (моб хранится как manual — ENUM не менялся); в тестах отправка подменена фикстурой location_arrivals; 19 новых тестов, профильные наборы 2937 passed / 1 skipped, полный прогон 11430 passed / 2 skipped; доки обновлены
```
[LOG] YYYY-MM-DD HH:MM — PM: фича создана, запускаю анализ
[LOG] YYYY-MM-DD HH:MM — Analyst: начал анализ кодовой базы
[LOG] YYYY-MM-DD HH:MM — Analyst: анализ завершён, затронуто N сервисов
[LOG] YYYY-MM-DD HH:MM — Architect: начал проектирование
[LOG] YYYY-MM-DD HH:MM — Architect: спроектировано N задач
[LOG] YYYY-MM-DD HH:MM — Backend Dev: начал задачу #1
[LOG] YYYY-MM-DD HH:MM — Backend Dev: задача #1 завершена
[LOG] YYYY-MM-DD HH:MM — Frontend Dev: начал задачу #2
[LOG] YYYY-MM-DD HH:MM — Frontend Dev: задача #2 завершена
[LOG] YYYY-MM-DD HH:MM — QA: тесты написаны, N тестов проходят
[LOG] YYYY-MM-DD HH:MM — Reviewer: проверка завершена, результат PASS
[LOG] YYYY-MM-DD HH:MM — PM: фича закрыта
[LOG] 2026-12-12 — Analyst: анализ квестовой системы завершён. Из 16 типов целей 4 мёртвые (kill, talk_to, deliver, custom); у остальных счётчик с целью больше 1 замирает на N-1 (порядок присваивания в UPDATE, проверено на MySQL), kill_mob_any/defeat_any считаются дважды, правка квеста в админке стирает прогресс игроков; из 9 действий диалога работает только give_quest. Затронуто 6 сервисов + фронтенд, отчёт в разделе 2
[LOG] 2026-12-12 — PM: пользователь решил — сначала ремонт существующего (эта фича), новые механики отдельно; решения по ремонту «как предлагаешь», лечение в диалогах настраиваемое; запускаю архитектора
[LOG] 2026-12-13 — Architect: проектирование завершено — 17 задач (11 backend, 1 DevSecOps, 2 frontend, 2 QA, 1 review), 10 новых/изменённых API-контрактов, миграции locations 063/064, inventory 038, user 0036; 4 вопроса пользователю с вариантами по умолчанию (§3.10)
[LOG] 2026-12-13 — Backend Dev: задача #10 завершена — миграция user-service 0036 (quests:progress, модератор; админ автоматически), идемпотентная; upgrade/downgrade/upgrade в контейнере прошли, право выдано роли 3
[LOG] 2026-12-13 — DevSecOps: задача #12 завершена — зона npc_action_limit (20 r/m, burst 10) на действия диалога, сдачу доставки и повтор наград в nginx.conf и nginx.prod.conf; nginx -t OK для обоих (prod — во временном контейнере с фиктивным сертификатом), dev-шлюз перезагружен (конфиг не примонтирован — скопирован в контейнер, до пересборки образа), 12-й запрос подряд получает 429; новые внутренние пути (/locations/quests/internal/auto-progress/batch, /inventory/internal/.../items/take, /characters/internal/{id}/npc-teleport, /characters/internal/mobs/spawn, /battles/internal/dialogue-battle) закрыты существующими блоками — проверено живыми запросами, все 403
[LOG] 2026-12-13 — Backend Dev: задача #6 завершена — операции книги `npc_dialogue_gift` (казна региона → персонаж, без налога) и `npc_heal` (персонаж → казна региона, налог 10 % стране) добавлены в 4 копии econ_core.py (группа NPC_DIALOGUE_OP_TYPES) и 3 контрактных сценария в 4 копии econ_contract_cases.py; check_econ_copies.sh — все копии идентичны; econ_operations.op_type — VARCHAR(50), миграция не нужна; контрактные тесты прошли во всех 4 сервисах, описание в docs/services/locations-service.md
[LOG] 2026-12-13 — Backend Dev: задача #1 завершена — миграции locations-service 063_quest_rework_schema (target_npc_id; active_slot + уникальный ключ uq_character_quest_active вместо uq_character_quest, индекс под FK quest_id проверяется до снятия старого ключа; таблицы quest_reward_grants, quest_event_receipts, dialogue_node_claims; dialogue_nodes.claim_key с UUID для существующих узлов, оба claim_key в ascii_bin — чтобы JOIN не падал на смешении collation) и 064_quest_progress_repair (kill → kill_mob/kill_mob_any, замёрзшие на N-1 цели активных квестов засчитаны по Q2, недостающие строки прогресса дописаны); модели обновлены, закрепления головы миграций в test_customs_posts/test_pirate_havens сдвинуты на 064. На локальном MySQL: upgrade → downgrade ×2 → upgrade → stamp 062 + повторный upgrade — всё OK; ремонт на тестовых строках дал ожидаемые 2/1/1; вторая активная строка отклоняется, история разрешена; откат с потерей истории (остаётся самая новая строка) проверен; модели собираются на SQLite
[LOG] 2026-12-13 — Backend Dev: задача #8 завершена (battle-service): побеждённые определяются в _resolve_defeated_enemies до колбэков набегов/караванов/абордажа (мобы больше не теряются после деспауна); ровно одно событие на врага (kill_mob+тир / defeat_npc / defeat_any за игрока) — двойного счёта нет; задания засчитываются всем игрокам команды-победителя, включая павших (статистика — по-прежнему живым); один запрос /locations/quests/internal/auto-progress/batch на бой с source_key=battle:{id}, ошибки — WARNING со статусом; новый внутренний POST /battles/internal/dialogue-battle (проверки mob-attack без боевого поста, X-Internal-Token). py_compile OK, полный pytest 2406 passed / 10 skipped, новый test_quest_battle_events.py (25 тестов), доки обновлены
[LOG] 2026-12-13 — Frontend Dev: задачи #13 и #14 завершены (по контрактам §3.2, бэкенд-роуты ещё не готовы). Админка: редактор квестов без «Убить», по умолчанию «Убить моба», id задач уходят обратно (прогресс игроков не теряется), «Доставить» — предмет + необязательный НПС, подсказка «как засчитывается» под каждой задачей, ошибки 422 с номером задачи; новая панель «Игроки с заданием» (ручная отметка «Особое», только с правом quests:progress); редактор диалогов — id узлов уходят обратно, параметры для всех действий (квест, локация, моб, навык — новый поиск навыков, предмет+кол-во, деньги, опыт, лечение: цена и сколько, пусто = полностью), проверка перед сохранением; подписи операций npc_dialogue_gift / npc_heal. Игрок: все действия диалога идут через новый эндпоинт, «Открыть магазин» открывает магазин НПС, телепорт/бой — переход на страницу, блок «Передать: предмет (N из M)», кнопки разовых подарков гаснут после получения; журнал — готовность по is_completed с сервера, «в сумке: N из M» для «Собрать», названия и картинки наград, баннер «Невыданные награды» с повтором, предупреждение при частичной выдаче и о том, что предметы заберут; список заданий НПС — «выполнено, доступно снова …» для ежедневных. tsc --noEmit и npm run build в контейнере — OK. Допущения по контрактам — в разделе 4, «Frontend notes»
[LOG] 2026-12-13 — Frontend Dev: доработки после ревью — в баннере «Невыданные награды» у исчезнувших предметов кнопка «Скрыть» (POST /quests/rewards/{grant_id}/dismiss, ошибки 409/403/404 показываются); в панели «Игроки с заданием» для «Собрать» — «в сумке: N из M»; в редакторе квеста предметы-награды снова с названиями (подтягиваются из каталога). tsc и build в контейнере — OK
[LOG] 2026-12-13 — Backend Dev: задача #11 завершена — в battle-pass-service тип заданий quest_complete больше не заглушка: считаются завершённые строки character_quests всех персонажей игрока с completed_at не раньше начала сезона (каждый повтор — отдельная строка, засчитывается); убран из STUB_MISSION_TYPES. Зеркальная таблица в conftest, новый test_quest_missions.py (5 тестов), старый тест-заглушка переименован. py_compile OK, полный pytest в контейнере — 177 passed; доки обновлены
[LOG] 2026-12-13 — Backend Dev: задача #3 завершена (locations-service): единая запись прогресса SQL_ADVANCE_PROGRESS (is_completed присваивается раньше current_count, CASE вместо LEAST) во всех путях; сопоставитель игнорирует collect/deliver/custom и старый kill; increment 1…1 000 000; пачечный POST /locations/quests/internal/auto-progress/batch с квитанцией quest_event_receipts (повтор source_key → duplicate: true); белый список типов целей + проверка цели (422 в формате Pydantic с номером задачи); talk_to засчитывается в GET диалога только владельцу после гейта и тира; visit_location из move_and_post/quick_move убран; «Собрать» считается вживую по сумке (поле held), в журнале/списке НПС/ответе сдачи у наград item_name и item_image
[LOG] 2026-12-13 — Backend Dev: задача #4 завершена: сохранение квеста сравнивает цели по id (и попарно для старого payload без id) — правка названия/описания/наград прогресс не трогает, смена типа/цели обнуляет только эту цель, изменение target_count обрезает счётчик, новая цель получает строки прогресса у активных держателей; accept больше ничего не удаляет (гонка ловится уникальным ключом → «Квест уже принят»), ежедневный — раз в сутки UTC (03:00 МСК), available_again_at в списке НПС (UTC с +00:00), приоритет статусов active > completed > available; админские GET /admin/quests/{id}/progress и POST /admin/quests/progress/{id} под require_permission("quests:progress"), только «Особое» и только активный квест
[LOG] 2026-12-13 — Backend Dev: задача #5 завершена: сдача — сначала живая проверка «Собрать» (400 «Не хватает предметов: … (N из M)»), затем забор через inventory take с ключом quest_collect:cq:{id}, потом условное завершение + золото + опыт + строки quest_reward_grants (pending) одним коммитом, выдача каждой строки с operation_key quest_reward:grant:{id} → granted / failed / failed_permanent; в ответе pending_rewards и сообщение о частичной выдаче; GET /quests/rewards/pending и POST /quests/rewards/retry. py_compile OK; полный pytest locations-service — 3503 passed / 5 skipped (поправлен test_quest_complete_real_session под строки выдачи), новый test_quest_rework_core.py (45 тестов); живой прогон на MySQL: убийства 2 → пересохранение квеста (прогресс 2/3 сохранён) → повтор ключа боя — дубль → 3/3, сдача с выдачей предмета (granted), повторное взятие обычного — «Квест уже выполнен»; «Собрать»: 0 из 2 → 400, после выдачи 2/2 → сдача, предметы забраны; тестовые данные удалены. Доки обновлены
[LOG] 2026-12-13 — QA Test: задача #16 завершена — дописаны недостающие тесты в 5 сервисах: inventory (test_item_op_receipts_gaps.py, 22: гонка одного ключа на выдаче и заборе, ключ чужого персонажа/другого типа → 409, повтор при пустой сумке, токен, границы и «инъекционные» ключи хранятся как есть, неизвестный предмет), battle (test_quest_battle_events_gaps.py, 23: моб из набега/каравана/абордажа засчитывается kill_mob после деспауна, тиры, победа команды 1, павшие союзники × все враги, повтор боя — тот же source_key, dialogue-battle: неизвестный/без сознания моб, кривые payload, токен до БД), character (test_quest_location_paths.py, 29: ровно одно visit_location на каждом пути — update_location/быстрый ход/группа, админ-перенос, домашний телепорт, нокаут в данже, тюрьма, высадка с корабля, охрана каравана; отказ и откат — ничего; npc-teleport/mobs/spawn — токен, кривые тела, блокировка), user (раздел 16 в test_rbac_permissions.py, 11: quests:progress — модератор да, редактор/игрок нет, реальный upgrade 0036 на SQLite дважды, дочинка недостающей выдачи, downgrade → upgrade), battle-pass (test_quest_missions_gaps.py, 5). Полные прогоны: inventory 2594 passed/1 skipped, battle 2429/10, character 11459/2, user 810/5, battle-pass 182. Багов не найдено
[LOG] 2026-12-13 — Backend Dev: задача #9 завершена (locations-service): при сохранении дерева диалога — белый список действий и нормализация action_data (heal {price=0, amount|null}, give_item {item_id, quantity=1}, open_shop {} …; 422 с номером узла), проверка целей (квест этого НПС, локация, шаблон моба, навык, предмет); claim_key переносится на пересозданный узел по его id (только id этого дерева); choose и действия принимают только узел активного дерева этого НПС (иначе 404); новый POST /npcs/{npc}/dialogue/{node}/action — владение → блокировка → узел → гейт «Диалог с НПС» + тир → не в бою; give_quest, teleport (npc-teleport), train_skill, give_item (pending-claim + operation_key dialogue_gift:{claim}), give_gold (npc_dialogue_gift из казны региона НПС, тот же ключ), give_xp, heal (лечение, затем списание npc_heal), start_battle (один живой вызванный моб на персонажа и узел, CAS-маркер против двойного спавна, location_id = локация НПС); deliveries в GET диалога и POST /npcs/{npc}/deliver (take с ключом quest_deliver:cqp:{id}). Добавлен SKILLS_SERVICE_URL (по умолчанию http://skills-service:8003). Новый test_dialogue_actions.py (53 теста), в test_reputation_trade подменено чтение доставок (в фикстуре нет таблиц квестов); полный pytest locations-service — 3556 passed / 5 skipped; живой прогон на локальном MySQL: золото 1 раз → 409, после пересохранения дерева — 409; опыт/предмет 1 раз; лечение за 5 (+10−5 к балансу, операции в книге с region_id); deliveries → передача → повтор 409; бой создан (336) и закрыт; телепорт в 57; тестовые данные убраны. Доки обновлены
[LOG] 2026-12-13 — QA Test: задача #15 завершена (locations-service): новые test_quest_rework_qa.py (152 теста: полная матрица событие × тип цели через одиночный и пачечный путь, ровно N из N для всех 12 счётных типов, окно write_chars, страж порядка SET + необязательный прогон на MySQL по MYSQL_TEST_URL во временной таблице — 3 теста, на локальном MySQL прошли и подтвердили, что старый порядок даёт N-1; пачка — откат вместе с квитанцией при сбое, токен 401/503, лимиты 422; дифф админки — порядок, чужие/повторные id, смена цели/получателя, рост счётчика переоткрывает, история не трогается, частичный legacy; история/ежедневные/повторяемые/ключ одной активной строки; «Собрать», выдача наград, RBAC quests:progress по HTTP, talk_to, 401 без токена; миграция 064 — все случаи ремонта и идемпотентность, проверки 063) и test_quest_rework_dialogue_qa.py (46 тестов: отказы всех внешних сервисов, разовость на персонажа, лечение, смена типа реплики, choose, доставка); проверка NPC_DIALOGUE_OP_TYPE_NAMES в test_econ_contract.py. Проба «бой → подарок»: игрок НЕ блокируется (строка заявки переиспользуется, подарок выдаётся один раз). Найден баг: при сдаче «Собрать» предметы забираются до фиксации сдачи — если после забора что-то падает, квест остаётся активным без предметов, и живая проверка нехватки навсегда блокирует сдачу (закреплён strict xfail). Полный прогон: 3751 passed / 8 skipped / 1 xfailed
[LOG] 2026-12-13 — Backend Dev: исправлена блокировка квеста «Собрать» после сбоя (находка QA #15): перед забором предметов коммитится метка quest_collect:cq:{id} в quest_event_receipts; если сдача упала уже после забора, следующая сдача пропускает локальную проверку сумки и повторяет take тем же ключом (inventory отвечает повтором, второй раз ничего не забирается, нехватка при настоящем заборе — по-прежнему 400 «Не хватает предметов…»). xfail в test_quest_rework_qa.py снят — тест проходит; py_compile OK, полный pytest locations-service — 3752 passed / 8 skipped; доки обновлены
[LOG] 2026-12-13 — Reviewer: задача #17 — PASS. py_compile, tsc, build OK; pytest: locations 3752/8, inventory 2594/1, battle 2429/10, user 810/5, battle-pass 182, character 11459/2, контракт экономики dungeon 475; копии econ идентичны; миграции up/down/up OK. Живая проверка: убийство 3 мобов → 3/3, сдача забрала «Собрать», награды с названиями выданы, подарки разовые и после пересохранения дерева, лечение платное, телепорт засчитал посещение, бой из диалога, «Особое» отмечено админом, баннер невыданных наград и повтор работают; ошибок в консоли и 5xx по фиче нет. Рекомендация MEDIUM: ключи идемпотентности dialogue_gift/quest_reward строятся из AUTO_INCREMENT и сталкиваются после отката/пересоздания таблиц (main.py:2978/3001/4239); плюс 5 мелких замечаний LOW. Тестовые данные удалены
[LOG] 2026-12-13 — Backend Dev: правки по ревью (locations-service): ключи идемпотентности больше не держатся на одних AUTO_INCREMENT id — подарки диалога dialogue_gift:{персонаж}:{claim_key}, награды quest_reward:grant:{grant_key} (новая колонка-UUID quest_reward_grants.grant_key с уникальным индексом, добавлена в миграцию 063 идемпотентным шагом; на локальной MySQL 063/064 перепрогнаны дважды), «Собрать»/«Доставить» — id + персонаж + время принятия квеста; панель «Игроки с заданием» показывает «Собрать» по сумке (held); лечение сначала пересчитывает регенерацию (settle-regen, сбой → 502); передача предмета НПС в бою → 409; новый POST /locations/quests/rewards/{grant_id}/dismiss {character_id} — скрыть невыдаваемую (failed_permanent) награду. Тесты с форматами ключей обновлены, добавлено 6 тестов; py_compile OK, полный pytest — 3757 passed / 8 skipped; живой прогон сдачи с наградой и «Собрать» — OK, тестовые данные удалены; доки обновлены
[LOG] 2026-12-13 — PM: ревью пройдено, правки по замечаниям сделаны, фича закрыта; коммит и пуш — по слову пользователя
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Ремонт системы квестов готов, ревью PASS (2026-12-13).

- Счётчики целей доходят ровно до N из N (раньше застревали на N-1); убийства не считаются дважды; морские монстры, охрана караванов и мобы абордажа идут в счёт; павшие союзники получают прогресс.
- Правка квеста в админке больше не стирает прогресс игроков.
- Заработали «Поговорить», «Доставить», «Особое» (ручная отметка модератором, право `quests:progress`); «Собрать» считает предметы в сумке и забирает их при сдаче; «Посетить локацию» — при любом способе попасть в локацию; устаревший «Убить» превращён в «конкретного/любого моба».
- Ежедневные обнуляются в 03:00 МСК; повторяемые хранят историю выполнений.
- Награды-предметы не теряются: повтор выдачи без дублей, плашка в журнале; названия и картинки наград.
- Все 9 действий в диалогах НПС работают; подарки — один раз на персонажа, лечение настраивается (бесплатно/за плату, сколько).
- Боевой пропуск: задание «выполни N квестов» считает.
- Миграции: locations 063/064 (064 разово чинит зависший прогресс на проде), inventory 038, user 0036.
- Известное: ключ выдачи денег за квест (FEAT-181) — в ISSUES.md (LOW).
- Новые механики (цепочки, этапы, выбор награды, условия в диалогах и т.д.) — отдельной фичей.
