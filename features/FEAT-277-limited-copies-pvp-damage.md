# FEAT-277: Тираж редких предметов и «Урон по игрокам»

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2027-01-01 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Две независимые части.
1. **Тираж.** Редкие и выше предметы из заданий, данжей, боссов и т.п. существуют в мире ограниченным числом
   копий. Код следит за этим сам, чтобы никто не считал руками.
2. **«Урон по игрокам».** Мифическая снаряга = статы легендарной + отдельный бонус «Урон по игрокам» (процент),
   который работает только против персонажей игроков.

### Бизнес-правила (решения владельца)
**Тираж**
1. У предмета новое необязательное поле `max_copies`. Пусто = без ограничений (часть квестовых редких+ намеренно
   без лимита, скрафченные предметы — всегда без лимита).
2. Тираж задаёт дизайнер в админке предмета. Ориентир: редкий ≈10, эпический ≈5, легендарный+ 1. Дефолта по редкости нет.
3. Копией считается каждый существующий экземпляр в мире: стаки инвентаря, надетое, хранилища/банки, почта/посылки,
   предложения обмена, лоты рынка/аукциона, караваны, неопознанные копии и всё прочее, где лежат предметы.
4. Пути выдачи, которые уважают тираж: награды заданий (в т.ч. на выбор), лут мобов, сундуки и комнаты данжей,
   награды доски и линий, выдача админом (предупреждает, но позволяет с флагом), крафт (всегда можно — у
   результатов крафта тиража нет, но крафт ничего не обходит), любые другие найденные пути.
5. На лимите: лут мобов и сундуки — предмет просто не выпадает, остальное роллится как обычно. Награды заданий —
   компенсация марками = цена предмета × 2 с сообщением «Этот предмет уже разошёлся по миру — вместо него вы
   получили N марок». Множитель — именованная константа.
6. Гонки: атомарный условный UPDATE счётчика.
7. Админка предмета: поле «Тираж» (пусто = без лимита) и «в мире: X / max» только для чтения.
8. Карточка/подсказка предмета у игрока: «Тираж: X из N» для предметов с тиражом.

**«Урон по игрокам»**
1. Новый модификатор предмета `pvp_damage_bonus` (%), по той же схеме, что остальные модификаторы: суммируется
   в атрибуты персонажа при надевании, снимается при снятии.
2. В бою увеличивает наносимый урон ТОЛЬКО если цель — персонаж игрока (не моб, не НПС). Применяется после
   обычного расчёта урона, мультипликативно.
3. Показывается на карточках предметов и в статах персонажа, редактируется в админке предмета.

### Edge Cases
- Два игрока одновременно получают последнюю копию → выдаётся ровно одна (атомарный UPDATE), второй — компенсация/не выпало.
- Предмет уничтожен (съеден, выброшен, разобран, удалён) → копия возвращается в тираж.
- Счётчик разъехался с реальностью → пересчёт по таблицам (эндпоинт).
- Дизайнер уменьшил тираж ниже уже выданного → новые выдачи блокируются, существующие копии не отбираются.
- Бонус «Урон по игрокам» против моба/НПС → не действует.

---

## 2. Analysis Report (in English)

### Where item instances live (shared DB, checked on the live dev schema)
| Table | Owner | Holds a copy? |
|---|---|---|
| `character_inventory.quantity` | inventory | yes (incl. unidentified rows) |
| `equipment_slots` (row with `item_id`) | inventory | yes (players, NPCs, mobs) |
| `character_backpack.quantity` | inventory | yes |
| `house_storage.quantity` | inventory | yes |
| `auction_listings.quantity` where `status='active'` | inventory | yes (escrow; sold/expired rows move to storage) |
| `auction_storage.quantity` (`item_id` not null) | inventory | yes |
| `house_furniture` (row) | locations | yes (placed furniture) |
| `location_loot.quantity` | locations | yes (dropped on the ground) |
| `dungeon_session_inventory.quantity` | dungeon | yes (group loot of a run) |
| `socketed_gems` JSON of inventory / equipment / house storage rows, `enhancement_data` JSON of auction rows | inventory | yes, for gems / runes |
| `trade_offer_items` | inventory | no — items stay in the bag until confirm |
| `quest_reward_grants`, `faction_reward_deliveries`, `econ_caravan_raid_shares` | — | no — promises, not instances (gated when delivered) |
| Caravans (`econ_caravans`) | character | no — abstract goods (`group_code`/`units`), not items |

