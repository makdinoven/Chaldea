# FEAT-229: Курьерские задания

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Курьерские задания: при взятии задания игроку **выдаются настоящие предметы** (посылка, письмо, груз), которые
нужно куда-то доставить. Суть — моральный выбор: доставить посылку или присвоить/продать её и принять наказание.

### Бизнес-правила (решения владельца, окончательные)
1. У задания может быть список **«Выдаётся при взятии»**: предметы с количеством, кладутся в сумку через
   inventory-service, ровно один раз (идемпотентные ключи, по образцу журнала `quest_item_takes`).
2. **Выданное не отбирается** ни при каком провале: время вышло, отказ, условие провала, администратор. Отказ от
   задания = кража.
3. **Штраф за провал** (поля задания):
   - репутация: положительное число, вычитается в крае квестодателя / доски (как начисляется репутация за задание);
   - тень (дурная слава): через internal-эндпоинт FEAT-228 со своим ключом `infamy:questfail:cq:{id}`.
   - Штраф только за «штрафные» причины провала (`PENALISING_REASONS`: время, условие, диалог, администратор, отказ);
     никогда за «вас опередили» / «цель уничтожена» / «вышел из отряда» / «отряд распался». Ровно один раз на
     проваленную запись — и при фоновом проходе, и для игроков не в сети.
   - Игрок видит штраф заранее: «При провале: −N репутации, тень +M» в карточке задания, в уведомлении о провале
     и в списке «Проваленные».
4. **Анти-фарм.** Если задание выдаёт предметы — обязателен откат:
   - ежедневное / еженедельное / повторяемое: откат после провала ≥ 1440 минут или провал навсегда;
   - обычное (разовое): провал навсегда.
5. **Краденые посылки.** Провал по штрафной причине → выданные предметы, которые ещё лежат в сумке, становятся
   краденым товаром (механика FEAT-211/216): продать можно только скупщику.
6. **Редактор задания (админка):** «Выдаётся при взятии», «Штраф за провал», краденая версия предмета,
   предупреждения о нарушении анти-фарм правил.
7. **Игроку:** в карточке «Вам выдадут: …», строка штрафа, при взятии всплывающее «Получено: …».

### UX / Пользовательский сценарий
1. Админ создаёт задание «Доставить посылку» с целью «Доставить предмет» НПС-получателю, в «Выдаётся при взятии»
   ставит «Посылка ×1» (краденая версия — «Ящик утвари (краденое)»), лимит 60 мин, «провал навсегда», штраф 50
   репутации и тень +30.
2. Игрок видит в карточке: «Вам выдадут: Посылка ×1», «При провале: −50 репутации, тень +30».
3. Берёт задание — «Получено: Посылка ×1», посылка в сумке.
4. Доставляет — обычная награда. Не успел / отказался — штраф, посылка в сумке превращается в краденую.

### Edge Cases
- inventory-service недоступен при взятии → задание взято, выдача остаётся в баннере «Награды не выданы» журнала
  (повтор выдачи тем же ключом).
- Игрок продал/выбросил посылку до провала → превращать нечего, штраф всё равно.
- Групповое и мировое задание не могут выдавать предметы (см. §3).

### Вопросы к пользователю (если есть)
- [x] Групповые задания → решение: выдача предметов запрещена для групповых и мировых заданий (§3 D2).
- [x] Галочка «Краденое» в редакторе предметов → да: `is_stolen` + `bale_group` (группа для скупщика) правятся в
  inventory-service, выбор краденой версии в редакторе задания идёт по настоящему флагу.
- [x] Эхо штрафа репутации в соседние края (FEAT-197) → оставить как есть.
- [x] «Получено: …» при прямой выдаче ГМом → добавлено в пуш.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | columns, migration 074, accept-time issue, failure consequences, card / journal / failed fields, admin validation | `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_failure.py`, `app/quest_notify.py`, `app/quest_courier.py` (new), `app/alembic/versions/074_courier_quests.py` |
| frontend | admin editor section, offer card / NPC modal / journal / failed list lines, accept toasts | `AdminNpcsPage/QuestEditor.tsx`, `pages/LocationPage/{QuestOfferCard,NpcQuestsModal}.tsx`, `ProfilePage/QuestsTab/{QuestDetail,QuestFailedList}.tsx`, accept callers, `types/quests.ts` |
| character-service | none (reuses `POST /characters/internal/reputation/apply` and `/internal/infamy/apply`) | — |
| inventory-service | none (reuses internal give / take with `operation_key`) | — |

