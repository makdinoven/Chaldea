# FEAT-231: Квесты краёв — карта квестов края, «Требует внимания», оповещения админам

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-231-slug.md` → `DONE-FEAT-231-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Идёт наполнение страны Орос (пилотный край Хопфенау): мировые сюжетные квесты, рутина досок и жителей (пулы),
курьерские поручения, уникальные мобы. Админу/ГМу нужен один экран «что происходит с квестами этого края»:
какие задания здесь есть, кто их держит и сдаёт, какие мировые события уже закрыты и кем, и — главное — что
сломалось или требует продолжения. Плюс оповещения на сайте, когда в мире закрылось мировое событие или погиб
уникальный моб. Граф сюжета (часть 2) — НЕ нужен.

### Бизнес-правила (решения владельца, финальные)
1. **Карта квестов края.** Выбор страны → края; все квесты края одной таблицей, группами: мировые (сюжет), разовые
   личные, рутина (ежедневные / еженедельные / повторяемые, с пулом или без), курьерские, ивенты / выключенные.
   Квест принадлежит краю по своему «якорю» (правило — §3.1); без якоря — «Без края».
2. По каждому квесту: источник и локация; состояние (открыт / закрыт для мира / ждёт условий взятия / выключен /
   исчез — мёртвая уникальная цель); держат сейчас, выполнено, провалено, последнее выполнение; у закрытых мировых —
   победитель, концовка, когда; пул — сегодня в подборке или нет, «всегда на доске». Фильтры: группа, состояние,
   «закрыто за 7 дней», поиск по названию. Строка открывает существующий редактор квеста.
3. **«Требует внимания»** — считается автоматически по краю и по всем краям: 🔴 закрытый мировой квест без продолжения;
   🟠 недостижимая ветка (концовка, которой уже не будет; условие «жив уникальный моб», который мёртв); 🟠 квест, который
   нельзя взять или выполнить (НПС нет / мёртв, предмета нет, доски нет, моба-цели нигде нет, у получателя доставки нет
   диалога, НПС сдачи нет); 🟡 пул N ≥ M, скупщик без денег / выключен в крае с курьерскими «краденое», минус в казне
   края. У пункта — «Принято» / «В работе» + заметка; пункт возвращается, если изменился сам факт (новое закрытие).
   Счётчик на плитке админки.
4. **Оповещения админам и модераторам** на сайте: закрылось мировое событие (сдача победителем или «дело сделано
   другими»; сброс админом — НЕ оповещает) и погиб уникальный моб. Одно оповещение на событие. Текст вида
   «Хопфенау: закрыто «Слово стражи» (Ж2), победитель — X. Продолжения нет» / «Хопфенау: убит уникальный
   «Тролль-матриарх»». Ссылка — на страницу квестов края. Шов на будущее: получатели «ГМы края» (привязки не делаем).
5. Дёшево и полезно (сделано): заметка админа к квесту; простая статистика баланса — доля провалов и среднее время
   выполнения.

### UX / Пользовательский сценарий
1. Админ открывает «Квесты краёв» (плитка с красным счётчиком новых пунктов «Требует внимания»).
2. Слева/сверху — выбор страны и края (у края — число квестов и новых пунктов), «Все края», «Без края».
3. Вкладка «Квесты»: группы с таблицей; фильтры; клик «Открыть» — редактор квеста в окне.
4. Вкладка «Требует внимания»: список пунктов с цветом, текстом, ссылкой на квест; «Принято» / «В работе» / заметка.
5. Когда игрок закрывает мировое событие — у всех админов/модераторов колокольчик со ссылкой на край.

### Edge Cases
- Квест без якоря (личный квест ГМа без места сдачи) — «Без края».
- Доска удалена (board_id NULL) — источник «без источника», пункт внимания «доски нет».
- Таблицы character-service (мобы, скупщики) недоступны — правило пропускается, ложных тревог нет.
- Старые события летописи на момент выкладки не рассылаются (миграция помечает их оповещёнными).

