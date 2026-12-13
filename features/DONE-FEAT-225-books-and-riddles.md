# FEAT-225: Книги и загадки

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Серия «Источники заданий»: FEAT-222 доски (DONE) → FEAT-223 предметы и места → FEAT-224 персональные задания от ГМа → **FEAT-225 книги и загадки (этот файл)**. Начинать после FEAT-224.

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Пользователь одобрил отдельный этап после FEAT-223/224:
1. **Книги** — у предмета не одна «записка», а несколько страниц. Окно чтения листается постранично
   (стилистика как у книг навыков на «столе»).
2. **Загадки** — новая цель задания «Ответить на загадку»: игрок вводит ответ, правильный засчитывается.

### Бизнес-правила (черновик PM, решения по умолчанию)

**Книги**
- Текст для чтения предмета может состоять из страниц (у каждой страницы необязательный заголовок).
- Лимит: до 50 страниц, до 3000 знаков на страницу (вместо одного текста до 5000).
- Старый текст записки = книга из одной страницы (обратная совместимость).
- Окно чтения: листание «назад/вперёд», номер страницы, на телефоне — свайп/кнопки.
- Задание из предмета показывается после текста (на последней странице или отдельной кнопкой «Задание» в окне).

**Загадки**
- Новый вид цели «Ответить на загадку»: текст вопроса (может быть пустым, если загадка в записке/книге/диалоге),
  один или несколько правильных ответов.
- Ответ сравнивается без учёта регистра, лишних пробелов, «ё/е» и знаков препинания по краям.
- Ввод ответа — в журнале у цели (поле + «Ответить»). Возможен ввод в окне записки/книги, если задание из неё.
- Настройки автора: число попыток (по умолчанию без ограничения), откат между попытками (по умолчанию нет),
  «провал задания при исчерпании попыток» (по умолчанию нет).
- Правильный ответ никогда не отдаётся на фронтенд; проверка только на сервере; защита от перебора (лимит частоты).
- В групповом задании ответить может любой участник — засчитывается всем.

### Вопросы к пользователю
- нет (решения по умолчанию сообщить в итоговом отчёте)

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Baseline = working tree with FEAT-222..224 uncommitted (inventory head `039_item_read_text`, locations head
`070_quest_assignments`). **Nothing of FEAT-223 is on prod yet** — `items.read_text` exists only in local DBs.

### Affected Services

| Service | Type of change | Files |
|---|---|---|
| inventory-service | item read text → pages (column, schemas, admin route) | `app/models.py:119-127`, `app/schemas.py:681-699, 715-721, 995-1030`, `app/main.py:210-232 (create), 395-419 (read-text route), 422, 493 (update)`, `alembic/versions/039_item_read_text.py`, `app/tests/test_item_read_text.py` |
| locations-service | read endpoint pages, new objective type, answer route, attempts | `app/schemas.py:1724-1876, 2539-2548, 2614-2625`, `app/crud.py` (objective validation, `_objective_rows/_objective_state` 9483-9524, `_sync_quest_objectives` ~7995-8040, event engine 6271-6310 / 10145-10210, `update_quest_progress` 9748, `set_custom_objective_progress` 10684, `get_item_infos` 7347), `app/quest_sources.py:104-127`, `app/quest_party.py:130-162`, `app/quest_failure.py:40-172`, `app/main.py` (read 4510-4523, admin progress 4207), tests `quest219_sqlite.py`, `test_quest_sources_*.py` |
| api-gateway | rate-limit zone for the answer route | `docker/api-gateway/nginx.conf:64, 521`, `nginx.prod.conf:66, 536` |
| frontend | book modal, riddle input, admin page editor, riddle params | `ProfilePage/InventoryTab/ItemReadModal.tsx`, `ProfilePage/QuestsTab/QuestDetail.tsx`, `questModel.ts`, `types/quests.ts`, `api/questSources.ts`, `api/items.ts`, `ItemsAdminPage/ItemForm.tsx`, `AdminNpcsPage/QuestSourceItemsField.tsx`, `AdminNpcsPage/ObjectiveParamsEditor.tsx`, `AdminNpcsPage/QuestEditor.tsx`, `AdminNpcsPage/QuestProgressPanel.tsx` |

### Existing Patterns
- inventory: sync SQLAlchemy, Pydantic v1, Alembic (`alembic_version_inventory`), JSON already used on models (`JSON` imported); `items` is ENUM-heavy → TEXT/JSON columns only, never ENUM.
- locations: async SQLAlchemy, raw `text()` SQL with `_in_params`, Alembic (`alembic_version_locations`), JSON columns read through `crud._parse_json` (MySQL `text()` returns strings, SQLite too). Tests = SQLite fixtures built from models + raw-SQL helper tables (`quest219_sqlite.py` creates `items` incl. `read_text`).
- App-level throttles are timestamp-in-DB checks returning 429 (`character-service/app/caravan_escort_crud.py:82,706` — `MESSAGE_THROTTLE`, «Слишком часто — подождите пару секунд»).

### 1. Read text today (FEAT-223)
- **Storage**: `items.read_text TEXT NULL` (inventory migration 039, idempotent add/drop). Model property `Items.has_read_text = bool(read_text.strip())`.
- **Validation**: `schemas.normalize_read_text` — strip, blank → None, > `ITEM_READ_TEXT_MAX = 5000` → ValueError «Текст для чтения — не длиннее 5000 символов». Used by `ItemCreate.read_text` (partial PUT keeps the stored text when the key is not sent — `update_item` uses `dict(exclude_unset=True)`) and by `ItemReadTextUpdate` (`extra = forbid`).
- **Serving**: public/internal `Item` carries only `has_read_text`; `ItemAdminRead(Item)` adds `read_text` (`POST /items`, `PUT /items/{id}`, `GET /admin/items/{id}`). Narrow route `PUT /inventory/admin/items/{item_id}/read-text` (`items:update`) → `{item_id, read_text, has_read_text}`; used by the quest editor (`QuestSourceItemsField.ReadTextRow` via `api/items.ts:setItemReadText`).
- **locations**: `crud.get_item_infos`-like helper at `crud.py:7347-7356` selects `read_text` for `has_read_text` (admin source items + warning «У предмета «X» нет текста для чтения»). `quest_sources.read_item` (104-127): bag check (404 `MSG_ITEM_NOT_IN_BAG`, no oracle) → `SELECT id, name, image, read_text, description FROM items` → `text = read_text or description or «Текст не разобрать.»`, `text_is_description`, `consume_item`, `bag_hint`, `quest` (= `_quest_cards(..., board_fields=True)` card + `source_type`, None when unlinked / faction-hidden). Route `GET /locations/quests/items/{item_id}/read?character_id=` (main.py:4510) — `get_optional_user` + `require_private_access`, `_retry_item_refunds`, `_refresh_quests`; **no `response_model`** (returns the dict; `schemas.ItemReadView` exists but is documentation only).
- **ItemReadModal** (`InventoryTab/ItemReadModal.tsx`, 144 lines): `ModalShell size="lg"`; one `article.book-page rounded-card shadow-page` with image + `lore-heading` + `lore-divider` + `lore-body whitespace-pre-wrap` text; below in dark UI the `QuestOfferCard` (+ `bag_hint` when available); take via `useQuestOfferTake` → closes when the note was consumed. No paging, no handling of an already active quest besides the card's `player_status`.
- **Admin**: `ItemForm.tsx:494-500, 695-698` textarea «Текст для чтения (n/5000)», sends `read_text` only when changed. `QuestSourceItemsField.tsx` per linked item a `ReadTextRow` (loads `fetchItem(...).read_text`, saves with `setItemReadText`, 403 → «Нет прав…»).
- Skill-tree «books» (`SkillTreeView/Books3D/`) are WebGL canvas textures (`spreadTextures.ts`, `nodePageInk.ts`) — **not reusable in DOM**. The reusable DOM look is DESIGN-SYSTEM §16: `book-page`, `book-page-gutter` (md+ spread seam, currently unused), `lore-heading`, `lore-body`, `lore-divider`, `shadow-page`, ink tokens. Their mobile rule (one page at a time + arrows + swipe) is the agreed UX.