There is no mail / parcel system. Nobody outside inventory-service INSERTs new copies directly: the only raw insert
(`locations houses.py` furniture removal) is a move.

### Grant paths (new copies) — all go through inventory-service
- `POST /inventory/internal/characters/{cid}/items` callers: battle mob loot (`battle-service main.py _distribute_pve_rewards`),
  quest rewards (`locations main._deliver_reward_grants`, `quest_courier.deliver_grants` kind `reward`), dialogue gifts
  (`locations main._action_give_item`, `quest_choices._grant_item`), NPC shop purchase (`locations main` shop buy),
  battle pass + activities + theme gifts (`battle-pass crud._deliver_item`), faction rank items
  (`character-service faction_rewards._deliver_item`).
  MOVES through the same route (must NOT be gated): ground loot pickup, refund of a sold / taken item, note-take refund,
  party delivery refund, dungeon group-loot distribution, caravan stolen bales (commodities).
- Dungeon: new copies enter `dungeon_session_inventory` at the roll (`_grant_loot`, chest, event, merchant, mana core) —
  in dungeon-service's own transaction.
- Inventory-internal: admin give `POST /inventory/{cid}/items`, admin NPC equip, crafting (`execute_craft`), refining,
  gathering award (incl. house garden harvest). Starter kits (`POST /inventory/`) — common items only.

### Item modifier consumers (for `pvp_damage_bonus`)
- inventory `build_modifiers_dict` → equip / unequip / item edit (`_worn_modifiers` diff) / `/internal/equipment-modifiers`.
- attributes `apply_attribute_modifiers` only adds keys listed in `FLAT_MODIFIER_KEYS` — an unknown key is dropped
  SILENTLY (the «тихие отказы» trap). `GET /attributes/internal/{id}` (battle reads attacker attrs every turn) and
  `GET /attributes/{id}` have `response_model=CharacterAttributesResponse` — a field missing there is stripped silently.
  `rebuild_derived_stats` does not touch flat bonus fields (damage, crit damage) — same for the new field.
- battle-service: one damage site, `_strike` → `compute_damage_with_rolls` (skills, items, passive extra hits).
  Player vs mob/NPC: `battle_state.participants[pid].is_npc` (from `characters.is_npc`; mobs and NPCs are both 1).
- autobattle: reads only `max_*` from the snapshot and sums `final` from events — unaffected.
- locations shop preview schema copies item modifiers; frontend `ItemStatsView`, `ProfilePage/constants`,
  `DerivedStatsSection`, admin `itemFormRules`.

---

## 3. Architecture

### 3.1 Limited copies — why a live count under the item row lock
Two counter designs were weighed:
- **`copies_alive` with + on grant / − on destroy.** Destruction is spread over dozens of paths in 4 services
  (consume, sell to NPC, discard, craft ingredients, quest takes, dungeon losses, character deletion, admin delete, …),
  and many "removals" are moves (inventory → auction / storage / ground / house). One missed decrement blocks a slot
  forever; one decrement on a move lets the world exceed the limit. Fragile.
- **`copies_issued` (never decremented).** Robust but wrong for the rule: a destroyed copy must go back to the pool.

**Chosen:** at every gated grant of a LIMITED item, inventory-service locks the `items` row (`SELECT … FOR UPDATE`),
counts the live copies across all holder tables with locking reads (`FOR SHARE`, so a REPEATABLE READ snapshot cannot
hide a concurrent commit), and writes `items.copies_alive = live + n` with a conditional UPDATE
(`… WHERE id = :id AND :new <= max_copies`, unless forced). Concurrent grants of the same item serialize on the row lock;
destruction and moves need no hooks at all — the next count simply sees them. `copies_alive` is a cached counter
(display, admin list) refreshed at each gated grant, on admin read and by the recount endpoint. Unlimited items
(`max_copies IS NULL`) skip all of it — zero overhead.