### Вопросы к пользователю (если есть)
- нет (решения владельца финальные; открытые вопросы — в §7).

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | new admin read model, attention rules + acks table, staff alerts, migration 077 | `region_quests.py` (new), `quest_attention.py` (new), `world_alerts.py` (new), `models.py`, `schemas.py`, `main.py`, `quest_failure.py` (sweep step), `alembic/versions/077_region_quest_admin.py` |
| user-service | permission `quests:monitor` (migration 0038) | `alembic/versions/0038_quest_monitor_perm.py`, `tests/test_rbac_permissions.py` |
| frontend | new admin page + tile badge + bell link + QuestEditor deep-open prop | `components/Admin/RegionQuestsPage/*` (new), `api/regionQuests.ts` (new), `App.tsx`, `AdminPage.tsx`, `hooks/useWebSocket.ts`, `AdminNpcsPage/QuestEditor.tsx` |
| notification-service | none — the existing `general_notifications` consumer (`target_type: user`) is reused | — |
| character-service | none — its tables are read from the shared DB (`characters`, `mob_templates`, `location_mob_spawns`, `mob_pack_members`, `active_mob_packs`, `active_mobs`, `unique_mob_deaths`, `econ_fences`) | — |

### Existing Patterns
- locations-service is async SQLAlchemy; quest modules are self-contained raw-SQL modules (`quest_world`, `quest_pools`).
- Admin auth: `get_admin_user` (admin+moderator) or `require_permission("module:action")` from `auth_http.py`.
- World memory (FEAT-227): `world_quest_states` (state + winner/ending), `world_events` (chronicle, idempotent by
  `source_key`), `quests.world_closed_at` marker; `quest_world.open_deaths()` reads `unique_mob_deaths`.
- Quest anchors (FEAT-222/223): `quest_anchor.py` (giver NPC location → board location → place → turn-in place).
  Region of a location: `econ_core.SQL_RESOLVE_LOCATION` (walk parents; district region or own region).
- Pools (FEAT-230): `quest_pools.pool_state()` gives rotated-out (`hidden`) and rotating ids for a quest list.
- Notifications: locations-service publishes per-user payloads to RabbitMQ `general_notifications`
  (`rabbitmq_publisher.publish_notification`, optional `ws_type`/`ws_data`). The consumer's `target_type: admins`
  covers only role `admin` (user-service `/users/admins`), not moderators.
- Staff roles: `users.role_id → roles(level)`; admin 100, moderator 50 (+ legacy `users.role` string). locations-service
  already reads `users` directly (`quest_assign.py`, `episodes.py`).

### Cross-Service Dependencies
```
locations-service ──RabbitMQ general_notifications──> notification-service (per-user payloads, ws_type world_admin_alert)
locations-service ──shared DB read──> users/roles (recipients), characters, mob tables, econ_fences, econ_accounts
frontend ──HTTP──> locations-service /locations/admin/region-quests/*
```

### DB Changes
- New: `quest_attention_acks`, `quest_admin_notes`; `world_events.staff_notified_at` (+ index, backfill).
- user-service: `permissions` row `quests:monitor`, moderator grant.

### Risks
- Heavy read: mitigated by a fixed number of batched queries per request (no per-quest queries), counts aggregated in SQL.
- Notification spam on deploy: migration backfills `staff_notified_at = created_at`; events older than 24 h are
  claimed without sending.
- Lost notifications: the sweep re-runs `notify_pending` every pass; a claim is a conditional UPDATE → at most one send.
- SQLite test harness lacks users/roles: recipients failure leaves the event pending (no claim), so the existing
  world tests are unaffected.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Region mapping rule (`region_quests.anchor_candidates`)
