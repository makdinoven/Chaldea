# FEAT-230: Пулы заданий («N из M» на доске и у жителя)

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-230-quest-pools.md` → `DONE-FEAT-230-quest-pools.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Доска объявлений и житель-квестодатель показывают не все свои повторяемые задания, а часть: «N из M», и набор
меняется каждый день (еженедельные — каждую неделю, в понедельник 03:00 МСК). Цель — убрать «конвейер», сделать мир
живым («сегодня на доске Тейха просят дрова») и не давать перебирать задания твинками и обновлением страницы.
Мотивация и числа N/M по источникам — `chaldea_demo_quests/hopfenau_rp_quests_proposal.md`, раздел 8.

### Бизнес-правила
- Источник (доска или житель) может показывать N из M ежедневных заданий в день и N из M еженедельных в неделю.
- Набор одинаковый для всех в этот день: детерминированный (хеш от источника и даты), без перебора на персонажа и
  без смены при обновлении страницы.
- Закреплённые задания («Всегда на доске / у жителя», вне пула) видны всегда и не участвуют в ротации (например,
  «Розыски» P1–P3).
- Ротация касается только ежедневных и еженедельных. Разовые, мировые и повторяемые (repeatable) — всегда видны, как
  сейчас.
- Скрыто ≠ сломано: взятое задание остаётся у игрока, выполняется и сдаётся у доски / жителя, даже если ушло из
  набора.
- Замки (уровень, цепочки, условия взятия, фракции, репутация) применяются после ротации; ротация среди заданий,
  доступных «вообще», а не конкретному персонажу.
- N пусто / 0 = пула нет (как сейчас) — изменение обратно совместимо.
- Админка: «Пул: показывать N из M ежедневных / N из M еженедельных» у доски и у жителя, предпросмотр «Сегодня …» и
  «Завтра».
- Игроку: тихая строка «Поручения меняются каждый день (в 03:00 МСК)» у источника с пулом.

### UX / Пользовательский сценарий
1. Админ открывает задания доски (или вкладку «Квесты» жителя), разворачивает «Пул заданий», ставит «2 из 6» и
   сохраняет; сразу видит, какие задания висят сегодня и завтра.
2. Игрок подходит к доске — видит 2 ежедневных (одни и те же у всех), закреплённые и разовые; ниже — строка о смене
   поручений в 03:00 МСК.
3. Игрок берёт задание; на следующий день оно ушло из набора — у него оно остаётся в журнале и на доске, он его
   сдаёт. Другие его уже не видят и взять не могут.

### Edge Cases
- N ≥ M — видно всё.
- Задание выключено / мировое закрыто / цель-уникальный моб мертва — не кандидат.
- Задание из набора закрыто замком для персонажа — показывается с замком, не заменяется другим.
- Взятие ушедшего из набора задания (по старой ссылке, диалогом) — отказ с русским сообщением.
- Задание дано ГМом — пул не проверяется.

### Вопросы к пользователю (если есть)
- [x] Набор одинаковый для всех или свой у каждого? → Ответ: одинаковый для всех.
- [x] Закреплять ли P1–P3 вне пула? → Ответ: да, флаг на задании.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | model + migration + new module + endpoints + listing filters | `app/models.py`, `app/alembic/versions/075_quest_pools.py`, `app/quest_pools.py`, `app/crud.py`, `app/main.py`, `app/schemas.py`, `app/quest_notify.py` |
| frontend | admin panel + pinned flag + player hint | `components/AdminNpcsPage/QuestPoolPanel.tsx`, `components/AdminNpcsPage/QuestEditor.tsx`, `components/CommonComponents/QuestRotationHint.tsx`, `components/pages/LocationPage/NpcQuestsModal.tsx`, `components/pages/LocationPage/QuestBoardModal/QuestBoardModal.tsx`, `api/questPools.ts`, `types/quests.ts` |