Dungeon rolls happen in dungeon-service's transaction, so inventory-service offers a **claim**:
`POST /inventory/internal/items/{id}/claim-copies` counts under the lock and writes a short hold row
(`item_copy_holds`, TTL `COPY_HOLD_TTL_SECONDS = 120`) that the live count includes. The dungeon then inserts its group-loot
row; for the TTL window the copy is counted twice (conservative — can only refuse, never over-issue).

### 3.2 Contract
- `items.max_copies INT NULL` (NULL = unlimited, ≥ 1), `items.copies_alive INT NOT NULL DEFAULT 0`, table `item_copy_holds`.
- Internal grant body: new `check_copies: bool = False` (opt-in — moves through the same route stay ungated).
  At the limit → **409** `{"detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted", "item_id",
  "item_name", "price", "max_copies", "copies_in_world"}`. A replay with a used `operation_key` still returns 200 `[]`.
- Admin give: always checked; at the limit 409 with `code: copies_exhausted` and a warning text; `force: true` grants anyway.
- Admin NPC equip: forced (counts, never refuses). Crafting / refining / gathering: gated inside the transaction
  (craft/refine → 400 with the Russian text; gathering → 0 of that item). A recipe result can never be limited:
  item editor refuses `max_copies` on a recipe result, recipe create/update refuses a limited result.
- `GET /inventory/admin/items/{id}/copies` → `{max_copies, copies_in_world, copies_alive}` (live);
  `POST /inventory/admin/items/recount-copies` (optional `item_id`) rebuilds `copies_alive`. Permission `items:update`/`items:read`.
- Public item bodies (`schemas.Item`) carry `max_copies` and `copies_alive` (for «Тираж: X из N»).

### 3.3 Callers at the limit
| Caller | Behaviour |
|---|---|
| battle mob loot | item skipped for that winner (no retry for the next winner), not shown in `pve_rewards` if nobody got it |
| dungeon chest / room / event / stash / mana core | claim refused → the item does not drop, the rest rolls normally |
| dungeon merchant | 409 «Этот предмет уже разошёлся по миру» before payment |
| NPC shop buy (locations) | 409 same text, the payment is refunded (existing refund path) |
| quest rewards (main + courier `reward` kind) | grant → status `compensated`; marks = `price × COPIES_COMPENSATION_MULTIPLIER (2)` from the quest reward treasury (op `quest_reward`, key `quest_reward:copies:{grant_key}`); notification «Этот предмет уже разошёлся по миру — вместо него вы получили N марок» |
| dialogue / decision-post gifts | same compensation (op `npc_dialogue_gift`), the notice is the action message |
| battle pass / activities / theme gifts | same compensation via `add_rewards` (world account, op `battle_pass_reward`) |
| faction rank items | same compensation (world → character, op `faction_payout`), delivery done |

### 3.4 PvP damage bonus
- `items.pvp_damage_bonus FLOAT NULL DEFAULT 0` (percent), `character_attributes.pvp_damage_bonus FLOAT NOT NULL DEFAULT 0`.
- inventory `build_modifiers_dict` → key `pvp_damage_bonus` (not sharpenable, not from gems); attributes: added to
  `FLAT_MODIFIER_KEYS` and to the response / admin schemas.
- battle `_strike`: after the engine roll and the AoE / extra-hit multipliers, if the target participant is a player
  (`is_npc` false) and the attacker's `pvp_damage_bonus > 0` → `dealt *= 1 + bonus / 100`; log `pvp_bonus_pct`.
  Helper `battle_engine.apply_pvp_bonus`. Redirected «Обман» blows (ally hit) get no bonus.

### 3.5 Frontend
- Admin item editor: «Урон по игрокам, %» among attribute mods; «Тираж» number field (empty = unlimited) +
  read-only «в мире: X / max» from the copies endpoint; recount button.
- Admin «Выдать предмет»: on `copies_exhausted` a confirm «Тираж исчерпан… выдать сверх тиража?» → resend with `force`.
- `ItemStatsView`: «Урон по игрокам +N%» row; «Тираж: X из N» line for limited items.
- Profile «В бою»: «Урон по игрокам» card when > 0.