### 2. Objective types
- Backend list `schemas.QUEST_OBJECTIVE_TYPES` (1724) — 21 types; `QUEST_OBJECTIVE_TARGET_REQUIRED/OPTIONAL` (target must be NULL for others); `QUEST_OBJECTIVE_PARAM_KEYS` per type (unknown key → 422); `validate_objective_params` (1789) normalises, **drops keys whose value is None/""**, only knows id/int/enum params (no lists/strings except `intent`/`skill_slug`). `QuestObjectiveCreate` root validator calls it; `target_count` conint 1..100000. crud adds `_validate_objective_param_refs` (existence of id params) and `validate_party_objectives` (no `collect` in party quests).
- `_sync_quest_objectives` (crud ~8015): an objective whose type/target/**params** changed is a *goal change* → active progress reset to 0 (`_ACTIVE_PROGRESS_OF_OBJECTIVE`); target_count change → clamp.
- Frontend: `QuestEditor.tsx:342-367` `OBJECTIVE_TYPES` (+ `OBJECTIVE_HINTS`, `TARGET_OPTIONAL_HINT`), `ObjectiveParamsEditor.tsx` (`hasObjectiveParams`, `defaultObjectiveParams`, `objectiveParamsProblem`, `cleanObjectiveParams` whitelist per type, per-type rows), `types/quests.ts:120-134 QuestObjectiveParams`, `questModel.ts:255-290 OBJECTIVE_TYPE_LABELS / objectiveHint`.
- **How progress happens**: (a) event engine `_advance_matching_objectives` — only types in `_quest_event_types(event)`; `QUEST_EVENTS_IGNORED = {collect, deliver, custom}`; party rows → `_advance_party_objective` (sync run, group receipt, `quest_party.mirror_targets` = same objective of every active, not overdue, stage-scoped row of the run ordered by cq id, `SQL_ADVANCE_PROGRESS` on each). (b) internal `POST /quests/internal/progress/update` → `crud.update_quest_progress` (sync party runs, stage-scoped + not-overdue row lookup, mirror via `progress_mirror_rows`, `_advance_stages_of`, commit). (c) `custom` = moderator tick `POST /admin/quests/progress/{progress_id}` (`quests:progress`) → `set_custom_objective_progress` (only `custom`, mirrors to the run, `quest_stages.advance_stages`, notifications via `quest_notify.notify_transitions`). `SQL_ADVANCE_PROGRESS` is the single write (is_completed first; `is_completed = 0` guard).
- Stage scope: `quest_stages.STAGE_SCOPE_SQL = (qo.stage_id IS NULL OR qo.stage_id = cq.current_stage_id)`; overdue: `NOT_OVERDUE_SQL` with `:deadline_now`.
- `character_quest_progress` (models 905): id, character_quest_id, objective_id, current_count, is_completed — **no place for attempts today**.

### 3. Where objective params reach players (leak audit)
| Payload | Params? |
|---|---|
| `GET /locations/quests/active` → `ActiveQuestRead.objectives: ObjectiveProgressRead` | **YES** — `_objective_state` (crud 9503) returns `params = _parse_json(qo.params)` verbatim ("UI hints"). The journal is the leak point for answers. |
| Quest cards `_quest_cards` (NPC quests list crud 8874, boards 9134, item read `quest_sources` 96, discoveries 330, GM offers `quest_assign.py:280`) → `QuestAvailableRead.objectives: QuestObjectiveRead` | No — the card dicts carry `{id, description, objective_type, target_count, sort_order}` only; `QuestObjectiveRead.params` defaults to None. The item read route has no response_model, so the dict is returned as built. |
| `TurnInOffer` (NPC dialogue / boards) | No objectives; `missing` = descriptions + counters. |
| Completed / failed history (`CompletedQuestRead`, `FailedQuestRead`) | No objectives. |
| Notifications (`quest_notify`) | Objective `description` only. |
| Admin `QuestRead` (`get_admin_user`) | Full params (admin only — fine). Admin progress `AdminProgressObjectiveRead` — no params. |
| Other services | battle/inventory/character only post events or read `target_id`s of collect/deliver — never params. |

### 4. Rate limiting
- Nginx per-IP zones (`limit_req_zone $binary_remote_addr`), e.g. `npc_action_limit` 20r/m burst 10 on regex `^/locations/(npcs/[0-9]+/(dialogue/[0-9]+/action|deliver)|quests/(rewards/retry|[0-9]+/complete))$` (dev 521 / prod 536), declared before the `/locations/` prefix block; `auth_limit` 5r/m burst 4 for credentials. Both files must change together.
- App level: no throttle in locations-service; character-service pattern = last timestamp in DB + 429.

### 5. Failure mechanics
- `quest_failure.fail_rows(session, cq_ids, reason, fail_text, now)` — claim active rows (ascending ids), close the open stage-path row, close empty party runs; returns failure dicts for `quest_notify.notify_failures` (after commit). `fail_reason VARCHAR(20)` ∈ `FAIL_REASONS` (timeout, condition, dialogue, admin, abandoned, party_left, party_disbanded); `PENALISING_REASONS` drive retake cooldown / final failure. Condition texts use prefix `TEXT_CONDITION_PREFIX = «Провал: »` (stripped by `reason_text`; message «Задание провалено: {reason}»). Precedent for a player-triggered fail of a whole party run: `crud._apply_fail_effect` (dialogue) = `quest_party.run_rows(cq)` + `fail_rows(..., REASON_DIALOGUE, text)`. Frontend `QUEST_FAIL_REASON_LABELS` (`types/quests.ts:598-615`).

### 6. Journal rendering
`QuestDetail.tsx:334-383` maps `quest.objectives`: check/circle + description + counter, `objectiveHint(obj)` line (uses `obj.params`), deliver hint, `ProgressBar`. `quest.id` = `character_quest_id`. Refresh: `QuestsTab` listens to `QUEST_UPDATED_EVENT`. A riddle input fits as an extra line under the objective (same `pl-[21px]` indent). Admin progress panel ticks only `custom` (`QuestProgressPanel.tsx:386`).

### Risks
- **Answer leak through the journal** (`_objective_state` params verbatim) → must whitelist params per type there, and keep cards param-free.
- **Brute force** on unlimited riddles → nginx zone + app min interval per objective run.
- **Party race / attempt multiplication** (each member has own progress row) → attempts must be claimed on ONE canonical row of the run.
- **Admin edits** of riddle answers count as a goal change today → would reset solved riddles; needs a riddle exception.
- **Read text → pages**: FEAT-223 not deployed, so the contract can still change cleanly; locations tests/fixtures reference `items.read_text`.
- `items` table: only TEXT/JSON DDL (MySQL 8.0 image — ADD/DROP COLUMN are INSTANT on 8.0.29+).

---

## 3. Architecture Decision (filled by Architect — in English)

Services: **inventory-service** (pages), **locations-service** (pages in the read endpoint, riddle objective, answer
route), **api-gateway** (rate limit), **frontend**. No new permission, no new inter-service HTTP call, no env change.

### 3.1 Core decisions

| # | Decision |
|---|---|
| D1 | **Pages column.** inventory migration `040_item_read_pages`: `items.read_pages JSON NULL` = `[{"title": str\|null, "text": str}]`, canonical. Backfill: every non-blank `read_text` → pages (one page; a text > 3000 chars is split at the last `\n\n`/`\n`/space before 3000, hard cut otherwise). Then **drop `items.read_text`** — it was never deployed (FEAT-223 uncommitted), so keeping a dead twin column is worse than one source of truth; MySQL 8.0 ADD/DROP COLUMN is INSTANT. Downgrade: re-add `read_text TEXT`, fill = pages joined (`title\n\ntext`, pages separated by `\n\n`), clipped to 5000, drop `read_pages`. Idempotent column checks as in 039. Backward compatibility rule everywhere: *old single text = a book of one page* (done by the backfill). |
| D2 | **Page limits.** `READ_PAGES_MAX = 50`, `READ_PAGE_TEXT_MAX = 3000`, `READ_PAGE_TITLE_MAX = 120`. Normaliser `normalize_read_pages(value)`: None → None; each page: title strip (blank → null), text strip; a page with blank text **and** blank title is dropped; a page with a title but blank text → 422 «Страница N: нет текста»; result `[]` → None. Errors (Russian, 1-based page numbers): «Не больше 50 страниц», «Страница N: текст длиннее 3000 символов», «Страница N: заголовок длиннее 120 символов». Stored verbatim (plain text, never HTML). |
| D3 | **inventory API.** `ItemCreate.read_text` → replaced by `read_pages: Optional[List[ReadPageIn]]` (partial PUT keeps pages when the key is not sent; explicit `null`/`[]` clears). `Items.has_read_text` property = any page with text (**public flag name kept**: `has_read_text` stays in every public/internal `Item` payload, no page content there). `ItemAdminRead.read_pages`. Narrow route renamed `PUT /inventory/admin/items/{item_id}/read-pages` (`items:update`, body `{read_pages}`, `extra=forbid`) → `{item_id, read_pages, has_read_text}`; the `/read-text` route is removed (never deployed; only our quest editor used it). |
| D4 | **Read endpoint** (`GET /locations/quests/items/{item_id}/read`) — same auth / bag / no-oracle rules. Response: `text`/`text_is_description` replaced by `pages: [{title, text}]` (≥1) + `text_is_description`; `read_pages` parsed defensively (`_parse_json`, non-list / bad entries skipped, text clipped to 3000) — empty → one page from `description` (`text_is_description: true`) → else one page «Текст не разобрать.». New `active_riddles: [RiddleStateRead + character_quest_id]` (D12) = open riddle objectives of the character's **active** row of the item's linked quest in its current stage (empty list otherwise). `has_read_text` in locations `get_item_infos` (crud 7347) reads `read_pages`. Add `response_model=schemas.ItemReadView` (updated) so the shape is enforced. |
| D5 | **Riddle objective** `objective_type = 'riddle'` («Ответить на загадку»). target_id NULL (not in TARGET sets), `target_count` forced to 1 by the schema validator, never advanced by events (add to `QUEST_EVENTS_IGNORED`; no event type maps to it), allowed in party quests and on any stage. Params (`QUEST_OBJECTIVE_PARAM_KEYS['riddle'] = {question, answers, max_attempts, cooldown_minutes, fail_on_exhaust}`), validated in a `riddle` branch of `validate_objective_params`: `question` optional str ≤ `RIDDLE_QUESTION_MAX = 1000` (strip, blank dropped); `answers` required list 1..`RIDDLE_ANSWERS_MAX = 20` of str ≤ `RIDDLE_ANSWER_MAX = 200`, stored trimmed as entered, de-duplicated by normalised form, an answer normalising to `''` → 422 «Ответ «…» пустой после очистки»; `max_attempts` int 1..100 or absent (= unlimited); `cooldown_minutes` int 1..10080 or absent (= none); `fail_on_exhaust` bool, default false, only with `max_attempts` (422 «Провал при исчерпании попыток — только при ограниченном числе попыток»). |
| D6 | **Normalisation** `schemas.normalize_riddle_answer(s)` (shared by admin save + check): `unicodedata.normalize('NFKC')` → `casefold()` → `ё→е` → collapse any whitespace run to one space → strip, then repeatedly strip leading/trailing characters whose Unicode category starts with `P` (punctuation, incl. «»„“"'!?.,…—) or whitespace. Inner punctuation is kept («мост-ловушка» ≠ «мост ловушка»). Correct iff `normalize(input)` ∈ `{normalize(a) for a in answers}`. |
| D7 | **Answers never leave the server for players.** New `schemas.public_objective_params(objective_type, params)` whitelists per type: riddle → **None** (the riddle's public data goes through the dedicated `riddle` block, D12); other types unchanged. Applied in `crud._objective_state` (the only player path that exposes params: `/quests/active`). Quest cards stay param-free (`_quest_cards` builds explicit dicts) — add a code comment + QA test that guards it. Answers / guesses are never logged (log only cq id, objective id, correct bool). Admin `QuestRead` keeps full params (admin only). |
| D8 | **Attempts storage** — columns on the progress row (no new table): locations migration `071_riddle_attempts` (`down_revision='070_quest_assignments'`): `character_quest_progress.attempts_used INT NOT NULL DEFAULT 0`, `last_attempt_at DATETIME NULL`. Idempotent; downgrade drops both. Models with `server_default`. |
| D9 | **Party = one shared counter.** The answer route resolves `targets = quest_party.progress_mirror_rows(progress_id)` (solo → itself). The **claim row** = `targets[0]` (lowest cq id — every member claims the same row, so two members cannot both spend «the last» attempt). Attempt claim = one conditional UPDATE on the claim row: `SET attempts_used = attempts_used + 1, last_attempt_at = :now WHERE id = :claim AND is_completed = 0 AND (:max IS NULL OR attempts_used < :max) AND (last_attempt_at IS NULL OR last_attempt_at <= :cutoff)`, where `cutoff = now − max(cooldown_minutes, RIDDLE_MIN_INTERVAL_SECONDS = 5 s)`. rowcount 0 → re-read and answer 409/429 (D10). After a claim the same `attempts_used/last_attempt_at` are copied to the other targets (display consistency). Party state is synced first (`quest_party.sync_character_runs`, as `update_quest_progress` does); an actor no longer in `targets` → 404. |
| D10 | **Answer route** `POST /locations/quests/{character_quest_id}/objectives/{objective_id}/answer`, body `RiddleAnswerRequest{character_id: conint(ge=1), answer: constr(strip_whitespace=True, min_length=1, max_length=200)}` (`extra=forbid`). Order: `get_current_user_via_http` → `verify_character_ownership` (403) → `_refresh_quests` (lazy fails) → party sync → lookup: cq `id = :cq AND character_id = :c AND status='active'` + not overdue, objective `id = :o AND quest_id = cq.quest_id AND objective_type='riddle'` + `STAGE_SCOPE_SQL` → else **404 `MSG_RIDDLE_NOT_FOUND` «Загадка не найдена»** (one text for foreign cq / inactive quest / other stage / not a riddle — no oracle) → solved → 409 «Загадка уже разгадана» → exhausted → 409 «Попытки закончились» → claim (D9) failing on time → **429** `MSG_RIDDLE_TOO_SOON` «Следующая попытка — после {HH:MM (МСК)}» (detail only; `retry_at` also exposed in the journal state) → compare (D6). **Correct**: `SQL_ADVANCE_PROGRESS(inc=1, target=1)` on every target, `_advance_stages_of(opened)` in the same transaction, commit, after commit `quest_notify.notify_transitions` (objective done / ready / stage — existing collector rows via `_progress_transition`). **Wrong** and `attempts_used == max_attempts` and `fail_on_exhaust` → `quest_failure.fail_rows(run_rows ∪ {cq}, REASON_CONDITION, TEXT_CONDITION_PREFIX + «Загадка не разгадана»)` in the same transaction (penalising: cooldown / final retake rules apply; message «Задание провалено: Загадка не разгадана»), commit, `notify_failures`. No activity-lock / post / location check (answering is like reading). |
| D11 | **Answer response** `RiddleAnswerResponse{correct: bool, detail: str, attempts_used: int, attempts_left: Optional[int] (None = unlimited), retry_at: Optional[datetime UTC] (next allowed attempt when a cooldown applies, else None), quest_failed: bool}`. `detail`: «Верно!» / «Неверно» / «Неверно. Попытки закончились» / «Задание провалено: Загадка не разгадана». A wrong answer carries **nothing** about the answer (no length, no distance, no «почти»); the response for a wrong guess is identical whatever the guess. |
| D12 | **Riddle state for the player** `RiddleStateRead{question: Optional[str], max_attempts: Optional[int], attempts_used: int, attempts_left: Optional[int], cooldown_minutes: Optional[int], retry_at: Optional[datetime], fail_on_exhaust: bool, exhausted: bool}` — `ObjectiveProgressRead.riddle: Optional[RiddleStateRead]` (None for other types; `params` None for riddles). Built in `_objective_state` from the params + two new columns appended to `_objective_rows` (`cqp.attempts_used`, `cqp.last_attempt_at` as columns 11, 12 — existing index users unaffected). `retry_at = last_attempt_at + max(cooldown, 5 s)` only when in the future and the riddle is open. |
| D13 | **Admin.** Moderator tick (`POST /admin/quests/progress/{progress_id}`, `quests:progress`) accepts `riddle` too (message «Вручную отмечаются только задачи «Особое» и «Загадка»») — rescue for an exhausted riddle without fail. `AdminProgressObjectiveRead += attempts_used` (riddles; 0 otherwise). `_sync_quest_objectives`: for a riddle that stays a riddle, a params change (answers / question / limits) is **not** a goal change — solved stays solved, attempts kept; a type change resets progress **and** attempts (reset SQL also zeroes `attempts_used`, `last_attempt_at`). `quest_admin_warnings` (info): «Загадка без текста вопроса — убедитесь, что вопрос есть в записке, книге или диалоге». |
| D14 | **Riddle in the book.** `ItemReadModal` shows `active_riddles` (D4) under the quest section with the same `RiddleAnswerForm` as the journal; answering there uses the same route. Cheap — one SQL on the read path. |

### 3.2 DB changes

**inventory-service — `040_item_read_pages.py`** (`revision='040_item_read_pages'` (19 chars), `down_revision='039_item_read_text'`):
```sql
ALTER TABLE items ADD COLUMN read_pages JSON NULL;           -- if missing
-- python backfill: SELECT id, read_text FROM items WHERE read_text IS NOT NULL → split (D1) → UPDATE read_pages
ALTER TABLE items DROP COLUMN read_text;                     -- if present
-- downgrade: ADD read_text TEXT NULL; fill from read_pages (joined, ≤5000); DROP read_pages
```
**locations-service — `071_riddle_attempts.py`** (`down_revision='070_quest_assignments'`):
```sql
ALTER TABLE character_quest_progress ADD COLUMN attempts_used INT NOT NULL DEFAULT 0;
ALTER TABLE character_quest_progress ADD COLUMN last_attempt_at DATETIME NULL;
-- downgrade: drop both (riddle objectives then fall back to admin ticks; documented)
```
Deploy both with the frontend (locations reads `items.read_pages` by SQL). photo-service mirrors: unaffected.

### 3.3 API contracts

**inventory** (Pydantic v1)
- `ReadPageIn{title: Optional[str], text: str}`; `ItemCreate.read_pages: Optional[List[ReadPageIn]]` (validator D2 on the whole list). `ItemAdminRead.read_pages: Optional[List[ReadPageOut]]`. Public `Item.has_read_text` unchanged.
- `PUT /inventory/admin/items/{item_id}/read-pages` — `items:update`; body `{"read_pages": [{"title": "Глава I", "text": "…"}] | null}` → 200 `{"item_id": 812, "read_pages": [...], "has_read_text": true}`; 404 «Предмет не найден»; 422 D2 messages.

**locations — player**
- `GET /locations/quests/items/{item_id}/read?character_id=` → 
```json
{ "item_id": 812, "item_name": "Дневник алхимика", "item_image": "https://…",
  "pages": [{"title": "Глава I", "text": "…"}, {"title": null, "text": "…"}],
  "text_is_description": false, "consume_item": true, "bag_hint": "Записка уйдёт в задание",
  "quest": { "...": "card as FEAT-223" },
  "active_riddles": [{ "character_quest_id": 55, "objective_id": 301, "description": "Назовите пароль",
                       "question": "Что сильнее…", "max_attempts": 3, "attempts_used": 1, "attempts_left": 2,
                       "cooldown_minutes": 10, "retry_at": null, "fail_on_exhaust": true, "exhausted": false }] }
```
- `POST /locations/quests/{character_quest_id}/objectives/{objective_id}/answer` — body `{"character_id": 7, "answer": "Время"}` → 200 `{"correct": false, "detail": "Неверно", "attempts_used": 2, "attempts_left": 1, "retry_at": "2026-12-13T18:40:00Z", "quest_failed": false}`. Errors: 401, 403 (not owner), 404 «Загадка не найдена», 409 «Загадка уже разгадана» / «Попытки закончились», 422 (blank / >200 / extra keys), 429 (app throttle «Следующая попытка — после …» or nginx). `{character_quest_id}` = the journal entry `id`.
- `GET /locations/quests/active` — `objectives[].riddle` (D12); `params` of riddle objectives = null.

**locations — admin**: `QuestObjectiveCreate` accepts `objective_type='riddle'` + params D5 (target_count forced 1); `QuestRead` returns full params; progress panel `attempts_used`; tick allowed for riddles.

### 3.4 Security
- **Auth**: answer — `get_current_user_via_http` + `verify_character_ownership`; read — unchanged (owner/staff). Admin — existing deps (`get_admin_user`, `items:update`, `quests:progress`).
- **Secrecy**: answers only in `quest_objectives.params`; stripped by `public_objective_params` in the journal; cards have no params; the answer response never echoes or hints. No logging of answers/guesses.
- **Brute force**: nginx `riddle_limit` per IP **6r/m burst 4 nodelay** (429) on `^/locations/quests/[0-9]+/objectives/[0-9]+/answer$` (dev + prod, before `/locations/`); app: ≥5 s between attempts per objective run + author cooldown + optional attempt cap, all atomic in one UPDATE (D9).
- **Scope**: only the caller's active, not overdue row; only the current stage; one 404 for every «not yours / not here».
- **Input**: answer ≤200, stripped, non-empty; pages D2; riddle params D5; parameterised SQL only. Texts rendered as plain text (`whitespace-pre-wrap`), never `dangerouslySetInnerHTML`.

### 3.5 Backend internals
- inventory: `schemas.py` (`READ_PAGES_*`, `ReadPageIn/Out`, `normalize_read_pages`, `ItemCreate`, `ItemAdminRead`, `ItemReadPagesUpdate/Response`), `models.py` (`read_pages = Column(JSON)`, `has_read_text`), `main.py` (route rename; create/update unchanged except field), migration 040, docs.
- locations: `schemas.py` (type + keys + riddle constants + `normalize_riddle_answer` + `public_objective_params` + `RiddleStateRead`, `RiddleAnswerRequest/Response`, `ObjectiveProgressRead.riddle`, `AdminProgressObjectiveRead.attempts_used`, `ItemReadView` pages/active_riddles, read page constants mirrored); new `app/quest_riddles.py` (`riddle_state(params, attempts_used, last_attempt_at, is_completed, now)`, `answer_riddle(session, character_id, cq_id, objective_id, answer) -> (response, transitions, failures)`, `active_riddles_for(session, character_id, quest_id)`); `crud.py` (`_objective_rows` +2 columns, `_objective_state` whitelist + riddle block, `QUEST_EVENTS_IGNORED`, `_sync_quest_objectives` riddle rule + attempts reset, `set_custom_objective_progress` accepts riddle, admin progress attempts, warning, `get_item_infos` read_pages); `quest_sources.read_item` pages + `active_riddles`; `main.py` route + `response_model`; models + migration 071; `docs/services/locations-service.md`.

### 3.6 Frontend
Rules: TS, Tailwind only, no `React.FC`, DS §16 parchment for in-world text and dark UI for controls, 360px+, every API error toast/inline in Russian.
- **Types/API**: `types/quests.ts` — `ReadPage`, `ItemReadView.pages / active_riddles`, `RiddleState`, `QuestObjective.riddle`, `QuestObjectiveParams` += `question, answers, max_attempts, cooldown_minutes, fail_on_exhaust`, `RiddleAnswerResponse`; `api/questSources.ts` `answerRiddle(cqId, objectiveId, characterId, answer)`; `api/items.ts` `setItemReadPages` (replaces `setItemReadText`), item admin type `read_pages`.
- **`ItemReadModal` → book**: one `book-page` sheet showing page N (title as `lore-heading`, text `lore-body whitespace-pre-wrap`), footer in the dark UI: «‹ Назад», «Стр. N из M», «Вперёд ›» (hidden when M = 1), keyboard ←/→, horizontal swipe (pointer/touch Δx > 50 px), short framer-motion page fade/slide (DS §12 presets). Quest section appears **on the last page**; when M > 1 and a quest/riddle exists, a «Задание» button in the footer jumps to the last page. `active_riddles` → `RiddleAnswerForm` under the quest section. Mobile: fullscreen modal, buttons ≥40px touch targets. Optional `md:` two-page spread is **not** required (one page keeps long pages readable).
- **`RiddleAnswerForm`** (new, `components/ProfilePage/QuestsTab/RiddleAnswerForm.tsx`): question (if any, italic), input (maxLength 200, Enter submits) + «Ответить», «Попыток осталось: N» / «Без ограничения попыток», cooldown countdown until `retry_at` (button disabled), «Попытки закончились» state, warning line «При исчерпании попыток задание провалится» when `fail_on_exhaust`. On result: toast «Верно!» (success) / «Неверно» (error), dispatch `QUEST_UPDATED_EVENT`, refetch; on 429/409/404 show `apiErrorMessage`.
- **Journal**: `QuestDetail.tsx` — for `objective_type === 'riddle'` and not done, render `RiddleAnswerForm` under the objective; `questModel.ts` label «Загадка»; `QuestFailedList` needs nothing (reason `condition`).
- **Admin**: new `components/ItemsAdminPage/ReadPagesEditor.tsx` (list of pages: title input ≤120, textarea ≤3000 with counters, «↑ / ↓» reorder, «Удалить», «+ Страница» up to 50, empty state «Нет текста для чтения»); used by `ItemForm.tsx` (field `read_pages`, sent only when changed, explicit null clears) and `QuestSourceItemsField.tsx` (per item: collapsed «N стр.» + «Изменить» → the same editor, saved via `setItemReadPages`). `QuestEditor.tsx` `OBJECTIVE_TYPES` += `{riddle, 'Ответить на загадку'}` + hint («Игрок вводит ответ в журнале (или в записке, если задание из неё). Ответ сравнивается без учёта регистра, ё/е, лишних пробелов и знаков по краям. Ответы игрокам не показываются.»); target count input hidden for riddle (fixed 1). `ObjectiveParamsEditor.tsx` riddle block: «Вопрос» textarea ≤1000, «Правильные ответы» list (add/remove, ≥1, ≤20, each ≤200), «Попыток» number (empty = без ограничения), «Откат между попытками, мин» (empty = нет), checkbox «Провал задания при исчерпании попыток» (disabled without attempts); `hasObjectiveParams/defaultObjectiveParams ({answers: ['']})/objectiveParamsProblem/cleanObjectiveParams` extended. `QuestProgressPanel.tsx` — tick allowed for riddles, shows «Попыток: N».
- Document any new class in `docs/DESIGN-SYSTEM.md` §16 (book pager pattern).

### 3.7 Data flow
```
Read book: «Прочитать» → GET /locations/quests/items/{i}/read → bag check → items.read_pages|description (SQL)
           → quest card + active_riddles (character's active row of the linked quest, current stage)
Answer:    RiddleAnswerForm → POST /locations/quests/{cq}/objectives/{o}/answer  (nginx riddle_limit)
           → ownership → _refresh_quests → party sync → row/stage lookup (404) → solved/exhausted (409)
           → atomic claim on the run's lowest row (429 on cooldown) → normalise + compare
             correct → SQL_ADVANCE_PROGRESS on all run rows → stage advance → commit → notify_transitions
             wrong + exhausted + fail_on_exhaust → fail_rows(run, condition, «Загадка не разгадана») → commit → notify_failures
Journal:   GET /quests/active → _objective_state → params whitelisted (riddle → null) + riddle state
```

---

## 4. Tasks (filled by Architect — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 | **Backend inventory: read pages.** Migration 040 (add JSON, backfill with split, drop `read_text`; reversible), model `read_pages` + `has_read_text`, schemas D2/D3 (`ReadPageIn/Out`, `normalize_read_pages`, `ItemCreate.read_pages`, `ItemAdminRead`), route `PUT /admin/items/{id}/read-pages` (remove `/read-text`), update `docs/services/inventory-service.md`. Do NOT run git commit / push. | Backend Developer | DONE | `services/inventory-service/app/alembic/versions/040_item_read_pages.py` (new), `app/models.py`, `app/schemas.py`, `app/main.py`, `docs/services/inventory-service.md` | — | `py_compile`; MySQL `upgrade head` / `downgrade -1` / `upgrade head` OK, a local item with `read_text` becomes one page and comes back on downgrade; public payloads have `has_read_text` and no pages; partial PUT keeps pages; 51 pages / 3001 chars / 121-char title → 422 with Russian text; route 403 without `items:update`. |
| 2 | **Backend locations: pages + riddles.** Migration 071 + models; schemas (D5, D6, D7, D11, D12, `ItemReadView`); `quest_riddles.py`; answer route (D9, D10); `_objective_rows/_objective_state` whitelist + riddle state; `QUEST_EVENTS_IGNORED`; `_sync_quest_objectives` riddle rule + attempts reset; tick for riddles + `attempts_used` in admin progress; warning; `get_item_infos` + `read_item` pages + `active_riddles` + `response_model`; update `docs/services/locations-service.md`. Never log answers. Do NOT run git commit / push. | Backend Developer | DONE | `services/locations-service/app/alembic/versions/071_riddle_attempts.py` (new), `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/quest_riddles.py` (new), `app/quest_sources.py`, `app/main.py`, `app/tests/quest219_sqlite.py` (items fixture `read_pages`), `docs/services/locations-service.md` | #1 (contract of `items.read_pages`; may run in parallel on SQLite) | `py_compile`; migration up/down/up on MySQL; existing locations suite green (incl. FEAT-223 tests adapted to pages); answer flow per §3.3 works solo and in a party; no `answers` key in any `/quests/active` body. |
| 3 | **Nginx rate limit** for the answer route: zone `riddle_limit` 6r/m (burst 4, nodelay, 429) + regex location `^/locations/quests/[0-9]+/objectives/[0-9]+/answer$` before the `/locations/` prefix block, in **both** `nginx.conf` and `nginx.prod.conf`, with the comment style of `npc_action_limit`. Do NOT run git commit / push. | DevSecOps | DONE | `docker/api-gateway/nginx.conf`, `docker/api-gateway/nginx.prod.conf` | — | `nginx -t` passes in the gateway container (dev); the 6th rapid POST from one IP gets 429 (1 + burst 4 pass); other `/locations/quests/...` routes unaffected. |
| 4 | **Frontend player: book + riddle input.** Types/API (§3.6); `ItemReadModal` pager (buttons, N/M, keys, swipe, quest on the last page, «Задание» jump, `active_riddles`); `RiddleAnswerForm`; `QuestDetail` riddle line; `questModel` label. Read DESIGN-SYSTEM §12/§16 first; document a new class/pattern in §16. Do NOT run git commit / push. | Frontend Developer | DONE | `src/types/quests.ts`, `src/api/questSources.ts`, `src/components/ProfilePage/InventoryTab/ItemReadModal.tsx`, `src/components/ProfilePage/QuestsTab/RiddleAnswerForm.tsx` (new), `.../QuestsTab/QuestDetail.tsx`, `.../QuestsTab/questModel.ts`, (`src/index.css`, `docs/DESIGN-SYSTEM.md`) | #2 (contract; may start on mocks) | `npx tsc --noEmit` + `npm run build` pass in the container; no `React.FC`/SCSS; a 3-page book pages forward/back by buttons, arrows and swipe at 360px without horizontal scroll; quest card on the last page; riddle answer shows right/wrong/cooldown/exhausted/failed states with Russian messages; journal refreshes after an answer. |
| 5 | **Frontend admin: page editor + riddle params.** `ReadPagesEditor` (add/remove/reorder, counters, limits) in `ItemForm` and `QuestSourceItemsField` (`setItemReadPages`); `QuestEditor` riddle type + hint + fixed count; `ObjectiveParamsEditor` riddle block + helpers; `QuestProgressPanel` riddle tick + attempts. Do NOT run git commit / push. | Frontend Developer | DONE | `src/components/ItemsAdminPage/ReadPagesEditor.tsx` (new), `.../ItemsAdminPage/ItemForm.tsx`, `src/components/AdminNpcsPage/QuestSourceItemsField.tsx`, `.../AdminNpcsPage/QuestEditor.tsx`, `.../AdminNpcsPage/ObjectiveParamsEditor.tsx`, `.../AdminNpcsPage/QuestProgressPanel.tsx`, `src/api/items.ts`, `src/types/quests.ts` | #1, #2 (parallel with #4; coordinate `types/quests.ts`) | `tsc` + `build` pass; an admin creates a 3-page book (reorder works, limits enforced client-side and server 422 shown), the item form keeps pages when untouched; a riddle objective with 2 answers, 3 attempts, cooldown and fail flag saves and reloads; 360px OK. |
| 6 | **QA tests (backend).** inventory `test_item_read_pages.py`: migration-shaped model, D2 limits/normalisation, public payloads w/o pages, admin round-trip, route auth 403, partial PUT keeps pages, backfill split helper. locations `test_quest_riddles.py` (+ `_qa.py`) on SQLite: **leakage** — `answers` absent from `/quests/active`, NPC quest list, board cards, item read (`quest` + `active_riddles`), discoveries, GM offers, turn-in offers, answer responses (wrong/correct/429/409); **security** — foreign character 403, foreign cq / inactive / failed / completed / overdue / other-stage / non-riddle objective → same 404, answer >200 / blank / extra key 422, brute force: second attempt inside 5 s → 429, cooldown → 429 with no attempt spent, attempts cap → 409, SQL-injection / XSS strings as answers handled verbatim; **normalisation** — case, ё/е, inner spaces, edge punctuation «»!?…, inner hyphen kept, NFKC; **party** — member answers → all rows completed, shared attempt counter (two members cannot exceed max), left member → 404; **fail on exhaust** — last wrong answer fails the whole run with reason `condition` + text «Провал: Загадка не разгадана», retake cooldown applies, without the flag the quest stays active; **admin** — riddle params validation (answers required, fail flag needs attempts, limits), target_count forced 1, answer edit keeps solved progress, type change resets attempts, moderator tick of a riddle; stage advance after a correct answer; **books** — read returns pages / description fallback / «Текст не разобрать.», bag no-oracle unchanged. Regression: full FEAT-218..224 suites green. | QA Test | DONE | `services/inventory-service/app/tests/test_item_read_pages.py` (new; adapt `test_item_read_text.py`), `services/locations-service/app/tests/test_quest_riddles.py` (new), `.../tests/test_quest_riddles_qa.py` (new), `.../tests/quest219_sqlite.py`, adapt `test_quest_sources_*.py` | #1, #2 | All new tests pass; full inventory + locations suites pass in containers; each D-rule with a server effect has ≥1 test. |
| 7 | **Review.** Migrations up/down (inventory 040, locations 071), py_compile, both pytest suites, `tsc` + `build`, nginx -t, CLAUDE.md frontend rules, §3.4 checklist; grep every player payload for `answers`. Live: admin makes a 3-page book item opening a quest with a riddle (2 attempts, fail flag) → player reads (pages, swipe at 360px) → takes → wrong answer (attempts left, cooldown) → correct answer in the book and in the journal (objective done, turn-in) → second run: exhaust → quest failed «Загадка не разгадана»; party run: a member answers for all; network tab shows no answers; zero console / 500 errors. | Reviewer | DONE | all | #1–#6 | Checklist passed with live verification. |

### Defaults applied (for the PM report; cheap to change)
- `items.read_text` is replaced by `items.read_pages` (FEAT-223 is not deployed, so no prod data migrates; local notes become one-page books).
- Party riddles share one attempt counter for the whole party; min 5 s between attempts always; nginx 6 answers/min per IP.
- Riddle failure uses the existing «условие провала» reason (retake cooldown / final-failure rules of the quest apply).
- A moderator can tick a riddle by hand; editing answers does not reset already solved riddles.
- The book shows one page at a time on all screens (no two-page spread).

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS

#### Scope
FEAT-225 tasks 1–6 (inventory 040 + read pages, locations 071 + riddles + answer route, nginx `riddle_limit`,
player book + `RiddleAnswerForm`, admin `ReadPagesEditor` + riddle params, QA). The uncommitted FEAT-222/223/224
work in the same tree was regression-checked through the full suites, `tsc`/build and the live flows below.

#### Correctness vs §1/§3
- **Secrecy (D7/D11):** riddle params are stripped in the only player path that carries params
  (`crud._objective_state` → `public_objective_params`); quest cards are explicit param-free dicts; `ItemReadView`
  has `response_model` with `ActiveRiddleRead` (no answers); the answer response never echoes the guess; the only
  log line carries ids + verdict. Live: `/quests/active` and `/quests/items/1190/read` bodies contain neither the
  answers nor an `answers` key.
- **Attempt claim (D9/D10):** single conditional UPDATE on the run's lowest row (`is_completed = 0`, cap,
  `last_attempt_at <= now − max(cooldown, 5 s)`); rowcount 0 → rollback + re-read → 409 solved / 409 exhausted /
  429 with the next time; no attempt spent on 429 (verified live: 429 left `attempts_used` at 1). Party: shared
  counter on `targets[0]`, copied to the other rows; correct → `SQL_ADVANCE_PROGRESS` on every run row +
  `_advance_stages_of` in the same transaction, notifications after commit. Fail-on-exhaust → `fail_rows(run ∪ cq,
  condition, «Провал: Загадка не разгадана»)`.
- **Admin edits (D13):** riddle→riddle params change is not a goal change; any goal change also zeroes
  `attempts_used`/`last_attempt_at`; manual tick allowed for `riddle`; `attempts_used` in the admin panel.
- **Events (D5):** `riddle` in `QUEST_EVENTS_IGNORED`.
- **Pages (D1–D4):** normaliser limits/messages match the spec; partial PUT keeps pages; defensive
  `parse_read_pages` on the locations side; description / «Текст не разобрать.» fallbacks. Migration 040
  backfill splits > 3000 at blank line / newline / space, downgrade joins and clips to 5000, idempotent column
  checks; 071 idempotent, downgrade turns riddles into `custom` and drops params (answers) — documented.
- **Security:** answer route = JWT + `verify_character_ownership` (403) + uniform 404 «Загадка не найдена»;
  `RiddleAnswerRequest` strip/1..200/`extra=forbid`; parameterised SQL only. nginx `riddle_limit` 6r/m burst 4
  nodelay 429 in **both** configs, regex anchored on `/quests/<id>/objectives/<id>/answer$`, placed before the
  `/locations/` prefix and not overlapping `/locations/quests/internal/` or the `npc_action_limit` regex.
- **Frontend rules:** new/changed files are TS, Tailwind only (no SCSS), no `React.FC`; DS §16 parchment for
  in-world text, dark UI for controls; Russian messages; nginx 429 (HTML body, no JSON) handled with
  «Слишком часто — подождите немного»; 404/409/429 trigger a journal refresh. Book pager documented in DS §16.

#### Fixes applied by the reviewer
| # | File | Change |
|---|------|--------|
| 1 | `services/locations-service/app/crud.py` (`update_quest_progress`) | Internal `POST /quests/internal/progress/update` no longer matches `riddle` objectives (`AND qo.objective_type <> :riddle` → 404 «Прогресс квеста не найден»). No caller of this route exists in any service (grep), so the guard is safe; it closes the «internal caller solves a riddle» gap QA reported. |
| 2 | `services/locations-service/app/tests/test_quest_riddles_qa.py` | `TestEventsNeverAdvance.test_internal_progress_update_refuses_a_riddle` — riddle refused (None, progress untouched), a sibling `custom` objective of the same quest still advances. |
| 3 | `docs/services/locations-service.md` | Riddle section notes the internal-route refusal. |
| 4 | `docs/ISSUES.md` | Pre-existing LOW issue (see below). |

#### Automated Check Results
- [x] `py_compile` (all FEAT-225 backend files + migrations + tests) — PASS
- [x] `pytest` locations-service, full suite in `python:3.10-slim`, `--asyncio-mode=auto` — PASS: 5082 passed, 3 skipped, 2 failed — both failures are source-inspection tests (`TestOrderGuard.test_every_progress_write_uses_the_shared_statement`, `TestEmittersQA.test_finalizer_emits_gather_events_after_its_commit`) that broke only because fix #1 edited `crud.py` while the 23-min run was in progress (`inspect.getsource` read the shifted file); both files re-run after the edit: 242 passed, 3 skipped
- [x] `pytest` locations-service targeted rerun after fix #1 (riddles, riddles QA, party, party QA, rework core, stages, stage engine, internal auth) — PASS (366 passed)
- [x] `pytest` inventory-service, full suite — PASS (2715 passed)
- [x] `npx tsc --noEmit` (frontend container) — PASS (exit 0)
- [x] `vite build` (frontend container, `--max-old-space-size=6144`, out to /tmp) — PASS
- [x] `nginx -t` in `api-gateway` (dev config, `riddle_limit` loaded) — PASS
- [x] `docker compose config -q` — PASS

#### Live Verification Results (Chrome, http://localhost, admin + character 761 «Аэлис»)
- **Admin item pages** (`/admin/items`, item 1189): added a 4th page, moved it up, saved → DB order
  1-2-new-3; reload shows 4 pages; removed it, saved → original 3 pages restored.
- **Admin riddle objective** (quest 990046 via item 1190 «Задание» tab): new «Ответить на загадку» with question,
  2 answers, 3 attempts, cooldown 1 min, fail flag (checkbox enabled only once attempts set); count input hidden;
  saved («Квест обновлён»), DB `target_count = 1`, params as entered; reopened — all fields restored. The other
  riddle's progress was not reset.
- **Progress panel:** «Попыток: 3» shown; «Отметить выполненной» on the exhausted riddle → «Выполнено — снять».
- **Journal:** wrong ×3 on a 3-attempt riddle without fail flag → «Неверно», «Попыток осталось 2 из 3», 5 s
  countdown, then «Неверно. Попытки закончились» + «Попытки закончились», quest stays active. Wrong answer on the
  cooldown riddle → «Следующая попытка через 01:00». Direct POSTs: during cooldown 429 «Следующая попытка — после
  20:16 (МСК)» (no attempt spent), exhausted 409 «Попытки закончились», foreign cq/objective 404 «Загадка не
  найдена». Correct «  ВРЕМЯ!!» in the journal of quest 990047 at 360 px → «Верно!», objective 1/1, «Сдать задание».
- **Book:** item 1190 opens 1/3; ArrowRight → 2/3; «Вперёд» → 3/3 with quest card + both riddles; correct
  «  «СЛОВО»!  » answered in the book → «Верно!» toast + «Цель выполнена» notification, form disappears.
  At 360 px (same-origin iframe): no horizontal scroll (scrollWidth ≤ clientWidth), swipe left/right → 2/3 / 1/3,
  «Задание» jumps to 3/3.
- **Network/console:** journal + read responses 200, no answers in any player body; zero console errors.

#### Pre-existing issues noted
- `index.css` base reset `* { border: none }` sets `border-style: none` on every element, so Tailwind `border`
  utilities draw nothing app-wide (live: 0 of 74 `.border` elements on `/admin/items` have a visible border;
  the ↑/↓ buttons and page cards of `ReadPagesEditor` are affected but remain usable — 36×36 hit area,
  readable labels). Added to `docs/ISSUES.md` (LOW). Not caused by FEAT-225.

#### Notes (non-blocking)
- Local test data changed during the live run (quest 990046 got an extra riddle objective 990069; progress rows
  of cq 990066/990067 were reset and then solved/ticked). Local DB only.
- An exhausted (not solved) riddle stays listed in the book's `active_riddles` with «Попытки закончились» — this
  matches D4 ("not solved") and gives the reader the state; fine.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-13 — PM: фича создана по просьбе пользователя («добавляй оба отдельным этапом»): постраничные книги + цель «Ответить на загадку». Старт после FEAT-224.
[LOG] 2026-12-13 20:10 — Analyst: начал анализ: read_text (inventory 039, locations read_item, ItemReadModal), типы целей, прогресс и party-зеркалирование, лимиты nginx, провалы
[LOG] 2026-12-13 20:40 — Analyst: анализ завершён, затронуто 4 зоны (inventory, locations, api-gateway, frontend); найдена точка утечки — params целей отдаются в журнал как есть (_objective_state)
[LOG] 2026-12-13 20:45 — Architect: начал проектирование
[LOG] 2026-12-13 21:20 — Architect: спроектировано 7 задач, 2 миграции (inventory 040 read_pages, locations 071 попытки), 1 новый и 2 изменённых API-контракта; статус IN_PROGRESS
[LOG] 2026-12-13 18:13 — DevSecOps: задача 3 готова — зона riddle_limit (6 r/m, burst 4, nodelay, 429) и regex-локация ^/locations/quests/[0-9]+/objectives/[0-9]+/answer$ добавлены перед /locations/ в nginx.conf и nginx.prod.conf; nginx -t прошёл (dev — в контейнере на сети chaldea_default, prod — во временном контейнере с самоподписанным сертификатом); новый конфиг залит в api-gateway, reload; 6-й быстрый POST получает 429, остальные /locations-маршруты отвечают как до правки
[LOG] 2026-12-13 22:30 — Backend Dev: задача 1 готова — миграция inventory 040_item_read_pages (read_pages JSON, перенос read_text в страницы с разбиением >3000, удаление read_text, откат склеивает обратно ≤5000), модель/схемы (50 стр. × 3000, заголовок ≤120, has_read_text сохранён), маршрут PUT /inventory/admin/items/{id}/read-pages вместо /read-text; локально upgrade/downgrade/upgrade ОК, предмет 1189 стал книгой из одной страницы; тесты FEAT-223 переведены на страницы, весь набор inventory зелёный (2714 passed). ВНИМАНИЕ: до задачи 2 locations-service локально читает несуществующую items.read_text
[LOG] 2026-12-13 23:40 — Backend Dev: задача 2 готова — миграция locations 071_riddle_attempts (attempts_used, last_attempt_at; откат превращает загадки в «Особое»), цель riddle с проверкой params и нормализацией ответа, ответы вырезаны из журнала (блок riddle вместо params), маршрут POST /locations/quests/{cq}/objectives/{o}/answer (404/409/429, атомарный захват попытки на нижней строке прогона, пауза 5 с, провал «Загадка не разгадана»), ручная отметка загадок, attempts_used в админке, подсказка без вопроса; чтение предмета отдаёт pages + active_riddles (response_model). Миграция применена локально (up/down/up ОК), набор locations зелёный (4963 passed, +48 новых в test_quest_riddles.py), документация обновлена
[LOG] 2026-12-13 23:59 — QA: задача 6 готова — добавлен test_quest_riddles_qa.py (115 тестов): утечка ответов (журнал активные/завершённые/проваленные, карточки НПС/доски/предмета/находки/ГМ-предложения, сдача у НПС и на доске, ответы и тела ошибок, уведомления, логи), одинаковый ответ на любую неверную догадку, перебор (граница 5 с, 429 без траты попытки и без сдвига отката, лимит и пауза держатся самим UPDATE при гонке, общий счётчик группы), область 404/401/403/422, нормализация по HTTP, верный ответ в группе (готово всем + этап), провал при исчерпании (откат/навсегда, вся группа), админка по HTTP (422, target_count=1, правка ответов не сбрасывает, смена типа сбрасывает, ручная отметка + RBAC), события не двигают загадку, страницы книги и active_riddles, миграция 071 (head, идемпотентность, откат). Тесты inventory уже покрывали §4 — новых не понадобилось. Полные прогоны в Docker: locations 5078 passed / 9 skipped, inventory 2714 passed / 1 skipped. Продуктовых багов не найдено
[LOG] 2026-12-13 23:59 — Frontend Dev: задача 4 готова — окно чтения стало книгой (по странице, «‹ N / M ›» внизу, стрелки ←/→, свайп, кнопка «Задание» прыгает на последнюю страницу, задание и загадки под последней страницей, одностраничный предмет выглядит как прежняя записка); общий RiddleAnswerForm (вопрос, поле, «Ответить», попытки/«Без ограничения», обратный отсчёт до retry_at, «Попытки закончились», предупреждение о провале, ошибки 404/409/429 по-русски, обновление журнала через QUEST_UPDATED_EVENT) — в журнале под целью «Загадка» и в книге; типы ReadPage/RiddleState/ActiveRiddle/RiddleAnswerResponse, answerRiddle. tsc и сборка в контейнере прошли. Живая проверка: 3-страничный дневник (предметы 1190–1192, задания 990046–990048 у Аэлис 761) листается кнопками, стрелками и свайпом на 360px без горизонтальной прокрутки; неверный ответ в книге и в журнале (попытки 3→2→1, отсчёт), верный «  ВРЕМЯ!!» в журнале и ««Мысль»» в книге засчитаны; исчерпание с флагом провалило задание «Провал: Загадка не разгадана»; консоль чистая. Шаблон «книжный пейджер» описан в DESIGN-SYSTEM §16
[LOG] 2026-12-13 — Frontend Dev: задача 5 готова — общий редактор страниц ReadPagesEditor (добавить/удалить/переставить ↑↓, заголовок ≤120 и текст ≤3000 со счётчиками, ≤50 страниц, проверки сервера по-русски) в форме предмета (read_pages уходит только при изменении, пусто → null) и в «Предметах-записках» задания (setItemReadPages вместо setItemReadText, плашка «N стр.»); тип «Ответить на загадку» в редакторе заданий (подсказка, количество скрыто = 1), блок загадки в параметрах (вопрос, список ответов, попытки, откат, «провал при исчерпании» только при лимите попыток; clean/default/problem); панель «Игроки с заданием» отмечает загадки вручную и показывает «Попыток: N». Остатков read_text в админке нет. tsc --noEmit и vite build в контейнере прошли; маршрут read-pages проверен живьём (422 «Страница 1: нет текста»), страницы предмета 1189 восстановлены
[LOG] 2026-12-13 23:10 — Reviewer: начал проверку FEAT-225 (код, миграции, nginx, фронт, живая проверка)
[LOG] 2026-12-13 23:55 — Reviewer: внутренний маршрут /quests/internal/progress/update больше не двигает загадки (защита + тест); обнаружен старый баг — рамки Tailwind `border` нигде не рисуются из-за сброса в index.css, добавлен в ISSUES.md (LOW)
[LOG] 2026-12-13 23:58 — Reviewer: проверка завершена, результат PASS — тесты locations/inventory, tsc, сборка, nginx -t зелёные; вживую: страницы предмета, создание загадки, неверный/верный ответ в журнале и книге, исчерпание без провала, ручная отметка, 360px, ответов в ответах сервера нет, консоль чистая
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Книги и загадки готовы (ревью PASS).

- Текст для чтения у предмета теперь страницы: до 50 страниц по 3000 знаков, у страницы необязательный заголовок (до 120). Старые записки перенесены автоматически (длинные разбиты по абзацам).
- Окно чтения — книга: одна страница, «Назад / N из M / Вперёд», стрелки клавиатуры, свайп; кнопка «Задание» ведёт на последнюю страницу с карточкой задания.
- Новая цель «Ответить на загадку»: вопрос (необязательный), до 20 правильных ответов; сравнение без учёта регистра, ё/е, лишних пробелов и знаков по краям. Ответ — в журнале под целью и прямо в книге.
- Попытки (по умолчанию без ограничения), откат между попытками, «провал при исчерпании попыток» (→ провал «Загадка не разгадана» с обычными правилами отката). Всегда минимум 5 с между попытками + 6 ответов в минуту на шлюзе. В отряде счётчик попыток общий, верный ответ засчитывается всем.
- Правильные ответы никогда не уходят в браузер и не пишутся в логи; неверный ответ всегда выглядит одинаково.
- Админка: редактор страниц у предмета и в поле записки задания, блок загадки в цели, в панели прогресса «Попыток: N» и ручная отметка загадки. Правка ответов не сбрасывает уже разгаданное.
- Тесты: locations 5078+ passed, inventory 2715 passed, tsc/build чистые, живая проверка в Chrome.

Решения по умолчанию: общий счётчик попыток на отряд; минимум 5 с между попытками; провал загадки = провал по условию; модератор может отметить загадку вручную; книга по одной странице и на компьютере.