A quest's region is the region of the FIRST anchor that resolves to a region, in this order:
1. **source** — `npc`: the giver NPC's `current_location_id`; `board`: the board's `location_id`; `place`: `place_location_id`;
2. **turn-in place** — `turn_in_mode='npc'`: `turn_in_npc_id` (NULL = giver) location; `turn_in_mode='board'`:
   `turn_in_board_id` (NULL = own board) location;
3. **customer NPC** of a board note (`customer_npc_id`) location;
4. **objectives** — kill objectives' `params.location_id` / `params.region_id`, `visit_location` / `*_in_location` targets,
   `deliver` receiver NPC location, `talk_to` NPC location (in objective order).

Location → region: parent walk (district region, else own `region_id`, else parent), same as `SQL_RESOLVE_LOCATION`,
done in Python on one load of `Locations` + `Districts` (no recursive SQL per quest). No anchor → «Без края»
(`region_id = null`, filter value `none`). Item / personal quests therefore follow their turn-in place or objectives.
The row reports which anchor was used (`anchor`: source | turn_in | customer | objective).

### 3.2 Groups and states
* group: `world` (is_world) → `inactive` (is_active = 0; «Ивенты / выключенные») → `courier` (issue_items) → `routine`
  (daily / weekly / repeatable) → `one_time`.
* state (first match): `closed` (world_closed_at) → `gone` (first-stage kill of a dead unique) → `off` (is_active = 0)
  → `waiting` (a character-independent take condition — `world_quest_closed` / `world_quest_ending` /
  `unique_mob_dead` — is unmet now) → `open`.
* counts: ONE `GROUP BY quest_id` over `character_quests` (holders = active, completed, failed, last completed_at,
  average completion seconds — dialect-specific expression). Names: one `characters` query for all NPC / winner ids.

### 3.3 Attention rules (`quest_attention.py`)
Computed on a snapshot (≈15 batched queries for the whole world). Items carry `key` (stable, embeds the fact),
`severity`, `rule`, `message`, `region_id`, `quest_id`.