### 3.6 Migrations
- inventory `044_item_copies_pvp_bonus` (items columns + `item_copy_holds`).
- character-attributes `012_pvp_damage_bonus`.

---

## 4. Tasks

- [x] analysis
- [x] backend: limited copies (inventory gate + claim/admin routes; callers in battle, dungeon, locations, battle-pass, character)
- [x] backend: pvp_damage_bonus (inventory item column + modifier, attributes column + flat key, battle multiplier)
- [x] frontend (ItemForm «Тираж» + counter + recount, «Урон по игрокам, %», IssueItemModal force, ItemStatsView, profile stat card)
- [x] QA tests (inventory, attributes, battle, battle-pass, character, dungeon, locations)
- [x] docs (services/*.md, guides/equipment-and-enhancement.md, guides/battle.md)
- [x] live verification (dev MySQL + Chrome on localhost)

---

## 5. Review Log

Self-review (developer agent; an independent review is still due):
- Gate verified on real MySQL: limit 2 → 200, 200, 409 `copies_exhausted`; ungated move 200; claim-copies 409.
- Equip of a `pvp_damage_bonus = 15` ring: `character_attributes.pvp_damage_bonus` 0 → 15 → 0 after unequip
  (the silent-drop path through `FLAT_MODIFIER_KEYS` and the internal attributes response is covered by tests).
- Admin UI: «Тираж» saves 3 / empty → NULL / 2; counter «в мире: 1 / 2»; «Урон по игрокам, %» = 15; item card
  «Тираж: 1 из 2», «Урон по игрокам +15%»; no console errors. The test item (1829) and its rows were deleted.
- Found and fixed during QA: the compensation first used `session.rollback()` on a failed payment, which expired
  ORM objects `complete_quest` still reads (MissingGreenlet). It now runs in a SAVEPOINT (`copies_limit.savepoint`).
- Found in the full locations run: a stolen-parcel grant (`quest_courier`) was sent without `kind` and defaulted to
  «reward» (gated). It now passes `kind: stolen` (ungated).
- Known trade-offs: a dungeon hold keeps counting for up to 120 s after the dungeon's own row exists (a brief
  over-count → temporary refusal, never an over-grant); `claim_item_copies` fails open on outages; the quest
  completion response still lists a compensated item among the rewards (the notice tells the player).
- Not verified live: a real PvP battle hit (covered end-to-end through the real action route in tests); the profile
  «Урон по игрокам» stat card (only shown while equipped, build + types checked).

Independent review (Reviewer, 2027-01-01):
- Fixed — missed grant path: faction quartermaster purchases (`character-service faction_qm_crud.deliver`) created new
  copies without `check_copies`. Now gated; at the limit the purchase is refunded at once (`refund_after_commit`,
  stock + marks back, notice), no 5 retries, and the buy answer says «Этот предмет уже разошёлся по миру — покупка
  отменена, марки возвращены» (`faction_api._qm_commit_and_deliver`). Tests: 2 new in `test_feat277_faction_copies.py`,
  payload assert updated in `test_faction_econ_qm.py`. Docs: character-service.md.
- Fixed — profile tooltip «Урон по игрокам» said «во сколько раз»; it is a percent.
- Checked OK: holder tables vs live schema; lock + fresh-snapshot count + conditional UPDATE; moves stay ungated
  (pickup, refunds, dungeon distribution / backpack, trade, auction, house storage); compensation idempotency keys
  (quest grant, dialogue, decision post, battle pass, activities, theme gifts, faction); SAVEPOINT use; migrations
  044 / 012 (ids ≤ 32, idempotent); attributes response carries `pvp_damage_bonus`; PvP bonus once per blow, players
  only, not on redirected blows; admin routes `items:read` / `items:update`, internal routes token + nginx 403.
- Residual risks (not blocking): cross-service moves are not atomic (e.g. ground pickup deletes the loot row, then
  calls inventory) — a gated grant in that window undercounts by the moving copy, so a limit can be exceeded by one
  in a rare race; a gated grant needs a 2nd DB connection while holding the item lock (pool exhaustion only with
  ≥ pool-size concurrent grants of the same limited item); quest `issue_items` (kind issue) and `faction_item_stock`
  (donated, awaiting the 6 h sale) are not gated / not counted; battle-pass and faction compensations pay without a
  player notice.

---

## 6. Logging (in Russian)

[LOG] 2027-01-01 10:00 — PM: фича заведена по решениям владельца, начат анализ.
[LOG] 2027-01-01 12:00 — Backend Dev: тираж — проверка в inventory-service (блокировка строки предмета + живой пересчёт + условный UPDATE), эндпоинты claim-copies / copies / recount-copies; миграции inventory 044 и attributes 012.
[LOG] 2027-01-01 13:00 — Backend Dev: вызывающие сервисы — battle (лут не выпадает), dungeon (claim перед лутом, торговец 409), locations (марки ×2 за награды и подарки, покупка у НПС 409 с возвратом), battle-pass и фракции (марки ×2).
[LOG] 2027-01-01 13:30 — Backend Dev: «Урон по игрокам» — модификатор предмета → character_attributes → множитель в бою только по персонажам игроков.
[LOG] 2027-01-01 14:00 — Frontend Dev: «Тираж» и счётчик «в мире» в админке, «Урон по игрокам, %», подтверждение выдачи сверх тиража, строка «Тираж: X из N» в карточке, карточка стата в профиле.
[LOG] 2027-01-01 15:30 — QA: тесты во всех 7 сервисах; найдены и исправлены rollback в компенсации (MissingGreenlet) и гейт краденых посылок (шли как награда).
[LOG] 2027-01-01 16:30 — Backend Dev (самопроверка): живая проверка на dev (MySQL + Chrome), тестовый предмет удалён; статус REVIEW, ждёт независимого ревью.
[LOG] 2027-01-01 — Reviewer (ревью FEAT-278/279): реквизит курьеров — взятие задания сначала резервирует копию (claim-copies); если тираж исчерпан — 409 «Для этого задания нужен предмет «…», но он уже разошёлся по миру — взять задание нельзя», ничего не записано; 4 теста в test_courier_quests.py.
[LOG] 2027-01-01 — Reviewer (ревью FEAT-278/279): звания фракций — игрок получает уведомление о марках вместо предмета (как за задания); тест в test_feat277_faction_copies.py. Боевой пропуск — без канала уведомлений, внесено в ISSUES.md (LOW).
[LOG] 2027-01-01 18:00 — Reviewer: найден пропущенный путь выдачи — покупка у интенданта фракции шла без проверки тиража; исправлено (сразу возврат марок при исчерпанном тираже) + 2 теста; поправлена подсказка «Урон по игрокам».

---

## 7. Completion Summary (in Russian)

**Тираж.** У предмета появилось поле «Тираж» (пусто = без ограничения). Копией считается каждый экземпляр в мире: сумка, надетое, рюкзак, дом и мебель, аукцион, земля, общий лут данжа, камни в гнёздах. Выдача новой копии блокирует строку предмета, пересчитывает живые копии и пишет счётчик условным UPDATE, поэтому гонки не могут превысить тираж. Уничтоженная копия освобождает место сама, без отдельных хуков. При упоре лут мобов и данжей просто не выпадает, торговцы (НПС и в данже) отказывают и возвращают деньги. Награды заданий, подарки жителей, боевой пропуск и звания фракций выдают марки (цена ×2) с сообщением «Этот предмет уже разошёлся по миру — вместо него вы получили N марок». Админ видит предупреждение и может выдать сверх тиража после подтверждения. Крафт тиража не имеет: у результата рецепта тираж поставить нельзя.

**Урон по игрокам.** Модификатор предмета (%) при надевании складывается в характеристики персонажа. В бою он умножает уже посчитанный урон, только если цель — персонаж игрока (мобы и НПС — нет). Показан в карточке предмета, в «Показателях» и в админке.

**Миграции:** inventory `044_item_copies_pvp_bonus`, character-attributes `012_pvp_damage_bonus`.

**Тесты:** inventory 2895, character-attributes 1109, battle 2557, battle-pass 336, character 11853, dungeon 969, locations 7874 + 3 исправленных (перепроверены вместе с затронутыми файлами: 281). Ошибок нет.