### Existing Patterns
- Async SQLAlchemy (aiomysql), raw SQL helper modules without a `crud` import (`quest_world`, `quest_failure`).
- Quest cards for every listing are built by `crud._quest_cards` (NPC list, boards, item notes, place discoveries,
  GM offers). FEAT-227's `gone_filter` / `gone_quest_ids` mark the player listing paths:
  `get_available_quests_for_npc`, `active_board_quests` → `_board_views` (board view + `notes_count`),
  `quest_sources.place_quests` (item / place sources), `quest_notify.build_unlock_messages`, `quest_assign` offers.
- Takes: `POST /quests/{id}/accept` (NPC + board), dialogue `give_quest`, item note take, place take, GM assignment.
- Quest day = 00:00 UTC (03:00 МСК), quest week = Monday 00:00 UTC (`crud.quest_day_start` / `quest_week_start`).
- Admin quest settings use `get_admin_user`; board CRUD uses `locations:read/update`.

### Cross-Service Dependencies
None new. NPC existence is read from the shared `characters` table (`is_npc = 1`), like the rest of locations-service.

### DB Changes
- New table `quest_source_pools`; new column `quests.pool_pinned`. Alembic: yes (075).

### Risks
- Older SQLite test fixtures create only listed tables → a missing `quest_source_pools` table. Mitigation: the pool
  read runs only when the listed quests contain a rotating (daily/weekly, unpinned, board/NPC) quest, and the table
  was added to the 7 fixture builders.
- Dialogue `give_quest` of a pooled daily would be refused on its off days → documented («Всегда у жителя»).

---

## 3. Architecture Decision (filled by Architect — in English)