### Existing patterns found
- **Item ledgers.** `quest_reward_grants` (FEAT-218 R13): one row per item delivery, `grant_key` CHAR(36) UNIQUE →
  inventory `operation_key = "quest_reward:grant:{grant_key}"` (exactly once), statuses pending / granted / failed /
  failed_permanent, retried from the journal banner (`GET /quests/rewards/pending`, `POST /quests/rewards/retry`).
  `quest_item_takes` (FEAT-223 D7): take ledger with a committed `taking` row before the HTTP take, keys
  `quest_item_take:{op}` / `quest_item_refund:{op}`.
- **Failure claim** `quest_failure.fail_rows` — `UPDATE ... WHERE status='active'`, rowcount = single winner; every
  path (lazy refresh, sweep, dialogue, admin, abandon, party sync, world) goes through it. After-commit
  `quest_notify.notify_failures` is called by every path **except abandon** (the route answers itself).
- **Abandon** fails (reason `abandoned`, penalising) only when `crud.quest_has_fail_rules` (limit / cooldown / final /
  fail conditions); otherwise it is a plain `abandoned` row.
- **Quest reputation** `main._apply_quest_reputation` → `POST /characters/internal/reputation/apply`
  `{action: quest_complete, delta, idempotency_key}`; region = `reputation_read.quest_reward_region` (giver NPC /
  board / item-place anchor, else the character's location). `delta` accepts −2000..2000; idempotent per
  `(event_key, region)`.
- **Infamy** `POST /characters/internal/infamy/apply` (FEAT-228) `{character_id, points 1..1000, idempotency_key,
  ref_id}`; renown_log UNIQUE event_key.
- **Stolen goods (FEAT-211 / FEAT-216).** Item-level flag `items.is_stolen` + `items.bale_group` (inventory migration
  037, set only by migrations — read-only in the item API; 12 seeded «… (краденое)» bales, ids 1177–1188 locally, e.g. 1179
  «Связка древесины (краденое)»). Stacks are keyed by `item_id`, so there is **no per-stack stolen flag**. Fence
  (`crud.fence_quotes`): buys only `is_stolen = 1` items whose `bale_group` is a goods group it accepts; ordinary
  merchants and the auction refuse stolen items. **Confiscation** today exists only for caravans (customs / patrol,
  character-service `customs_crud`); nothing confiscates stolen items from a player's bag.
- Quest types: `standard`, `daily`, `weekly`, `repeatable`.

### Cross-Service Dependencies
```
locations-service ──HTTP──> inventory-service POST /inventory/internal/characters/{id}/items        (issue, stolen give)
locations-service ──HTTP──> inventory-service POST /inventory/internal/characters/{id}/items/take   (stolen take)
locations-service ──HTTP──> character-service POST /characters/internal/reputation/apply            (penalty)
locations-service ──HTTP──> character-service POST /characters/internal/infamy/apply                (penalty)
```
No contract changes on the callee side.

### Risks
- Tests asserting exact card / journal / failed dicts and the single alembic head (073) must be updated.
- `fail_rows` gains one extra SELECT on `quests` for penalising failures.

---

## 3. Architecture Decision (filled by Architect — in English)

### Decisions
| # | Topic | Decision |
|---|-------|----------|
| D1 | Issued items storage | `quests.issue_items` JSON `[{item_id, quantity 1..999, stolen_item_id|null}]`, ≤ 10 lines, distinct `item_id` (same style as `reward_items`). |
| D2 | Party / world quests | **Issued items are forbidden** for party quests (422 «Групповое задание не может выдавать предметы при взятии») and world quests (422 «Мировое задание …»). Reason: `party_left` / `party_disbanded` / `world_closed` / `target_gone` are non-penalising by owner decision, so a leader leaving the party (or someone else closing a world quest) would keep the parcel with no penalty — a free item. Penalty fields **are** allowed on party quests: every participant whose own row fails for a penalising reason (e.g. the run's timeout) pays it. |
| D3 | Issue ledger | Reuse `quest_reward_grants` with new column `kind` (`reward` default \| `issue` \| `stolen`). At accept, in the SAME transaction as the `character_quests` row: one `issue` row per line, `grant_key = "issue:{cq_id}:{item_id}"` (deterministic, UNIQUE) → inventory key `quest_reward:grant:issue:{cq}:{item}` = exactly once. Delivered right after the commit; a failed delivery stays in the journal banner «Награды не выданы» (existing retry button, same key). |
| D4 | Anti-farm (422, create + update, as the quest will end up) | Issued items present → `standard`: `fail_is_final` required («Разовое задание с выдачей предметов должно проваливаться навсегда»); `daily` / `weekly` / `repeatable`: `fail_is_final` or `retry_cooldown_minutes ≥ 1440` («… откат после провала не меньше 1440 минут (сутки) или провал навсегда»). The admin editor shows the same rules live as warnings before saving. |
| D5 | Abandon = failure | `quest_has_fail_rules` also returns true for a quest with issued items or a failure penalty, so «Отказаться» always fails it (reason `abandoned`, penalising). |
| D6 | Penalty fields | `quests.fail_reputation_penalty` INT NULL (0..1000, positive, subtracted), `quests.fail_shadow_penalty` INT NULL (0..1000). NULL / 0 = none. |
| D7 | Exactly once | Inside the fail claim (`fail_rows`, same transaction, only for the rows THIS call failed and only for `PENALISING_REASONS`): when the quest has a penalty or a stolen mapping, `character_quests.fail_penalty_state = 'pending'` + `fail_penalty` JSON snapshot `{reputation, shadow, stolen: [{item_id, stolen_item_id}]}` (`WHERE fail_penalty_state IS NULL`). After the commit `quest_courier.settle` applies it: reputation key `questfail:cq:{id}` (action `quest_complete`, negative delta, reason «Провал задания «X»»), infamy key `infamy:questfail:cq:{id}`, stolen conversion — all idempotent; the row becomes `done` when every step finished (4xx answers are final, network / 5xx keep it `pending`). Settle runs from `notify_failures` (every path), from the abandon route, and as its own sweep step (rows still `pending`, oldest first, ≤ 200) — so offline players and lost calls are covered. |
| D8 | Region of the penalty | `reputation_read.quest_reward_region` — the same place the quest's reputation reward goes (giver NPC / board / item-place anchor, else the character's location), resolved at settle time. |
| D9 | Stolen parcels | Separate stolen item ids (the only model that exists: `items.is_stolen` is item-level). Each issued line may name `stolen_item_id` = «краденая версия»; it must exist, be `is_stolen = 1` and differ from the item (422). On settle, per mapped line: `qty = min(granted issued qty, bag qty)`; a `stolen` grant row (`grant_key "stolen:{cq}:{item}"`, status `taking`, `source_item_id`) is committed first, then the bag take with key `quest_stolen_take:{cq}:{item}` (exactly once; 409 shortage → `not_taken`, nothing to convert), then status `pending` and the stolen item is delivered through the grant ledger (journal retry if inventory fails). An issue row never delivered by the time of the failure is switched to the stolen item before delivery. The stolen version is sold only to a fence (if its `bale_group` is accepted) and refused by merchants / auction — exactly like caravan bales. **Confiscation** of stolen goods from a player's bag does not exist in the game today (customs / patrols confiscate caravans only), so the parcel is «confiscatable» only in the sense that any future bag confiscation of `is_stolen` items will cover it. A line without a mapping stays an ordinary item (editor warning). |
| D10 | Items the player already had | Conversion takes at most the issued quantity of that item id from the bag; if the player held the same item before, it cannot be told apart — documented, accepted (admins should issue dedicated parcel items). |

### API Contracts (locations-service; all additive)
- Admin `POST/PUT /locations/admin/quests…`: `issue_items: [{item_id ≥1, quantity 1..999, stolen_item_id ≥1|null}] | null`
  (≤ 10), `fail_reputation_penalty: 0..1000 | null`, `fail_shadow_penalty: 0..1000 | null`. `QuestRead` echoes them
  (`issue_items` enriched with `item_name`, `stolen_item_name`); warnings «Выдаёт предметы без краденой версии …».
- Player cards (`QuestAvailableRead` — NPC list, boards, notes, discoveries, GM offers):
  `issued_items: [{item_id, item_name, item_image, quantity}]`, `issued_become_stolen: bool`,
  `fail_reputation_penalty: int = 0`, `fail_shadow_penalty: int = 0`.
- Journal `ActiveQuestRead`: same four fields.
- Failed list `FailedQuestRead`: `penalty_reputation: int = 0`, `penalty_shadow: int = 0` (from the snapshot of THIS
  failure — 0 for non-penalising ones), `stolen_items: [{item_id, item_name, quantity}]`.
- Accept responses (`/quests/{id}/accept`, item take, discovery take, offer accept): + `issued_items`
  `[{item_id, item_name, quantity}]` (delivered now) and `issued_pending: bool`.
- Notification «Задание «X» провалено: … Штраф: −N репутации, тень +M.» (+ « Посылка стала краденой.» when mapped).

### Security
- Admin endpoints unchanged (admin dependency); Pydantic bounds; item existence / stolen flag checked with
  parameterised SQL; internal calls carry `X-Internal-Token`; players never see other characters' data.

### DB Changes (`074_courier_quests`, revises `073_quest_shadow`)
```sql
ALTER TABLE quests ADD COLUMN issue_items JSON NULL,
                   ADD COLUMN fail_reputation_penalty INT NULL,
                   ADD COLUMN fail_shadow_penalty INT NULL;
ALTER TABLE character_quests ADD COLUMN fail_penalty_state VARCHAR(10) NULL, ADD COLUMN fail_penalty JSON NULL;
CREATE INDEX ix_cq_fail_penalty_state ON character_quests (fail_penalty_state);
ALTER TABLE quest_reward_grants ADD COLUMN kind VARCHAR(10) NOT NULL DEFAULT 'reward',
                                ADD COLUMN source_item_id INT NULL;
```
No FKs (no new FK indexes needed), no ENUM. Each step checks the schema first (re-runnable). Rollback: drop the
index and the columns (pre-beta: data loss accepted).

### Data Flow
```
accept ─► crud.accept_quest (row + issue grants, one commit) ─► deliver issue grants (inventory give, key per row)
fail (any path) ─► fail_rows claim (+ penalty snapshot, state pending) ─► commit ─► notify_failures
   └─► quest_courier.settle: reputation −N (questfail:cq) · infamy +M (infamy:questfail:cq) ·
       stolen: take parcel (quest_stolen_take) → give stolen version (grant ledger) ─► state done
sweep ─► step «fail consequences»: pending rows → settle (offline players / lost calls)
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Migration 074, models, schemas, admin validation | Backend Developer | DONE | see §2 | — | single head 074, re-runnable |
| 2 | Issue on accept, failure claim + settle, sweep step, player fields | Backend Developer | DONE | see §2 | 1 | exactly once, no takeback |
| 3 | Admin editor + player UI | Frontend Developer | DONE | see §2 | 2 | tsc + build, 360 px |
| 4 | Tests | QA Test | DONE | `tests/test_courier_quests.py` | 1, 2 | pass in container |
| 5 | Live check | Reviewer | DONE | — | 1–4 | localhost flow |
| 6 | Follow-up: «Краденое» in the item editor (inventory-service admin read/list/update + `?is_stolen` filter), courier picker on the real flag, «Получено» in the GM direct-assignment push | Backend + Frontend Developer | DONE | inventory `main.py`/`schemas.py`/`models.py`, `ItemForm.tsx`, `QuestCourierSection.tsx`, `quest_assign.py`, `quest_notify.py` | 1–4 | tests + live check |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-14
**Result:** PASS

Focus points checked in code:
- **Issue at accept** — `issue` grant rows are written in the same commit as the `character_quests` row (`grant_key issue:{cq}:{item}`, UNIQUE). Delivery goes through inventory `POST /inventory/internal/characters/{id}/items` with `operation_key quest_reward:grant:{grant_key}` (receipt PK → a replay adds nothing). Every accept path (`_accept_and_notify`: NPC accept, item take, discovery, offers, GM assign; `_action_give_quest` dialogue) delivers after the commit. Failures stay in the journal banner and are retried with the same key.
- **Penalty exactly once** — claimed inside `fail_rows` only for the rows that call won and only for `PENALISING_REASONS` (`UPDATE ... WHERE fail_penalty_state IS NULL`). It is settled from `notify_failures` (every path except abandon), from the abandon route, and by the sweep step. Reputation uses key `questfail:cq:{id}` and infamy uses `infamy:questfail:cq:{id}`, so retries reuse the same keys. Party_left, party_disbanded, sniped and target_gone cost nothing.
- **Stolen conversion** — the `stolen` row is committed as `taking` before the bag take. The take is all-or-nothing and its key `quest_stolen_take:{cq}:{item}` makes a repeat a replay that returns 200, so a crash between the take and the grant ends with the row still `taking`. The sweep then replays the take and delivers through the grant ledger. Nothing is lost or duplicated. Quantity = min(granted issued, bag). A shortage on the take becomes `not_taken`.
- **Anti-farm and party/world block** — `validate_courier` enforces the rules on create and on update as the quest will end up (422 in Russian). Region = `quest_reward_region` (giver / board / anchor).
- **Migration 074** — 18-char id, single head (`alembic heads` → 074_courier_quests), each step checks the schema first, no FKs, the index is created and dropped in downgrade. Pydantic v1 syntax throughout.
- **Inventory admin change** — the new fields are optional (`None` = unchanged), the group list mirrors `econ_core.GOODS_GROUPS` exactly, and services that read `items` directly (fence, customs, caravan raids) are unaffected. Their tests pass.
- **Frontend** — Tailwind only, TS, no `React.FC`, design-system classes, every request shows its error, no overflow at 360px.

Non-blocking findings added to `docs/ISSUES.md` (LOW):
1. `convert_to_stolen` swaps an undelivered `issue` row to the stolen item under the same key. If an earlier delivery actually succeeded but its response was lost, the replay marks the stolen row granted while the plain parcel stays in the bag. The penalty still applies, nothing is duplicated, and it is rare.
2. Caravan raids pick `is_stolen=1 AND bale_group=g ORDER BY id LIMIT 1`. With the new «Краденое» checkbox, marking an old item (id < 1177) as stolen would change raid loot.

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS (0 errors, frontend container)
- [x] `vite build` — PASS (outDir /tmp/review-build)
- [x] `py_compile` — PASS (locations: crud, main, models, schemas, quest_courier, quest_failure, quest_notify, quest_assign, 074; inventory: main, schemas, models)
- [x] `pytest` — PASS: locations `test_courier_quests` + `test_quest_shadow` + `test_quest_assign_qa` + `test_customs_posts` + `test_pirate_havens` = 298 passed; `test_caravan_gate_fence` 148 passed; inventory `test_item_stolen_admin` + `test_stolen_bales` + `test_item_admin_ready` = 102 passed; character-service customs/fence/raids (9 files) = 328 passed
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- Admin `/admin/npcs?npc=33&tab=quests`: the «Курьерское задание» section shows the line, the stolen version and the penalty. Unchecking «Провал окончательный» shows the anti-farm warning live (not saved).
- Admin API: non-final standard → 422 «Разовое задание…». A non-stolen «краденая версия» → 422. A valid create → 200 (quest 990056).
- `/admin/items` item 1182: «Краденое» checkbox checked, group «Магические материалы».
- GM direct assign to character 761: «Эссенция огня ×3» in the bag (grant `issue:990077:13` granted). Journal shows «Выдано» and «При провале: −7 репутации, тень +4; выданное станет краденым».
- Abandon → «Задание провалено (вы отказались). Штраф: −7 репутации, тень +4. Выданное стало краденым.» Item 13 −3, item 1182 +3. Region 9 reputation 35→28 (plus FEAT-197 echoes). Infamy 15→19. State `done`.
- Forced re-settle of the same row (state reset to pending): no change (one reputation event, one infamy event, bag unchanged).
- «Проваленные» at 360px: penalty and «Стало краденым» lines, no horizontal scroll, no console errors.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-14 — PM: фича создана по решениям владельца (курьерские задания: выдача при взятии, штраф за провал, анти-фарм, краденые посылки)
[LOG] 2026-12-14 — Analyst: выдача — через журнал quest_reward_grants (kind), провал — единый захват fail_rows; краденое — только отдельные предметы items.is_stolen (флага на стаке нет), конфискации из сумки в игре нет
[LOG] 2026-12-14 — Architect: групповые и мировые задания не могут выдавать предметы; штраф снимается один раз через снимок в строке провала + settle (уведомление, отказ, фоновый проход)
[LOG] 2026-12-14 — Backend Dev: миграция 074, quest_courier.py, выдача при взятии, захват штрафа в fail_rows, шаг фоновой проверки, поля карточек/журнала/проваленных; старые тесты переведены на голову 074
[LOG] 2026-12-14 — QA: test_courier_quests.py — 58 тестов, все зелёные
[LOG] 2026-12-14 — Frontend Dev: раздел «Курьерское задание» в редакторе (выдача, краденая версия, штраф, живые предупреждения анти-фарма), строки «Вам выдадут / При провале» в карточках и журнале, тост «Получено: …», штраф и краденое в «Проваленных»; tsc и сборка — чисто
[LOG] 2026-12-14 — Backend Dev: полный прогон locations-service: 6 падений (эталонные словари без новых полей + QuestRead.from_orm с issue_items=NULL — исправлено валидатором), после правки перепрогон затронутых файлов — 431 passed
[LOG] 2026-12-14 — Backend Dev: живая проверка на localhost: задание создано в админке, при взятии выдано «Эссенция огня ×2» (тост «Получено»), по таймауту репутация −20 (один раз, плюс эхо в соседние края), тень +15, эссенции стали «Ящик магических материалов (краденое) ×2», уведомление со штрафом; второе задание доставлено — награды выданы; 360 px — без горизонтальной прокрутки
[LOG] 2026-12-14 — Backend Dev: доработки — галочка «Краденое» + группа товаров в редакторе предметов (inventory-service: чтение/список/правка, фильтр ?is_stolen), выбор краденой версии по настоящему флагу, «Получено: …» в пуше прямой выдачи ГМом; старые тесты контракта «флаг только для чтения» переписаны
[LOG] 2026-12-14 — QA: locations-service полностью — 5268 passed, 9 skipped; inventory-service полностью — 2736 passed, 1 skipped; tsc и сборка — чисто; живая проверка галочки на localhost пройдена. Статус → REVIEW
[LOG] 2026-12-14 — Reviewer: начал проверку
[LOG] 2026-12-14 — Reviewer: тесты (locations 298+148, inventory 102, character 328), tsc и сборка — чисто; живая проверка: выдача при взятии, отказ → штраф один раз и краденая посылка, повторный settle ничего не меняет
[LOG] 2026-12-14 — Reviewer: обнаружены 2 мелкие проблемы (потерянный ответ выдачи, выбор тюка в налётах), добавлены в ISSUES.md (LOW)
[LOG] 2026-12-14 — Reviewer: проверка завершена, результат PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

**Сделано:** курьерские задания.
- При взятии задания в сумку кладутся настоящие предметы. Выдача идёт ровно один раз: по ключу на строку журнала выдачи, а если не дошла — остаётся в баннере «Награды не выданы».
- Выданное не отбирается. Отказ от такого задания считается провалом.
- Штраф за провал (−репутация в крае квестодателя/доски и +тень) снимается один раз и только за «штрафные» причины. Работает через уведомление, отказ и фоновую проверку, в том числе для игроков не в сети.
- После штрафного провала посылка, которая ещё лежит в сумке, превращается в свою краденую версию. Продать её можно только скупщику.
- Анти-фарм: разовое задание с выдачей предметов проваливается навсегда, повторяемые — откат не меньше суток или навсегда. Групповым и мировым заданиям выдача запрещена.
- Админка: раздел «Курьерское задание» с живыми предупреждениями; галочка «Краденое» и группа товаров в редакторе предметов.
- Игрок видит «Вам выдадут», «При провале» в карточке и журнале, всплывающее «Получено: …», а в «Проваленных» — штраф и что стало краденым.

**Проверено:** тесты (locations 298 + 148, inventory 102, character 328), tsc и сборка, живая проверка на localhost: взятие, отказ, штраф, краденое, повторный проход без двойного штрафа, 360 px.

**Осталось (LOW, в ISSUES.md):** при редком потерянном ответе на выдачу посылка может не стать краденой. Налёты на караваны берут краденый тюк с наименьшим id, поэтому нельзя помечать краденым старый предмет той же группы.

Миграция locations 074 применится при старте контейнера.