| rule | sev | fires when | key |
|---|---|---|---|
| `no_continuation` | red | closed world quest (turn_in / target_gone) that no other quest / board / active dialogue option references: `quest_prerequisites.required_quest_id`, any `take_conditions` / board `access_conditions` / dialogue option `conditions` record with `quest_id = Q` | `cont:q{Q}:{closed_at}` |
| `unreachable` | orange | a POSITIVE `world_quest_ending`/`quest_ending` record on a closed world quest whose ending differs (or closed without ending); a negated `world_quest_closed` on a closed quest; a negated `world_quest_ending` on its actual ending; a negated `unique_mob_dead` on a dead mob — in take conditions (owner quest) or active dialogue options (owner NPC); an active quest whose `kill_mob` targets a dead unique mob (first stage → «исчез у игроков», later stage → «этап недостижим») | `unreach:q{owner}:{hash(facts)}` / `unreach:t{tree}:{hash(option+facts)}` |
| `blocked` | orange | active, not closed / gone quest: giver NPC missing / not an NPC / dead / not placed; turn-in NPC (npc mode) missing / dead; source board deleted or switched off; turn-in board missing; an item missing (rewards, options, stage rewards, issue items + stolen versions, collect / deliver targets, source items); a kill template missing or placed nowhere (no enabled chance spawn, no live/respawning pack member, no live/respawning non-dungeon active mob, no dialogue `start_battle`; scoped to the objective's location / region when set); a `deliver` receiver missing / dead / without an active dialogue tree | `block:q{Q}:{hash(reasons)}` |
| `pool_pointless` | yellow | a pool size N ≥ M candidates (M counted like `quest_pools.candidates`) | `pool:{kind}{id}:{type}:{N}:{M}` |
| `fence` | yellow | region has an active courier quest with a stolen version, and its fence is switched off / out of cash / dead — or there is no fence in the region | `fence:n{npc}:{why}` / `nofence:r{R}` |
| `treasury_negative` | yellow | region treasury balance < 0 | `treasury:r{R}` |

Missing tables (character-service not migrated / SQLite) → that rule is skipped (no false alarms).

**Acks** — `quest_attention_acks(item_key UNIQUE, status accepted|in_progress, note, region_id, updated_by_user_id,
updated_at, resolved_at)`. Item state = ack status, else `new`. A whole-world computation marks acks whose key
disappeared `resolved_at = now`; a resolved ack whose key comes back reads as `new` again (a treasury that went negative
again nags again). Because keys embed the fact (closure time, reason hash, N/M), a changed fact is a new key → new item.
Reopen = status `open` (keeps the note, counts as new).

### 3.4 Staff notifications (`world_alerts.py`)
* Source of truth = the chronicle: `world_events` rows `world_quest_closed` (turn_in / target_gone) and
  `unique_mob_killed`. Admin reset writes `world_quest_reset` → never alerted.
* `world_events.staff_notified_at` = the claim. `notify_pending(factory)`: pending rows (≤ 50, oldest first) → message
  + recipients → `UPDATE … SET staff_notified_at = now WHERE id = :id AND staff_notified_at IS NULL` (rowcount 1 = ours)
  → commit → publish one per-user payload each (`category: system`, `ws_type: world_admin_alert`,
  `ws_data: {region_id, quest_id, mob_template_id}`). Exactly one send per event (at most once; publish errors logged).
* Called after the winner's commit (`_after_world_close`), after `unique-mob-sync`, and as a sweep step (lost calls).
  Runs in its OWN session (never rolls back the request session).
* Events older than 24 h are claimed without sending; the migration backfills old rows.
* Recipients seam: `staff_recipients(session, region_id)` = users whose role level ≥ 50 (admin, moderator) or legacy
  role string; `region_id` is passed through so a future «ГМы края» resolver can be unioned in one place.
* Texts: «{Край}: закрыто «{квест}» ({концовка}), победитель — {имя}. Продолжения нет»; target_gone: «{Край}: закрыто
  «{квест}» — цель убита другими ({имя})»; mob: «{Край}: убит уникальный «{моб}»» (+ « — {имя}»). «Продолжения нет» = the same
  continuation check as the red rule. No region → «Без края».

### 3.5 API Contracts (all under `/locations`, auth `require_permission("quests:monitor")`)
| Method / path | Request → Response |
|---|---|
| `GET /admin/region-quests/regions` | → `{countries:[{id,name,regions:[{id,name,quest_count,attention_new}]}], no_region:{quest_count,attention_new}, attention_new, attention_in_progress}` |
| `GET /admin/region-quests?region=<id>\|none\|all&group=&state=&closed_within_days=&q=` | → `{region:{id,name,country_id,country_name}\|null, items:[RegionQuestRow], counts:{group:n}}` |
| `GET /admin/region-quests/attention?region=<id>\|none\|all` | → `{items:[AttentionItem], new, in_progress, accepted}` |
| `GET /admin/region-quests/attention/count` | → `{new, in_progress}` (tile badge) |
| `POST /admin/region-quests/attention/ack` | `{key, status: accepted\|in_progress\|open, note?}` → the ack |
| `PUT /admin/region-quests/quests/{quest_id}/note` | `{note}` (empty = delete) → `{quest_id, note, updated_at}`; 404 unknown quest |

`RegionQuestRow`: `quest_id, title, group, quest_type, is_world, is_active, state, source{kind,id,name,location_id,location_name}, region_id, anchor, holders, completed, failed, last_completed_at, avg_completion_minutes, fail_rate, world{closed_at,closed_by,winner_name,ending_title}|null, pool{in_today,pinned,rotation}|null, editor{kind,id,name,location_id}|null, admin_note, attention_count`.

### Security Considerations
- New permission `quests:monitor` (user-service migration 0038; moderator granted, admin automatic). 401 without token,
  403 without the permission. All SQL parameterised; `region` validated (`^(\d+|none|all)$`), `q` ≤ 100, note ≤ 2000,
  ack key `^[a-z_]+:[A-Za-z0-9:_.\-]+$` ≤ 191. Messages Russian, no internals.

### DB Changes (migration `077_region_quest_admin`, down `076_rules_mediumtext`, re-runnable)
```sql
CREATE TABLE quest_attention_acks (id INT PK AUTO_INCREMENT, item_key VARCHAR(191) NOT NULL UNIQUE,
  status VARCHAR(12) NOT NULL, note VARCHAR(2000) NULL, region_id BIGINT NULL, updated_by_user_id INT NULL,
  updated_at DATETIME NOT NULL, resolved_at DATETIME NULL);           -- no FKs
CREATE TABLE quest_admin_notes (quest_id BIGINT PK, note TEXT NOT NULL, updated_by_user_id INT NULL,
  updated_at DATETIME NOT NULL, CONSTRAINT fk_qan_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE CASCADE);
  -- the PK doubles as the FK index
ALTER TABLE world_events ADD COLUMN staff_notified_at DATETIME NULL, ADD INDEX ix_we_staff_notified (staff_notified_at);
UPDATE world_events SET staff_notified_at = created_at WHERE staff_notified_at IS NULL;
```
Rollback: drop both tables, the index and the column.

### Frontend Components
- `components/Admin/RegionQuestsPage/AdminRegionQuestsPage.tsx` — route `/admin/region-quests` (`ProtectedRoute requiredPermission="quests:monitor"`), region picker, tabs «Квесты» / «Требует внимания», `?region=` in the URL.
- `RegionQuestTable.tsx`, `AttentionList.tsx`, `QuestEditorModal.tsx` (existing `QuestEditor` with new `initialQuestId` prop).
- `api/regionQuests.ts`; tile «Квесты краёв» with a badge in `AdminPage.tsx`; bell link for `world_admin_alert`.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | user-service migration 0038 `quests:monitor` + RBAC test section | Backend Developer | DONE | `user-service/alembic/versions/0038_quest_monitor_perm.py`, `tests/test_rbac_permissions.py` | — | tests pass |
| 2 | locations: migration 077, models, region read model, attention rules + acks, notes, endpoints | Backend Developer | DONE | `region_quests.py`, `quest_attention.py`, `models.py`, `schemas.py`, `main.py`, `077_region_quest_admin.py` | 1 | py_compile; endpoints answer on dev data |
| 3 | locations: staff alerts (after close, after unique sync, sweep step) | Backend Developer | DONE | `world_alerts.py`, `main.py`, `quest_failure.py` | 2 | one notification per event, none on reset |
| 4 | Frontend page, tile badge, bell link, QuestEditor `initialQuestId` | Frontend Developer | DONE | see §3 | 2 | tsc + build pass, 360 px |
| 5 | Tests: mapping, rules ±, acks, alerts, permissions, aggregation; fix head pins | QA Test | DONE | `tests/test_region_quests.py`, head-pin tests | 2, 3 | pass in container |
| 6 | Review + live check | Reviewer | DONE (PASS) | all | 1–5 | see §5 |

---

## 5. Review Log (filled by Reviewer — in English)

Self-check by the implementing agent (an independent Reviewer pass is still due):
- py_compile: all touched backend files — OK.
- Tests (in containers, CI args): `test_region_quests.py` 87 passed; user-service `test_rbac_permissions.py` 152 passed,
  full user-service suite 834 passed / 5 skipped; full locations suite — 5401 passed, 9 skipped (26 min).
- Frontend: `npx tsc --noEmit` clean; `vite build` (outDir /tmp) OK.
- Live (localhost): region page on dev data (Мэттанхейм, 32 quests, ~0.6 s); created world quest 990091 via the admin
  API, took and turned it in with character 761 → one `world_quest_closed` event claimed, exactly 8 notifications
  (5 admins + 3 moderators, one each) «Мэттанхейм: закрыто «FEAT-231: Слово стражи (проверка)», победитель — Аэлис.
  Продолжения нет»; red item «пора писать продолжение» appeared; «Принято» in the UI moved it to «Принятые», counters
  3 → 2; the editor modal opens on the quest; 360 px — no horizontal overflow.
- Found and fixed during the live check: `btn-line` is `width:100%` (rows collapsed) → `!w-auto`; the editor modal sat
  under the site header (page container is a `z-0` stacking context) → rebuilt on the portaled `ModalShell`.

---

### Independent review (Reviewer, 2026-12-14) — PASS

#### Issues found and fixed
| # | Severity | Where | Issue | Fix |
|---|----------|-------|-------|-----|
| 1 | Medium (false alarm) | `quest_attention.load_placement` | `blocked` «моб нигде не появляется» ignored dungeon battles (`dungeon_rooms.room_config.mob_template_ids`, corridor `random_battle_mob_ids`, fought at the dungeon's location — battle-service credits those kills) and sea pirates (`sea_pirate_seas.mob_template_ids`, region-wide) → a quest to kill a dungeon boss / pirate got a false orange item | both read as additional placements (active dungeons; corridors with a battle chance; enabled pirate seas as a region scope); missing tables = no extra placements. +7 tests (`test_kill_target_in_a_dungeon_or_at_sea_is_placed[6]`, `test_sea_pirates_satisfy_a_region_scope_only_in_their_sea`); docs updated |
| 2 | Low (UX) | `RegionQuestsPage` | «Редактор» and «Открыть «…»» shown to every `quests:monitor` holder, but the editor endpoints are `get_admin_user` (admin / moderator role) — a user granted only the permission got a 403 toast | buttons / links rendered only for role admin / moderator (`EDITOR_ROLES`); `onEdit` / `onOpenQuest` optional |
| 3 | Low | search placeholder / docs | «Название, ID, источник» — the backend matches title or exact id only | placeholder «Название или ID», docs corrected |

#### Verified without changes
- Region mapping (source → turn-in → customer → objectives, district / parent walk) matches `SQL_RESOLVE_LOCATION`; giver-less
  sources must name a turn-in NPC (crud D1), so `turnin`/`receiver` checks mirror the real validation; kill scope = exact
  location like `_params_match`; pool M mirrors `quest_pools.candidates`; conditions are flat lists (no nested groups missed).
- Queries: fixed count per request (snapshot ≈12 + rules), counts one `GROUP BY`, no per-quest / cross-service HTTP.
- Alerts: claim = conditional UPDATE then publish; payload = existing `general_notifications` user shape, `category: system`
  (mandatory in notification-service), `ws_type` passthrough; recipients level ≥ 50 or legacy string; reset types are not
  selected; stale > 24 h claimed silently; naive-UTC datetimes on both sides.
- RBAC: 0038 idempotent, moderator only, admin automatic; §10.13 section `TestQuestMonitorPermission`; all 6 routes
  `require_permission("quests:monitor")`; route `ProtectedRoute requiredPermission="quests:monitor"`.
- Migration 077: id 22 chars, single head, FK index = PK, no ENUM.

#### Automated Check Results
- [x] `py_compile` (locations: region_quests, quest_attention, world_alerts, main, models, schemas, quest_failure, 077; user: 0038) — PASS
- [x] pytest locations (`--asyncio-mode=auto`): test_region_quests.py 94 passed (87 + 7 new); test_world_quests.py +
      test_world_quests_qa.py + test_courier_quests.py + test_quest_pools.py 187 passed — PASS
- [x] pytest user-service test_rbac_permissions.py — 152 passed — PASS
- [x] `npx tsc --noEmit` — PASS; `vite build` (outDir /tmp) — PASS (after the review edits)
- [x] Migrations live: locations `stamp 076 → upgrade` (re-run on existing schema), `downgrade -1 → upgrade`; backfill left 0 NULL
      rows; user-service `stamp 0037 → upgrade` re-run — no duplicate rows — PASS
- [x] Live verification — PASS

#### Live Verification Results (localhost)
- `/admin/region-quests?region=9` (Мэттанхейм, 33 quests): 401 without token, 422 on `region=abc`, ~0.15 s per endpoint.
- Created world quest 990092, took + turned in with character 761 → one `world_quest_closed` event, claimed; exactly 8
  notifications, one per admin (5) / moderator (3), «Мэттанхейм: закрыто «…», победитель — Аэлис. Продолжения нет».
- Admin reset of 990092 → `world_quest_reset` event, 0 notifications.
- «Требует внимания»: «Принято» moved the red item to «Принятые» (badge 2 → 1), «Вернуть» brought it back as new.
- Editor modal opens on the quest; console errors: none; 360 px (iframe): scrollWidth 345, no element past the viewport, both tabs.
- Local test data left: world quests 990091, 990092 (990092 reset to open).

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-14 20:00 — PM: фича создана, решения владельца зафиксированы (части 1, 3, 4; граф не нужен)
[LOG] 2026-12-14 20:10 — Analyst: анализ завершён — затронуты locations-service, user-service, frontend; notification-service и character-service без изменений
[LOG] 2026-12-14 20:30 — Architect: правило края, правила «Требует внимания», путь оповещений и API описаны
[LOG] 2026-12-14 21:00 — Backend Dev: миграции locations 077 и user 0038, модули region_quests / quest_attention / world_alerts, эндпоинты; на dev-данных отвечают
[LOG] 2026-12-14 21:15 — QA: test_region_quests.py (87 тестов) + секция RBAC quests:monitor; закрепления головы миграций обновлены на 077
[LOG] 2026-12-14 21:40 — Frontend Dev: страница «Квесты краёв», плитка со счётчиком, ссылка колокольчика, initialQuestId в редакторе; tsc и сборка проходят
[LOG] 2026-12-14 22:20 — Backend Dev: живая проверка — мировое задание создано, сдано, 8 админов/модераторов получили по одному уведомлению, пункт «пора писать продолжение» принят из UI; исправлены ширина кнопок и модалка под шапкой
[LOG] 2026-12-14 23:10 — Reviewer: исправлена ложная тревога «моб нигде не появляется» для мобов подземелий и морских пиратов (+7 тестов); «Редактор» показывается только админам и модераторам; подсказка поиска исправлена
[LOG] 2026-12-14 23:40 — Reviewer: тесты, tsc, сборка, миграции (повторный прогон и откат) и живая проверка пройдены — PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

**Ревью: PASS (2026-12-14).** На ревью исправлено: задания на убийство мобов из подземелий и морских пиратов больше не
попадают в «нельзя выполнить — моб нигде не появляется»; кнопка «Редактор» и ссылки «Открыть» видны только админам и
модераторам (редактор заданий им и доступен); подсказка поиска честная — «Название или ID». Проверено вживую: новое
мировое событие закрыто — ровно 8 уведомлений (по одному каждому админу и модератору), сброс админом — ни одного;
«Принято» / «Вернуть» работают; на 360 px ничего не вылезает. Старые события летописи при выкладке не рассылаются
(миграция их помечает — проверено повторным прогоном и откатом). Коммит — за пользователем.

Сделано: страница «Квесты краёв» (`/admin/region-quests`, разрешение `quests:monitor` — админ и модератор): выбор
края, все задания края по группам со счётчиками (держат / выполнено / провалено, доля провалов, среднее время,
последнее выполнение), итоги мировых событий, пулы, заметки админов, открытие редактора задания. Вкладка «Требует
внимания» с правилами 🔴/🟠/🟡 и отметками «Принято» / «В работе». Уведомления админам и модераторам о закрытии мирового
события и смерти уникального моба — по одному на событие, сброс админом не уведомляет. Граф (часть 2) не делали —
по решению владельца. Ждёт независимого ревью и коммита пользователем.