### Design choices
- **Storage**: one polymorphic table `quest_source_pools(source_kind 'board'|'npc', source_id, daily_size,
  weekly_size)` for both sources (NPCs live in character-service's `characters`, so no column there); no FK →
  no FK index needed; `delete_board` removes the board's row.
- **Seed / hash**: rank = `sha256("chaldea-quest-pool-v1|kind|source_id|type|period|quest_id")`; the N smallest
  ranks are shown. `period` = quest-day date (daily) or the week's Monday date (weekly). Per-quest ranking keeps the
  subset stable when one candidate is added / removed (moves at most one quest).
- **Rotating types**: `daily` and `weekly` only. `repeatable` is NOT rotated (no reset cadence; may be taken any
  number of times — rotating it would only hide it arbitrarily). `standard` (incl. world) never rotates. Item /
  place / personal sources have no pool.
- **Eligibility order**: (1) candidates = source quests with `is_active`, `world_closed_at IS NULL`, first-stage
  unique target alive, type daily/weekly, `pool_pinned = 0` — character-independent; (2) rotation N of M;
  (3) per-character visibility as before (secret faction hides, faction / NPC reputation / requirements / take
  conditions → padlock). A locked quest of today's subset is shown locked, never replaced.
- **Hidden ≠ broken**: `_quest_cards(apply_pools=True)` keeps a rotated-out quest when the character's status is
  `active` or `completed` (done today). Turn-in offers / complete never consult the pool.
- **Take refusal**: 409 (same status as FEAT-227 `gone_block`), «Сегодня этого задания нет — поручения меняются
  каждый день в 03:00 МСК» / «На этой неделе этого задания нет — поручения меняются по понедельникам в 03:00 МСК».
  Applied in `POST /quests/{id}/accept` and dialogue `give_quest`; a holder of an active row passes (gets «Квест уже
  принят»). GM assignments bypass the pool (the GM addresses the quest).

### API Contracts

#### `GET /locations/admin/quest-pools/{source_kind}/{source_id}?on=YYYY-MM-DD` (get_admin_user)
**Response** `QuestPoolView`:
```json
{ "source_kind": "board", "source_id": 1, "daily_size": 2, "weekly_size": 1, "daily_total": 5, "weekly_total": 3,
  "pinned": [{"id": 9, "title": "...", "quest_type": "weekly"}],
  "days": [{"label": "today", "date": "2026-12-14", "week_start": "2026-12-14", "daily": [{"id": 1, "title": "..."}], "weekly": []},
           {"label": "tomorrow", "date": "2026-12-15", "week_start": "2026-12-14", "daily": [], "weekly": []}],
  "next_daily_change": "2026-12-15T00:00:00+00:00", "next_weekly_change": "2026-12-21T00:00:00+00:00" }
```
#### `PUT /locations/admin/quest-pools/{source_kind}/{source_id}` (get_admin_user)
**Request** `{ "daily_size": 0..50 | null, "weekly_size": 0..50 | null }` → `QuestPoolView`. 404 «Доска не найдена» /
«НПС не найден», 422 «Неизвестный источник заданий» / out of range.

#### Changed
- Quest cards (`GET /npcs/{id}/quests`, `GET /boards/{id}/quests`, …): + `rotates: 'daily'|'weekly'|null`.
- Quest admin create / update / read: + `pool_pinned: bool`; admin list item: + `pool_pinned`.
- `POST /quests/{id}/accept`, dialogue `give_quest`: + 409 for a rotated-out quest.

### Security Considerations
- Admin endpoints: `get_admin_user` (admin + moderator), same as the quest editor. No new permission (no new module).
- Input validation: sizes `conint(0..50)`; kind whitelist; source existence checked.
- The pool is public information per day (everyone sees the same set) — no leak.

### DB Changes
```sql
CREATE TABLE quest_source_pools (id INT AUTO_INCREMENT PRIMARY KEY, source_kind VARCHAR(10) NOT NULL,
  source_id INT NOT NULL, daily_size INT NULL, weekly_size INT NULL, updated_at DATETIME NULL,
  UNIQUE KEY uq_quest_source_pools_source (source_kind, source_id));
ALTER TABLE quests ADD COLUMN pool_pinned TINYINT(1) NOT NULL DEFAULT 0;
```
Rollback: `alembic downgrade 074_courier_quests` (drops both). Re-runnable both ways.

### Frontend Components
- `QuestPoolPanel` — collapsible «Пул заданий» inside the shared `QuestEditor` for board and NPC sources (settings +
  preview today / tomorrow + pinned list).
- `QuestEditor` — «Всегда на доске / у жителя (вне пула)» checkbox for daily/weekly NPC/board quests, «Вне пула» badge.
- `QuestRotationHint` — the player line in `QuestBoardModal` and `NpcQuestsModal`.

### Data Flow Diagram
```
Player → GET /boards/{id}/quests → _board_views → _quest_cards(apply_pools) → quest_pools.pool_state → MySQL
Admin  → PUT /admin/quest-pools/board/{id} → quest_pools.save → quest_source_pools
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Migration 075 + models | Backend Developer | DONE | `075_quest_pools.py`, `models.py` | — | single head, re-runnable |
| 2 | `quest_pools.py`, listing filters, take refusal, notifications, admin endpoints | Backend Developer | DONE | `quest_pools.py`, `crud.py`, `main.py`, `schemas.py`, `quest_notify.py` | #1 | py_compile OK |
| 3 | Admin pool panel, pinned flag, player hint | Frontend Developer | DONE | see §2 | #2 | tsc + build OK, 360px |
| 4 | Tests | QA Test | DONE | `tests/test_quest_pools.py` + head / fixture updates | #2 | pytest pass |
| 5 | Review + live check | Reviewer | DONE | all | #1–#4 | live check on localhost |
| 6 | Owner-approved addition: `game_rules.content` TEXT → MEDIUMTEXT (migration `076_rules_mediumtext`, MySQL-only, re-runnable, downgrade to TEXT), model `MEDIUMTEXT`, 422 in Russian for content over 16 777 215 bytes on create / update; ISSUES entry removed | Backend Developer + QA | DONE | `076_rules_mediumtext.py`, `models.py`, `schemas.py`, `tests/test_rules_mediumtext.py`, `tests/test_rule_sections.py` | #1 | single head 076, tests pass |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-14
**Result:** PASS (self-check; see Completion Summary for numbers)

#### Checks
- [x] Types match (Pydantic ↔ TS interfaces) — `QuestPoolView` / `QuestPoolWrite` / `rotates` / `pool_pinned`
- [x] API contracts consistent (backend ↔ frontend ↔ tests)
- [x] No stubs/TODO without tracking
- [x] `python -m py_compile` — OK
- [x] `npx tsc --noEmit` — OK
- [x] `npm run build` — OK
- [x] `pytest` — `test_quest_pools.py` 37/37, `test_rules_mediumtext.py` 9/9; full locations suite (`--asyncio-mode=auto`): 5314 passed, 9 skipped, 0 failed
- [x] Security checklist passed
- [x] Frontend displays all errors to user (load / save errors shown in the panel)
- [x] User-facing strings in Russian

### Review #2 — 2026-12-14 (independent Reviewer)
**Result:** PASS — no blocking issues, no code changes made.

#### Code review
- Determinism: rank = sha256(salt|kind|source|type|period|id), period = quest day (00:00 UTC = 03:00 МСК) / week Monday 00:00 UTC; helpers mirror `crud.quest_day_start` / `quest_week_start` (pinned by a test). Candidates are character-independent.
- Listing consistency: every board/NPC player path goes through `_quest_cards(apply_pools=True)` — NPC list, `_board_views` (board view, `notes_count`, location boards list); `build_unlock_messages` filters rotated-out quests. Item / place / GM-offer paths have no pool by design.
- Hidden ≠ broken: active / completed rows stay visible; `/complete` and turn-in offers never consult the pool.
- Take refusal: 409 in `accept` and dialogue `give_quest`; holder passes; GM assignment bypasses.
- Migrations: ids ≤ 32, single head `076_rules_mediumtext`, no FK (no index needed), schema-checked steps, MEDIUMTEXT only on MySQL.
- Admin endpoints use `get_admin_user`; sizes `conint(0..50)`; kind whitelist; source existence → 404.
- Frontend: TS, Tailwind + design-system classes, no `React.FC`, load/save errors shown.

#### Automated Check Results
- [x] `py_compile` (10 files incl. migrations and new tests) — PASS
- [x] `pytest --asyncio-mode=auto` test_quest_pools, test_rules_mediumtext, test_rule_sections, test_quest_boards_qa, test_quest_assign_qa, test_quest_sources_qa, test_courier_quests, test_world_quests — 430 passed, 0 failed
- [x] `npx tsc --noEmit` (frontend container) — PASS, 0 errors
- [x] `vite build` (outDir /tmp) — PASS
- [x] `docker compose config` — PASS
- [x] Alembic on local MySQL: downgrade 076→074, upgrade head, re-run over an existing schema (stamp 074 + upgrade) — PASS; `game_rules.content` = mediumtext NULL

#### Live Verification Results (localhost)
- Admin API: no token → 401; board 1 / NPC 33 preview OK; `item` → 422, unknown board → 404, size 51 → 422.
- Characters 761 / 764 see the same daily / weekly subset on board 1 and at NPC 33; `notes_count` matches the cards; `rotates` set.
- 409 «Сегодня этого задания нет…» (NPC daily) and «На этой неделе этого задания нет…» (board weekly); holder accept → «Квест уже принят».
- Hidden ≠ broken: with a temporary higher-ranked quest, 990068 rotated out; holders still saw it as active, it was offered in NPC turn-ins and turned in successfully («Квест выполнен!»), then shown as completed. Temporary quest removed afterwards.
- 422 in Russian for an oversized rule (16.8 MB) directly at the service.
- UI: «Пул заданий» panel loads, saves (N 1 → 2), preview matches the API; player board hint shown; 360px: no horizontal overflow (admin panel and board modal); console errors: none.

#### Non-blocking notes
- Through nginx (`client_max_body_size 16m`) an article body over 16 MiB gets 413 before the 422 is reachable; the 422 remains a backend guard. Rounded size in the message can read «сейчас 16.0 МБ».

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-14 16:30 — PM: фича создана по решениям владельца, запускаю анализ
[LOG] 2026-12-14 16:40 — Analyst: найдены все пути списков заданий (по карте gone_filter FEAT-227), пути взятия и уведомления
[LOG] 2026-12-14 16:50 — Architect: одна таблица quest_source_pools для досок и жителей, флаг quests.pool_pinned, sha256-ранг по (источник, тип, период, задание)
[LOG] 2026-12-14 17:10 — Backend Dev: миграция 075, модуль quest_pools.py, фильтр в _quest_cards, отказ 409 при взятии, админ-эндпоинты пула
[LOG] 2026-12-14 17:20 — QA: 37 тестов test_quest_pools.py проходят; голова миграций в старых тестах переведена на 075
[LOG] 2026-12-14 17:40 — Frontend Dev: панель «Пул заданий», галочка «Всегда на доске», строка для игрока; tsc и build прошли
[LOG] 2026-12-14 18:20 — Backend Dev: по решению владельца добавлена миграция 076 — `game_rules.content` в MEDIUMTEXT, 422 вместо 500 при переполнении; запись в ISSUES.md удалена (баг исправлен)
[LOG] 2026-12-14 19:10 — QA: полный прогон locations-service — 5314 прошли, 9 пропущены, 0 упало (эталон NPC-списка дополнен ключом rotates)
[LOG] 2026-12-14 18:00 — Reviewer: живая проверка на localhost (доска 1, житель 33): набор одинаковый для двух персонажей, предпросмотр совпадает, ушедшее из набора взятое задание сдано у доски и у жителя, 360px без переполнения
[LOG] 2026-12-14 21:15 — Reviewer (повторное ревью): py_compile, 430 тестов, tsc, build, compose config, круг миграций 076→074→head на локальной MySQL — всё прошло; живая проверка API и UI на localhost (одинаковый набор у 761/764, отказы 409, сдача ушедшего из набора задания, 360px) — без ошибок. Блокирующих замечаний нет, правок кода не было. Статус DONE
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Пулы «N из M» для досок и жителей: ежедневные меняются в 03:00 МСК, еженедельные — в понедельник 03:00 МСК;
  одинаковый набор для всех; закреплённые задания вне пула.
- Админка: блок «Пул заданий» с предпросмотром «сегодня / завтра» в заданиях доски и вкладке «Квесты» жителя;
  галочка «Всегда на доске / у жителя».
- Игроку: строка о смене поручений; взятое задание не пропадает и сдаётся.

- Дополнение (одобрено владельцем): статьи Технобука больше не упираются в 64 КБ — `game_rules.content` теперь
  MEDIUMTEXT (миграция 076), при переполнении 16 МБ — понятная 422 вместо 500. Живая проверка: статья ~80 КБ
  создана, прочитана целиком, обновлена и удалена на localhost.

### Что изменилось от первоначального плана
- Повторяемые (repeatable) задания не ротируются — у них нет периода сброса.
- Выдача ГМом пул не проверяет; диалоговое `give_quest` — проверяет (такие задания лучше закреплять).

### Оставшиеся риски / follow-up задачи
- Варианты заданий «только для пула» из раздела 8.2 предложения — создавать контентом.
- Тестовые задания «[FEAT-230] …» (id 990057–990069) и пулы доски 1 / жителя 33 остались в локальной БД.
- Через nginx (лимит тела 16 МБ) статья больше 16 МБ получит 413 раньше, чем сработает 422 из бэкенда — на практике
  не мешает, 422 остаётся страховкой.

### Проверка ревьюером
- Повторное независимое ревью — PASS: 430 тестов прошли, tsc и сборка чистые, миграции откатываются и
  накатываются повторно, на localhost набор одинаковый у двух персонажей, отказы 409 с русскими сообщениями,
  взятое и ушедшее из набора задание сдаётся, на 360px ничего не вылезает.
