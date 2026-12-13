# FEAT-220: Механики квестов — этап B (этапы, ветки и условия в диалогах)

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Этап B новых механик квестов (после FEAT-219, этап A). Пользователь утвердил механики «3. Этапы» и «5. Ветки и концовки через диалоги» и ушёл спать с поручением «делай по этапам до конца» (2026-12-13). Решения, которые обычно задаются пользователю, PM принимает по умолчанию и выписывает для утреннего подтверждения.

### Бизнес-правила
1. **Этапы квеста.** Квест может состоять из шагов (этапов). Цели следующего этапа открываются, когда выполнены цели текущего. В журнале видны пройденные этапы и текущий; будущие скрыты.
2. **Условия в диалогах.** Реплики (варианты ответа) НПС могут показываться только при условии: квест взят / выполнен / на этапе N / есть предмет / требования этапа A (уровень, репутация, слава, предыдущий квест).
3. **Ветки и концовки.** Выбор в диалоге может переводить квест на разные этапы (ветки) и вести к разным наградам/концовкам — например «отдать амулет старосте» или «продать скупщику».
4. Совместимость: квесты без этапов работают как раньше (один неявный этап).

### UX / Пользовательский сценарий
- Игрок берёт квест, видит этап 1; после выполнения открывается этап 2 (уведомление).
- В диалоге с НПС появляются реплики, зависящие от квеста; выбор ветки меняет следующий этап и итоговую награду.
- В журнале — история пройденных этапов и выбранная ветка.

### Edge Cases
- Админ меняет этапы у квеста, который уже взяли — прогресс не должен ломаться.
- Ветка выбрана, но условия реплики перестали выполняться — выбор зафиксирован, повтор не нужен.
- Ветки и выбор награды этапа A — не дают двойной награды.

### Вопросы к пользователю
- [x] Механики 3 и 5 → утверждены.
- [ ] Детали → по умолчанию PM/архитектора, на подтверждение утром.

---

## 2. Analysis Report (filled by Architect as focused analysis — in English)

Base: FEAT-218 (`0091a82`) + FEAT-219 stage A as it stands in the working tree (backend #1–#5 DONE, migration head `065_quest_mechanics_a`; frontend #8 / QA #9–#10 / demo #11 / review #12 still running in parallel — see FEAT-219 §6). Everything below was re-read in the current code.

### Affected Services
| Service | Role in stage B | Files (current) |
|---------|-----------------|-----------------|
| locations-service | owner of quests and dialogue trees: stages schema + admin CRUD, stage engine, completion with endings, journal/history, dialogue conditions + `quest_set_stage` effect | `app/models.py` (`DialogueNode` :485, `Quest` :530, `QuestObjective` :601, `CharacterQuest` :620, `DialogueOption` :726 — already has an **unused** `condition JSON` column), `app/schemas.py` (dialogue :1032-1260, quests :1589-1990), `app/crud.py` (dialogue trees :4373-4660 — nodes **and options are re-created on every save**, only `claim_key` survives; deliveries :4783; `SQL_ADVANCE_PROGRESS` :5815; `_sync_quest_objectives` :6360; `accept_quest` :6969; `_objective_rows` :7051; `get_active_quests` :7095; `check_quest_completable` :7193; `complete_quest_record` :7282; `_advance_matching_objectives` :7415; `process_quest_event_batch` :7522; `get_quest_progress_holders` :7581; `set_custom_objective_progress` :7659), `app/main.py` (dialogue GET :2791, choose :2855, action :3154, deliver :3211, admin progress :3980/:3995, complete :4339, batch :4680), `app/quest_requirements.py` (evaluator, kinds `quest_completed/min_level/reputation_tier/fame_tier`, `requirement_from_dict`), `app/quest_notify.py` |
| frontend | admin stage editor, dialogue condition/effect editor, progress panel; player journal stages, history endings, dialogue locked options | `AdminNpcsPage/{QuestEditor,DialogueEditor,QuestProgressPanel}.tsx`, `pages/LocationPage/NpcDialogueModal.tsx`, `ProfilePage/QuestsTab/{QuestDetail,QuestHistoryList,questModel}.ts(x)`, `types/quests.ts` — all already TS + Tailwind |
| other services | **no change** (stages are invisible to emitters: events keep their contract) | — |

### Existing Patterns (relevant)
- locations-service: async SQLAlchemy; player quest side raw `text()` SQL, admin side ORM + `selectinload`; Pydantic v1; Russian 4xx.
- Progress writes are exactly-once by conditional UPDATE (`SQL_ADVANCE_PROGRESS … WHERE is_completed = 0`); completion is claimed by `complete_quest_record` (`active → completed`); readiness push claimed by `ready_notified_at`. Stage transitions must follow the same "conditional UPDATE = claim" rule.
- Admin quest save diffs child rows by `id` (objectives FEAT-218 R4, reward options FEAT-219) — never delete+insert; progress survives. Dialogue editor references other nodes by **index** (`next_node_index`) because ids are assigned on save.
- Progress rows are created for **all** objectives at accept and for every active holder when an objective is added (`_sync_quest_objectives`).
- Dialogue: GET root (`character_id` optional; with it: private access + `npc_dialogue` gate + NPC tier, `talk_to` progress, `deliveries`, `turn_ins`), `choose` (JWT; `character_id` optional → ownership + activity lock; no gate — pure navigation), node `action` (button; gate + claims). Option ids change on every tree save.
- `collect` objectives are counted live from the bag (`LIVE_OBJECTIVE_TYPES`), never stored as done.

### Where stage B hooks in
1. **Stage scoping** must be applied everywhere objectives are read for progress/readiness: engine SELECT (`_advance_matching_objectives`), internal single progress (`update_quest_progress`), deliveries (`_DELIVERY_SQL`), completable check, turn-in offers, journal, NPC board preview, readiness notification. All go through two SQL shapes (`_objective_rows` + the engine SELECT + `_DELIVERY_SQL`) — one predicate covers them.
2. **Stage advance** must run inside the transaction of every path that can complete an objective: batch route, `auto_progress_quests` (`_auto_progress_quest`, `_emit_quest_events`), `complete_delivery`, `set_custom_objective_progress`, `update_quest_progress`, admin objective edits (clamp can complete).
3. **Dialogue conditions** fit `quest_requirements.evaluate` (designed for it in FEAT-219 §3.0); only new kinds + negation + a cached quest-state read are missing.
4. **Branch effect** has no home yet: node actions are buttons with claims; the natural place for "the player's choice" is the option → executed in `choose`.

### DB Changes (summary — details §3.6)
locations-service only, migration `066_quest_stages_b`: new `quest_stages`, `character_quest_stages`; columns `quest_objectives.stage_id`, `character_quests.current_stage_id` / `ending_stage_id`, `dialogue_options.conditions` / `quest_effect` / `show_locked`.

### Risks
- **Parallel FEAT-219 work** in the same files → stage-B backend starts only after FEAT-219 is DONE (§4).
- **Thousands of existing SQLite tests** insert quests/objectives directly → stageless must stay the zero-config default (`stage_id NULL` = implicit stage, no backfill), so old fixtures keep working (they only need the new columns/tables in their DDL).
- **Admin edits of a held staged quest** (stage deleted / reordered / objectives moved) → explicit reconcile rules (§3.2.4) in the same transaction.
- **Dialogue JSON references** (quest/stage ids inside option JSON) can dangle → save-time validation + delete guards (409) + runtime "missing = unmet".
- **Option ids change on tree save** → an in-flight `choose` with an old option id gets the existing 400; the effect is re-validated server-side, never trusted from the client.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Principles
- **Stageless = one implicit stage.** `quest_objectives.stage_id IS NULL` and `character_quests.current_stage_id IS NULL` for every existing quest and row; no backfill, all old behaviour (rewards, options, turn-in mode, notifications) unchanged. A quest "has stages" iff it has `quest_stages` rows; then **every** objective has a `stage_id`.
- **One predicate scopes objectives to the current stage:** `(qo.stage_id IS NULL OR qo.stage_id = cq.current_stage_id)` — added to the engine SELECT, `_objective_rows` callers that decide progress/readiness, and `_DELIVERY_SQL`. Portable (MySQL + SQLite), no null-safe operators.
- **Stage transitions are claims:** `UPDATE character_quests SET current_stage_id = :to … WHERE id = :cq AND status = 'active' AND current_stage_id = :from` — rowcount 1 = this request moved it. Idempotent under concurrent batches / double clicks.
- **Branches are dialogue choices; endings are stages.** No separate "branch" entity: a branch = a jump to a stage, an ending = a stage flagged `is_ending`. Requirements evaluator reused for dialogue conditions.
- New module **`app/quest_stages.py`** (stage graph resolution, enter/advance, reconcile, journal/history helpers) keeps `crud.py` from growing further.

### 3.1 Stage model

`quest_stages` (0 or 1..20 per quest): `id, quest_id, sort_order, title, description, is_ending, next_stage_id, ending_title, reward_currency, reward_exp, reward_items`.

**Kinds of stage (derived, no column):**
| Stage | Definition | What happens when its objectives are done |
|---|---|---|
| normal | not ending, ≥1 objective | auto-advance to `next_stage_id`, else the next stage by `(sort_order, id)` |
| fork («развилка») | not ending, **0 objectives** | never auto-advances — waits for a dialogue choice (`quest_set_stage`) |
| ending («концовка») | `is_ending = 1` (0+ objectives) | quest becomes turn-in-able (existing turn-in, reward choice, NPC mode) |

- Accept: `current_stage_id` = first stage by `(sort_order, id)`; history row `via='start'`; then the advance loop runs once (a first stage with already-satisfied objectives is impossible at accept, but the loop is generic).
- Turn-in of a staged quest is allowed only when the current stage is an ending **and** its objectives are done (stored + live `collect` of that stage). Objectives of other stages (passed or never-taken branches) are irrelevant.
- `collect` (live bag) objectives are allowed **only in ending stages** (non-ending stages cannot detect "the item arrived"; use `deliver` there) — 422.
- **Ending bonus:** `reward_currency / reward_exp / reward_items` of the ending stage are added to the base reward (+ the chosen reward option, FEAT-219) in the **same** completion commit, same ledger key `quest_reward:cq:{cq_id}`, same grants machinery. Reward options stay shared by all endings (decision §3.13-4). Non-ending stages must have zero bonus (422).
- `ending_title` (≤100, e.g. «Амулет возвращён старосте») — shown in history and the turn-in UI; default = stage title.

### 3.2 Stage engine (`quest_stages.py`)

```python
async def stage_graph(session, quest_id) -> StageGraph | None      # None = stageless; cached per call site
    # .first, .by_id, .next_of(stage) (explicit next or by order), .objective_ids(stage)
async def enter_stage(session, cq_id, from_stage_id, to_stage_id, via, choice_text=None, npc_id=None) -> bool
    # conditional UPDATE (also ready_notified_at = NULL); on success: close the open history row
    # (completed_at = now) and INSERT a new one (stage_title snapshot). No commit.
async def advance_stages(session, cq_ids) -> list[dict]
    # for each cq: loop ≤ len(stages): stop on ending / fork / unfinished stored objective of the current
    # stage; else enter_stage(next, via='objectives'). Returns transitions
    # {kind:'stage', character_id, character_quest_id, quest_id, stage_id, stage_title, is_ending}. No commit.
async def reconcile_holders(session, quest_id) -> list[dict]                # §3.2.4, admin save
```

#### 3.2.1 Where `advance_stages` runs (inside the existing transaction, before its commit)
| Path | Change |
|---|---|
| `process_quest_event_batch` | after **each event** whose rows contain `just_completed`, `advance_stages({cq ids})` — later events of the same batch already count for the new stage (decision §3.13-8); stage transitions appended to `transitions` |
| `auto_progress_quests` (`_auto_progress_quest`, `talk_to`, `complete_quest`) | same, before its commit; returns rows + stage transitions |
| `complete_delivery` (deliver route) | after the conditional UPDATE, before its commit |
| `set_custom_objective_progress` (admin tick) | same |
| `update_quest_progress` (internal single) | same |
| `_sync_quest_objectives` / admin save | `reconcile_holders` (§3.2.4) |

Every caller already hands transitions to `quest_notify.notify_transitions` after the commit — stage transitions ride along.

#### 3.2.2 Scoping (the §3.0 predicate)
`_advance_matching_objectives` SELECT, `update_quest_progress` SELECT, `_DELIVERY_SQL`, and the readiness/turn-in reads (`check_quest_completable`, `get_npc_turn_in_offers`, journal current objectives) use the predicate. `check_quest_completable` additionally returns `at_ending: bool` (stageless → True) and `stage_id`; `all_completed` = stage objectives done **and** `at_ending`. NPC board (`get_available_quests_for_npc`) lists only the **first** stage's objectives of a staged quest + `has_stages: true`.

#### 3.2.3 Completion (`POST /quests/{id}/complete`, extended — no new route)
Order unchanged; new bits in **bold**: ownership → lock → completable (**400 «Задание ещё не завершено: текущий этап «X»»** when not at an ending) → turn-in place → reward option → **ending bonus added to totals** → collect take (this stage's collect only) → `complete_quest_record(cq_id, expected_stage_id)` (**conditional also on `current_stage_id`**: a branch switch racing the turn-in → 0 rows → **409 «Задание изменилось — откройте журнал снова»**, nothing paid) → gold/XP/grants/snapshot in one commit → **`ending_stage_id` written** + history row `completed_at` closed → after-commit effects unchanged.
`reward_snapshot` gains `"ending": {"stage_id", "title"} | null`; `QuestCompleteResponse` gains `ending: Optional[{stage_id, title}]`. Anti-double: unchanged single claim; one ledger op with the sum.

#### 3.2.4 Admin edits of a quest that players hold (`reconcile_holders`, same transaction as the save)
| Edit | Effect on active holders |
|---|---|
| stageless → staged | every holder is seated on the first stage (`via='edit'`), then `advance_stages` walks through stages whose objectives they already completed (old progress rows are kept — objectives just got a `stage_id`) and stops at the first unfinished / fork / ending stage |
| staged → stageless (all stages removed) | `current_stage_id = NULL`; objectives `stage_id = NULL`; history kept; all objectives count again |
| holder's current stage deleted | seat on the latest stage of the holder's history that still exists, else the first stage (`via='edit'`), then advance. A fork there asks for the choice again (decision §3.13-9) |
| objective moved to another stage | progress kept (moving is not a goal change); a passed stage's objective is irrelevant; current/future counts normally |
| objectives added/reset/raised | unchanged FEAT-218/219 rules (new progress rows, resets, `ready_notified_at = NULL`) |
| `next`, ending flag, order changed | `advance_stages` for all holders (a stage that just became non-ending and is done moves on) |
| stage referenced by a dialogue condition/effect deleted | **409** «Этап «X» используется в диалоге «T» (НПС «N»)» — save refused |
Transitions caused by the edit are notified after the commit (same «Новый этап» message). Holders processed in pages of 500 (admin op; bounded loop per holder).

**Admin move:** `PUT /locations/admin/quests/progress/cq/{character_quest_id}/stage` `{stage_id}` (`get_admin_user`) → `enter_stage(via='admin')` + advance + notify; 404 cq not active, 422 stage of another quest. For stuck players (fork without a dialogue).

### 3.3 Dialogue conditions

**Storage** — new columns on `dialogue_options` (copied on every tree save like the other option fields; the legacy unused `condition` column is left untouched and ignored):
- `conditions JSON NULL` — list (≤10) of records `{"kind": ..., ...params, "not": bool}`; **all-of**.
- `show_locked TINYINT(1) NOT NULL DEFAULT 0` — unmet: hidden (0, default) or shown disabled with «Нужно: …» (1).
- `quest_effect JSON NULL` — §3.4.

**Kinds** (all in `quest_requirements.py`; quest-take requirements keep using only the first four):
| kind | params | met when | text (positive / with `not`) |
|---|---|---|---|
| `quest_completed` (existing) | `quest_id` | ≥1 completed row | «задание «X» выполнено» / «задание «X» ещё не выполнено» (take-requirements keep the FEAT-219 text «задание «X»») |
| `min_level` (existing) | `level` | level ≥ N | «уровень N» / «уровень ниже N» |
| `reputation_tier` (existing) | `tier`, `region_id?` (default: region of the **dialogue NPC**) | tier reached | «репутация в крае: T» / «репутация в крае ниже: T» |
| `fame_tier` (existing) | `tier` | tier reached | «слава: T» / «слава ниже: T» |
| `quest_active` **new** | `quest_id` | an active row | «взято задание «X»» / «задание «X» не взято» |
| `quest_stage` **new** | `quest_id`, `stage_id` | active row with `current_stage_id = stage_id` | «задание «X»: этап «S»» / «задание «X» не на этапе «S»» |
| `quest_ending` **new** | `quest_id`, `stage_id` (ending) | a completed row with `ending_stage_id = stage_id` | «задание «X» завершено: «E»» / «задание «X» не завершено так: «E»» |
| `has_item` **new** | `item_id`, `quantity` 1..1000 (default 1) | bag count ≥ quantity (`held_item_counts`, bag only — same rule as `collect`) | «предмет «N» ×Q» / «нет предмета «N»» |
Faction quests are masked in texts as today («предыдущее задание» → for dialogue «секретное задание»). Open/unresolvable requirements (unknown tier, region-less NPC) count as **met** (FEAT-219 rule). A referenced quest/stage/item that no longer exists → **unmet** (and the admin gets a warning).
`RequirementContext` gains lazily cached reads: active rows `{quest_id: (cq_id, current_stage_id)}`, completed endings `{(quest_id, ending_stage_id)}`, held items (one grouped query for all `has_item` of the node), stage titles, item names. One node = at most one query per kind.
API: `requirement_from_dict(raw, allowed=DIALOGUE_CONDITION_KINDS)` + `evaluate(ctx, reqs)` honours `not` (flips `met`, picks the negative text).

**Evaluation (server-side only):**
- `GET /npcs/{npc}/dialogue?character_id=` (after private access + gate + tier, as today) and `POST …/choose` (for the returned next node) filter options: met → as today; unmet + `show_locked = 0` → omitted; unmet + `show_locked = 1` → `{locked: true, locked_reason: "Нужно: …"}`. An option with a `quest_effect` is additionally hidden when the effect cannot apply (implicit conditions: quest active, current stage in `from_stage_ids` if given, current ≠ target) — this is what makes a made choice disappear ("выбор зафиксирован").
- Without `character_id` (public read of the tree) options that have conditions or an effect are omitted.
- `is_end` is computed over the **visible** options.
- `choose` re-checks the selected option: it has conditions/effect and no `character_id` → **400** «Выберите персонажа»; then ownership + activity lock (existing), **`npc_dialogue` gate + NPC tier** (`_require_npc_gate`, 403 — only for options with conditions/effect, so plain navigation keeps FEAT-169 behaviour), conditions → **403** «Этот ответ сейчас недоступен» (+ « — Нужно: …» for `show_locked` options).
- Admin tree save: `normalize_dialogue_conditions` in the schema (kinds whitelisted, ≤10, ints bounded, tier codes validated by the existing validators, unknown keys dropped) + existence in `validate_dialogue_action_targets` (quest exists; stage belongs to that quest; `quest_ending` stage is an ending; item exists) → 422 with `loc ["body","nodes",i,"options",j,"conditions",k]`.
- Admin quest warnings (+ dialogue tree read `warnings`) when a referenced quest/stage/item is gone or a referenced stage is no longer an ending.

### 3.4 Branches: `quest_effect` on options

```json
{ "type": "quest_set_stage", "quest_id": 17, "to_stage_id": 54, "from_stage_ids": [52] }   // from_stage_ids optional (≤10)
```
Executed in `choose` after the checks above, **before** building the next node (so its options see the new stage):
1. Active row of `quest_id` → else **409** «Задание не взято».
2. Current == `to_stage_id` → no-op (idempotent double click). `from_stage_ids` given and current ∉ → **409** «Выбор уже сделан».
3. `enter_stage(cq, current, to, via='dialogue', choice_text=option.text, npc_id)` → 0 rows (concurrent choice/turn-in) → 409 «Выбор уже сделан»; then `advance_stages` (the target may be an ending with 0 objectives → immediately ready; or a stage whose objectives were completed earlier). One commit.
4. After commit: `quest_notify.notify_transitions` (stage / ready).
5. Response `DialogueNodeResponse` + `quest_update: {quest_id, quest_title, stage_title, ready: bool, message}` («Задание «X»: новый этап — «S»»).
- Target stage validation at save: belongs to `quest_id`; `from_stage_ids` belong to it; to ∉ from. Any stage may be a target (also backwards — "retry"), the claim prevents double application.
- Branch-specific objectives = the objectives of the branch stages (§3.1). Branch-specific rewards = the ending bonus of the ending stage reached.
- **History** of the choice: `character_quest_stages.choice_text` + `npc_id` of the entered stage; the ending in `character_quests.ending_stage_id` + `reward_snapshot.ending`.

### 3.5 Notifications (`quest_notify.py`)
`build_transition_messages` per character quest, priority: **ready** (unchanged claim, now stage-aware via `check_quest_completable`) > **stage** «Задание «X»: новый этап — «S»» (kind `stage`; several stages in one batch → the last one) > **objective_done** (unchanged). Category `progress`, `ws_type quest_update`, `ws_data.kind = stage`. No message for `via='start'`. Frontend needs no WS change (generic `quest_update` already refreshes the journal).

### 3.6 DB changes — locations-service `066_quest_stages_b` (revises `065_quest_mechanics_a`, 17 chars)
Idempotent (inspector checks per step), MySQL FK-index rule respected.
```sql
CREATE TABLE quest_stages (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  quest_id BIGINT NOT NULL,                 -- FK fk_qs_quest -> quests.id ON DELETE CASCADE
  sort_order INT NOT NULL DEFAULT 0,
  title VARCHAR(255) NOT NULL,
  description TEXT NULL,
  is_ending TINYINT(1) NOT NULL DEFAULT 0,
  next_stage_id BIGINT NULL,                -- no FK: same quest, validated in the app
  ending_title VARCHAR(100) NULL,
  reward_currency INT NOT NULL DEFAULT 0,
  reward_exp INT NOT NULL DEFAULT 0,
  reward_items JSON NULL,
  KEY ix_qs_quest (quest_id, sort_order)
);
ALTER TABLE quest_objectives ADD COLUMN stage_id BIGINT NULL,
  ADD KEY ix_qo_stage (stage_id),
  ADD CONSTRAINT fk_qo_stage FOREIGN KEY (stage_id) REFERENCES quest_stages(id) ON DELETE CASCADE;
ALTER TABLE character_quests ADD COLUMN current_stage_id BIGINT NULL,   -- no FK (reconciled by the app)
                             ADD COLUMN ending_stage_id BIGINT NULL;    -- no FK (history survives deletion)
CREATE TABLE character_quest_stages (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  character_quest_id BIGINT NOT NULL,       -- FK fk_cqs_cq -> character_quests.id ON DELETE CASCADE
  stage_id BIGINT NOT NULL,                 -- no FK (history survives stage deletion)
  stage_title VARCHAR(255) NOT NULL,        -- snapshot at entry
  via VARCHAR(16) NOT NULL,                 -- start | objectives | dialogue | admin | edit
  choice_text VARCHAR(500) NULL,            -- the option text that led here (dialogue)
  npc_id INT NULL,
  entered_at DATETIME NOT NULL,
  completed_at DATETIME NULL,
  KEY ix_cqs_cq (character_quest_id, entered_at)
);
ALTER TABLE dialogue_options ADD COLUMN conditions JSON NULL,
                             ADD COLUMN quest_effect JSON NULL,
                             ADD COLUMN show_locked TINYINT(1) NOT NULL DEFAULT 0;
```
No backfill. Downgrade: drop the FK/index/columns/tables (lossy: stages, branch history, conditions). Models: `QuestStage` (+ `Quest.stages` relationship, cascade, ordered), `QuestObjective.stage_id`, `CharacterQuest.current_stage_id / ending_stage_id`, `CharacterQuestStage`, `DialogueOption.conditions / quest_effect / show_locked`. Test fixtures that create tables by hand (`conftest.py`, `test_quest_factions/fame/reputation_*`, `test_quest_rework_*`) get the new columns/tables — QA/BE update them. No other service, no permissions (quest/dialogue admin stays `get_admin_user`).

### 3.7 API contracts (locations-service, under `/locations`, Pydantic v1)

**Admin — quests (`get_admin_user`)**
- `QuestCreate` / `QuestUpdate` + `stages: Optional[conlist(QuestStageWrite, max_items=20)]` (None on PUT = unchanged, `[]` = make stageless):
```json
QuestStageWrite { "id": 52, "title": "Находка", "description": "…", "sort_order": 0,
                  "is_ending": false, "next_stage_index": null,          // index in this `stages` array, null = by order
                  "ending_title": null, "reward_currency": 0, "reward_exp": 0, "reward_items": [] }
```
- `QuestObjectiveCreate` + `stage_index: Optional[int]` — index into the payload `stages`; when `stages` is None on PUT, into the quest's current stages ordered by `(sort_order, id)`. Staged quest + objective without `stage_index` → 422 «Укажите этап задачи».
- Diff stages by `id` (update / insert / delete missing) like reward options; `next_stage_index` resolved to ids after flush.
- Validation (422, Russian): titles 1..255, `ending_title` ≤100, bonus 0..1 000 000, ≤5 items qty 1..1000 existing; ≥1 ending; `next_stage_index` in range, ≠ self, not on an ending or a fork; no cycle in the next-chain; a normal stage needs a next (explicit or by order) — «Последний этап должен быть концовкой»; bonus only on endings; `collect` only in endings; delete of a dialogue-referenced stage → 409 (§3.2.4); quest delete referenced by dialogue conditions/effects → 409 «Квест используется в диалоге «T» (НПС «N»)».
- `QuestRead` + `stages: List[QuestStageRead]` (`id`, all write fields, `next_stage_id`, `reward_items` enriched); `QuestObjectiveRead` + `stage_id`; `QuestListItem` + `stages_count`. `warnings` + «Этап «S» ждёт выбора в диалоге, но ни один активный диалог на него не переводит», «Этап «S» недостижим», dialogue-reference warnings.
- `GET /admin/quests/{id}/progress` holders + `current_stage_id`, `current_stage_title`; objectives of the holder = all, each with `stage_id`.
- **New** `PUT /admin/quests/progress/cq/{character_quest_id}/stage` `{ "stage_id": 54 }` → `{ "character_quest_id", "current_stage_id", "current_stage_title" }`.

**Admin — dialogue trees (`get_admin_user`)**
- `DialogueOptionCreate` + `conditions: Optional[List[dict]]`, `show_locked: bool = False`, `quest_effect: Optional[dict]`; `DialogueOptionRead` + same. `DialogueTreeRead` + `warnings: List[str]`.

**Player**
- `GET /npcs/{npc}/dialogue`, `POST /npcs/{npc}/dialogue/{node}/choose`: `DialogueOptionResponse` + `locked: bool = False`, `locked_reason: Optional[str]`; `DialogueNodeResponse` + `quest_update: Optional[QuestUpdateNotice]` (choose only). New errors on choose: 400 «Выберите персонажа», 403 gate / «Этот ответ сейчас недоступен», 409 «Задание не взято» / «Выбор уже сделан».
- `GET /quests/active` items + `has_stages`, `at_ending: bool`, `current_stage: {id, number, title, description, is_ending, ending_title, awaiting_choice} | null`, `past_stages: [{stage_id, title, choice_text, entered_at, completed_at}]` (path only; future stages never sent); `objectives` = current stage only (stageless: all, unchanged).
- `GET /npcs/{npc}/quests` items + `has_stages`; objectives = first stage only.
- `GET /npcs/{npc}/turn-ins` / dialogue `turn_ins`: `ready` stage-aware; `missing` + «текущий этап «S» ещё не финальный» when not at an ending; + `ending: {stage_id, title} | null` and the ending bonus merged into `reward_currency/exp/items` shown.
- `POST /quests/{id}/complete` — unchanged request; response + `ending`; new 400/409 above.
- `GET /quests/completed` items + `ending: {stage_id, title} | null`, `stages: [{title, choice_text, entered_at}]` (one query per page); `rewards` snapshot includes the ending bonus.

**Internal** — unchanged contracts (batch, single progress).

### 3.8 Security
- AuthN/Z unchanged per route; `choose` with conditions/effect now enforces JWT + ownership + activity lock + `npc_dialogue` gate + NPC tier server-side (the client never decides visibility or branches; hidden options are re-checked on choose, so calling `choose` with a hidden option id fails with 403). Admin routes `get_admin_user`.
- Input validation: whitelisted condition kinds/effect type, ≤10 conditions, ≤10 `from_stage_ids`, ≤20 stages, bounded ints, existence checks; JSON stored only after normalisation (unknown keys dropped). All SQL parameterised (`_in_params` for lists).
- Leaks: future stages are never sent to players; locked reasons mask faction quests; dialogue trees without `character_id` never expose conditional options; history only via private access.
- Rate limiting: no nginx change — `choose` is navigation (would hurt reading) and effects are idempotent claims; completion stays limited (FEAT-219).

### 3.9 Anti-abuse / concurrency
| Risk | Guard |
|---|---|
| Double branch choice / two tabs choosing different branches | conditional `current_stage_id` UPDATE (one wins, other 409); option hidden after the choice |
| Branch switch during turn-in → paid for the wrong ending | completion claim also checks `current_stage_id` (409, nothing paid) |
| Double ending reward / ending + option double | single `active → completed` claim; one ledger op (same key) with base + option + ending; grants via `quest_reward_grants` |
| Concurrent batches advancing the same stage twice | stage claim; history row only on rowcount 1 |
| Calling `choose` with a hidden option id | server re-evaluates conditions + implicit effect conditions + gate |
| Skipping a stage by sending events for future objectives | engine predicate counts current-stage objectives only |
| Loops in stage graph | next-chain cycle check on save; advance loop bounded by the stage count |
| Admin edit breaking held quests | `reconcile_holders` in the same transaction; dangling dialogue references → 409 / warnings / unmet |

### 3.10 Frontend (TypeScript, Tailwind + design-system classes, no `React.FC`, 360px+, every API error shown in Russian)
- **Admin `QuestEditor.tsx`** + new **`QuestStagesEditor.tsx`**: toggle «Задание из нескольких этапов»; stage cards (title, description, «Концовка» → ending title + bonus gold/xp/items reusing the reward-item rows; non-ending → «Следующий этап: по порядку / <этап>»; a card without objectives shows «Развилка — ждёт выбора игрока в диалоге»); move up/down, delete (confirm: «задачи этапа удалятся»); objectives grouped under their stage with a stage select per objective; switching the toggle off sends `stages: []`. 409/422 shown with stage/objective names (extend `validationErrors.ts` `describeListLoc` for `stages`). Warnings banner already exists.
- **Admin `QuestProgressPanel.tsx`**: holder's current stage + select «Перевести на этап» (calls the admin move route; confirm).
- **Admin `DialogueEditor.tsx`** + new **`DialogueOptionLogicEditor.tsx`** (per option, collapsible «Условия и ветка»): conditions list (kind select, quest picker `EntityListPicker kind="quest"`, stage select loaded from `GET /admin/quests/{id}`, item picker, level input, reputation/fame tier selects (same sources QuestEditor uses), «НЕ» checkbox), radio «Если условие не выполнено: скрыть / показать с замком», effect «Перевести задание на этап» (quest, «с этапов» multi-select optional, «на этап»). Option form keeps unknown fields of options loaded from the server (round-trip). Tree `warnings` banner.
- **Player `NpcDialogueModal.tsx`**: locked options rendered disabled with a lock and `locked_reason`; `quest_update` → toast + `window` event `quest-updated`; 400/403/409 of choose shown in Russian (re-open root on 409 «Выбор уже сделан»).
- **Player `QuestsTab/QuestDetail.tsx` + `questModel.ts`**: «Этап N: <title>» + description; «Развилка: решите в разговоре» when `awaiting_choice`; collapsible «Пройденные этапы» with «Ваш выбор: …»; `isQuestComplete` = objectives done **and** `at_ending`; turn-in block shows «Концовка: …» + bonus. **`QuestHistoryList.tsx`**: «Концовка: …» and the stage path. **`NpcQuestsModal.tsx`**: «Многоэтапное задание» chip for `has_stages`.
- **`types/quests.ts`**: `QuestStage`, `QuestStageWrite`, `DialogueCondition`, `DialogueQuestEffect`, `QuestCurrentStage`, `QuestPastStage`, `QuestEnding`, `QuestUpdateNotice`, kinds/labels constants.

### 3.11 Data flow
```
Event → batch/in-process → engine (current-stage predicate) → SQL_ADVANCE_PROGRESS
      → advance_stages (stage claim, history) → commit → quest_notify (ready > stage > objective) → bell/WS

Dialogue GET/choose(character) → gate/tier → RequirementContext → filter options (hidden / locked)
choose(option with quest_effect) → re-check → enter_stage (claim, choice_text) → advance_stages → commit
      → notify → next node (filtered with the new stage) + quest_update

Turn-in → completable (at ending) → place → option → ending bonus → collect take
        → claim (status + current_stage_id) → gold/xp/grants/snapshot{ending}/ending_stage_id (1 commit)
History → completed items + ending + stage path (character_quest_stages)
```

### 3.12 Test plan (QA, locations-service; SQLite fixtures + real MySQL session where SQL semantics matter)
- **Migration 066**: upgrade on empty + half-applied schema, downgrade; head pins in tests updated.
- **Backward compatibility**: an existing stageless quest — accept, progress, deliver, turn-in, reward option, NPC mode, notifications — identical results (reuse FEAT-219 scenarios); journal `has_stages=false`, `at_ending=true`.
- **Admin stages**: create/update/diff by id, `next_stage_index`, every 422 of §3.7 (no ending, cycle, last normal stage, bonus on non-ending, collect outside ending, objective without stage, bad index), 409 on deleting a dialogue-referenced stage / quest, `stages: []`, warnings (fork without dialogue, unreachable stage).
- **Engine**: events count only current-stage objectives; stage advance on last objective (batch, `talk_to`, deliver, custom tick, internal single); multi-event batch spills into the next stage; fork stops; ending → ready push once; concurrent two batches → one transition, one history row (real-session test); explicit `next_stage_id` vs order.
- **Reconcile**: stageless→staged (holders seated and advanced by existing progress), staged→stageless, current stage deleted (seat on latest history stage), objective moved, ending flag removed, admin move route.
- **Conditions**: each kind met/unmet + `not`; texts; faction masking; hidden vs `show_locked`; no `character_id` → conditional options omitted; `is_end` over visible options; choose re-check 403 for a hidden option; gate 403; 400 without character; dangling quest/stage/item → unmet; `has_item` bag-only.
- **Effect**: set stage OK + `quest_update`; double click no-op; `from_stage_ids` mismatch 409; quest not active 409; two concurrent choices (real session) → one wins; effect → ending with 0 objectives → ready + notify; option disappears after choice; next node options evaluated with the new stage.
- **Completion/endings**: not at ending → 400; ending bonus totals (gold ledger amount, XP multiplier, grants) with and without reward option; snapshot `ending`; `ending_stage_id`; turn-in vs branch-switch race (stage-aware claim → 409, nothing paid); history `ending` + stage path; `quest_ending` condition true afterwards.
- **Security**: foreign character → 403 on choose/journal/history; SQL-injection-like strings in stage titles/choice texts stored verbatim; admin routes 401/403 for players.

### 3.13 Decisions taken by default (to confirm with the user)
See «Decisions to confirm with the user» below (Russian).

#### Decisions to confirm with the user
1. **Будущие этапы скрыты полностью** — игрок видит «Этап N: название», описание и пройденные этапы с выбранными ответами; сколько этапов впереди и какие ветки есть — не показываем.
2. **Этап без задач = развилка** — он сам не продвигается и ждёт выбора игрока в диалоге с НПС.
3. **«Собрать предмет» (из сумки) — только в финальном этапе-концовке**; на промежуточных этапах вместо него — «Доставить предмет НПС».
4. **Награда концовки — фиксированная прибавка** к обычной награде (деньги / опыт / предметы); варианты «награды на выбор» из этапа A общие для всех концовок.
5. **Условия — на ответах игрока**, не на репликах НПС; разное приветствие НПС по условиям — позже.
6. **Условия складываются через «И»**, у каждого есть галочка «НЕ»; для «ИЛИ» админ делает два ответа.
7. **Невыполненное условие скрывает ответ** (по умолчанию); админ может включить «показывать с замком и подсказкой «Нужно: …»».
8. **Если в одном бою закрылся этап, оставшиеся убийства идут уже в следующий этап.**
9. **Админ удалил этап, на котором стоит игрок** → игрок возвращается на последний пройденный этап, который ещё существует (или на первый), уже выполненное засчитывается само; если там развилка — выбор заново.
10. **Этап или квест, на который ссылается диалог, удалить нельзя** (ошибка с названием диалога) — сначала убрать из диалога.
11. **Уведомление «Новый этап»** — да, в категорию «Прогресс»; при правке квеста админом игроки, которых сдвинуло, тоже получают уведомление.
12. **Админ может вручную перевести игрока на этап** (панель прогресса) — для застрявших.
13. **Место сдачи — общее для квеста**, отдельный НПС сдачи для каждой концовки — позже.
14. **Ограничение частоты на кнопки ответов в диалоге не ставим** (это навигация; выбор ветки защищён сервером).
15. **«Квест доступен только после концовки X»** (цепочки по концовкам) — потом, отдельной задачей; сейчас концовку можно проверять в условиях диалога («завершено так: …»).

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Rules: backend tasks #1–#3 touch the same locations-service files → **sequential**, Edit only (never Write) on shared files, re-read before editing. **Task #1 starts only after FEAT-219 is closed (DONE)** — FEAT-219 agents are still editing `crud.py` / `main.py` / `schemas.py` / quest tests and the frontend quest files. All agents: **no git commit / push / stash / reset / checkout**; py_compile / pytest / tsc / build inside Docker (no node on host).

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Foundation: migration `066_quest_stages_b` (§3.6, idempotent), models, schemas (§3.7 admin quests: stages, `stage_index`; dialogue options: `conditions`, `show_locked`, `quest_effect` + `normalize_dialogue_conditions` / effect normaliser), admin quest CRUD: stages diff by id, `next_stage_index`, all §3.7 validations, 409 guards (stage/quest referenced by dialogue), warnings; dialogue tree save copies + validates the new option fields (existence), tree `warnings`; `quest_stages.py` skeleton with `stage_graph`, `enter_stage`, `advance_stages`, `reconcile_holders` (§3.2) called from the admin save; admin move route; progress panel fields; fixture DDL of existing tests extended so the full suite stays green | Backend Developer | DONE | `alembic/versions/066_quest_stages_b.py`, `app/models.py`, `app/schemas.py`, `app/crud.py` (admin quest + dialogue tree sections), `app/quest_stages.py` (new), `app/main.py` (admin routes), `app/tests/conftest.py` + hand-made DDL in existing quest tests | **FEAT-219 DONE** | upgrade twice + `downgrade -1` OK on local MySQL; admin round-trip of stages/conditions; every 422/409 Russian; reconcile cases of §3.2.4 verified with a local held quest; full locations pytest green; py_compile OK |
| 2 | Stage engine + player quest side: current-stage predicate in engine / internal single / deliveries / completable / turn-in offers / journal / NPC board; `advance_stages` in every progress path (§3.2.1); accept seats the first stage; completion: not-at-ending 400, ending bonus, stage-aware claim 409, `ending_stage_id`, snapshot `ending`, response `ending`; journal `has_stages`/`at_ending`/`current_stage`/`past_stages`; history `ending` + path; `quest_notify` stage messages (priority ready > stage > objective); docs `docs/services/locations-service.md` | Backend Developer | DONE | `app/crud.py` (engine + player quest sections), `app/quest_stages.py`, `app/main.py` (complete, deliver, batch, custom tick, accept), `app/quest_notify.py`, `app/schemas.py`, docs | #1 | A 3-stage quest progresses stage by stage via real events; fork stops; ending turn-in pays base + option + bonus once; race test (branch vs turn-in) 409; stageless quests unchanged (existing tests green); py_compile OK |
| 3 | Dialogue conditions + branches: new requirement kinds + `not` + cached quest state in `quest_requirements.py` (§3.3); option filtering (hidden / locked) in dialogue GET and choose; choose re-check, gate for conditional options, `quest_set_stage` effect (§3.4) with `quest_update`; docs | Backend Developer | DONE | `app/quest_requirements.py`, `app/crud.py` (dialogue section: `_build_node_response` → async filter), `app/main.py` (dialogue GET / choose), `app/quest_stages.py` (reuse), `app/schemas.py`, docs | #2 | Conditional options appear/disappear per character state; hidden option id on choose → 403; branch choice moves the stage once (double click no-op, concurrent → 409), next node sees the new stage; py_compile OK |
| 4 | Admin frontend: `QuestStagesEditor.tsx` in QuestEditor, stage move in `QuestProgressPanel`, `DialogueOptionLogicEditor.tsx` in DialogueEditor (conditions, show-locked, effect), warnings, error mapping for stages/conditions; shared types | Frontend Developer | DONE | `AdminNpcsPage/QuestEditor.tsx`, `QuestStagesEditor.tsx` (new), `QuestProgressPanel.tsx`, `DialogueEditor.tsx`, `DialogueOptionLogicEditor.tsx` (new), `validationErrors.ts`, `types/quests.ts` | #1 (and **FEAT-219 DONE**) | Admin builds a 4-stage branching quest and the two dialogue options from the UI; 409/422 readable; existing quests open/save unchanged; 360px usable; `npx tsc --noEmit` + `npm run build` OK |
| 5 | Player frontend: journal stages / fork hint / past stages / `at_ending`; history endings + path; dialogue locked options + `quest_update` toast + refresh + choose errors; NPC board chip; turn-in shows ending + bonus | Frontend Developer | DONE | `pages/LocationPage/NpcDialogueModal.tsx`, `NpcQuestsModal.tsx`, `ProfilePage/QuestsTab/{QuestDetail,QuestHistoryList,questModel}.ts(x)`, `types/quests.ts` | #2, #3, #4 (shared types) | Stage switch visible after real progress; branch choice from dialogue updates the journal without reload; history shows the ending; all errors shown; 360px; tsc + build OK |
| 6 | QA — locations-service tests per §3.12 (migration, compat, admin stages, engine, reconcile, conditions, effect, endings, races on real MySQL session, security) | QA Test | DONE | `app/tests/test_quest_stages.py`, `test_quest_stage_admin.py`, `test_dialogue_conditions.py`, `test_quest_branches.py`, `test_quest_stages_real_session.py` (+ fixes of existing fixtures) | #1, #2, #3 | `pytest` green in the locations-service container; all §3.12 cases covered |
| 7 | Demo: extend the FEAT-219 demo chain «Тропа Скитальца» (scratchpad `demo_chain_219.py`, or a new `demo_chain_220.py` next to it reusing the ids from FEAT-219 §6) with the branching quest below via the admin API; record ids + how-to-verify in §6 | Backend Developer | DONE | none in the repo (scratchpad script only) | #1, #2, #3 (+ FEAT-219 #11 done) | Quest 5 and both dialogue options exist and load in the admin editors without warnings; quest 5 locked until quest 1 is done |
| 8 | Review: contracts (Pydantic ↔ TS), security checklist, py_compile / pytest / tsc / build, **live verification** in Chrome on localhost with demo quest 5: both branches (two characters or admin move back), hidden vs locked options, stage/ready notifications in the bell, journal stages + fork hint, turn-in with ending bonus (+ reward option), history ending, `quest_ending` epilogue option, admin stage editor + progress move, stageless FEAT-219 chain still works, zero console errors, 360px | Reviewer | PASS | all | #1–#7 | Checklist passed, live verification documented in §5 |

### Demo quest (task #7) — «Амулет у дороги» (quest 5 of «Тропа Скитальца»)
NPC A (quest giver of the chain, «староста»/наставник), NPC B (second NPC of the chain, here — «скупщик»). Requires quest 1 «Знак Скитальца»; journal turn-in; base reward 40 марок; reward options: none (keeps the focus on endings).
1. **«Находка»** (normal): `kill_mob_any` ×1 with `region_id` = A's region («Отбить амулет у тварей»).
2. **«Решение»** (fork, 0 objectives, description «Решите, что делать с амулетом: вернуть старосте или продать скупщику»).
3. **«Верность»** (ending, `ending_title` «Амулет возвращён старосте», bonus 120 опыта): `rp_post` in A's location, intent `npc_dialogue` with A, `min_chars` 300 («Рассказать старосте, где нашёлся амулет»).
4. **«Выгода»** (ending, `ending_title` «Амулет продан скупщику», bonus 150 марок, 0 objectives → ready immediately).
Dialogues (add to the existing active trees of A and B, or create minimal ones):
- A, root option «Я принёс амулет» → `quest_set_stage {quest 5, from [Решение], to Верность}` (hidden unless applicable).
- B, root option «Хочу продать амулет» → `quest_set_stage {quest 5, from [Решение], to Выгода}`; plus option «Покажу редкий товар» with `has_item` (any item the test character lacks) and `show_locked` → visible locked «Нужно: предмет «…»».
- A, epilogue option «Слышал, ты продал амулет…» with `quest_ending {quest 5, Выгода}` (hidden otherwise).
Verify: branch «Выгода» with the test character; branch «Верность» with a second character or after the admin move back to «Решение».

#### Demo quest 5 — as created locally (2026-12-14, LOCAL DB only)

Script (idempotent; quest matched by title + NPC, stage ids kept by title, objective ids by sort_order; trees matched by NPC + title): scratchpad `demo_chain_220.py` (session-specific; `python demo_chain_220.py [--dry-run]`, needs `demo_chain_219.py`'s quest «Знак Скитальца» to exist; admin creds from env `CHALDEA_ADMIN_LOGIN` / `CHALDEA_ADMIN_PASSWORD`, default = local dev admin; hard-wired to `http://localhost`). Re-runs keep quest/stage/objective ids; tree **node/option ids are re-created on every tree save** (the API replaces nodes) — nothing refers to them. Quest and both trees load with `warnings: []`.

**Quest 990026 «Амулет у дороги»** — giver Петя 33, requires 990017 «Знак Скитальца», journal turn-in, base reward 40 марок + rep 5, no reward options. Story: a Wanderer courier (Йорвен) was torn apart on the road; his silver amulet with the order's mark — return it to Петя for the book of the fallen, or sell it to the fence Дастин.

| Stage (id) | Kind | Objectives (id) | Ending bonus |
|---|---|---|---|
| 20 «Находка» | normal (next by order → 21) | 990048 `kill_mob_any` ×1, `region_id 9` «Отбить амулет у тварей Шаэридского леса» | — |
| 21 «Решение» | fork (0 objectives) | — | — |
| 22 «Верность» | ending «Амулет возвращён Пете» | 990049 `rp_post` loc 197, intent `npc_dialogue` → 33, `min_chars 300` «Рассказать Пете, где нашёлся амулет» | +120 опыта |
| 23 «Выгода» | ending «Амулет продан Дастину» | — (ready at once) | +150 марок |

**Dialogue tree 11 «Петя — снабженец Скитальцев» (NPC 33, active)** — root: «Что нового на Холме Эха?» / «Есть работа для Скитальца?» (plain answers, back to root); **«Я принёс амулет гонца.»** → `quest_set_stage {990026, from [21], to 22}` (hidden unless quest 5 is at «Решение»); **«Насчёт того амулета…»** — condition `quest_ending {990026, 23 Выгода}` (hidden otherwise; Петя: «Слышал, ты продал амулет Дастину…»); **«Как там амулет гонца?»** — condition `quest_ending {990026, 22 Верность}` (hidden otherwise; symmetric epilogue); «Мне пора.» (end).
**Dialogue tree 12 «Дастин Дурлэ — скупщик Лагеря Теней» (NPC 63, active)** — root: «Чем торгуешь?» (plain); **«Покажу редкий товар.»** — condition `has_item {item 13 «Эссенция огня», quantity 10}`, `show_locked` → shown locked «Нужно: предмет «Эссенция огня» ×10» (763 holds 3; unlocks after two gathers on «Токсичная жила» at 197, 5 per gather — completable locally); **«Хочу продать амулет.»** → `quest_set_stage {990026, from [21], to 23}` (hidden unless at «Решение»); «Ухожу.» (end).
Deviation from the spec above: there is no amulet item locally and no objective grants items, so `has_item` uses a farmable item (Эссенция огня ×10) instead of an amulet; the ending titles name the NPCs («…Пете» / «…Дастину»); a second epilogue for «Верность» was added.

Verified right after creation (character Ашари 763, no quest accepted, 0 `character_quests` rows before and after):
- `GET /npcs/33/dialogue` public and `?character_id=763` → only «Что нового…», «Есть работа…», «Мне пора.» (branch + both epilogues hidden).
- `GET /npcs/63/dialogue` public → «Чем торгуешь?», «Ухожу.» (conditional options omitted without a character). With `character_id=763` the HTTP read answers 403 (763's `npc_dialogue` gate at 453 → 63 has expired; it stands at 197), so the per-character filter was evaluated read-only inside the container (`crud.filter_dialogue_options`) for 763 / 761 / 764: «Чем торгуешь?», **«Покажу редкий товар.» locked — «Нужно: предмет «Эссенция огня» ×10»**, «Ухожу.»; «Хочу продать амулет.» hidden.
- `choose` at Петя (gate 214 open): «Я принёс амулет гонца.» → 409 «Задание не взято»; both epilogues → 403 «Этот ответ сейчас недоступен»; any of them without `character_id` → 400 «Выберите персонажа». Nothing written.
- Board of Петя for 763: quest 990026 `has_stages: true`, only stage-1 objective shown, requirement «задание «Знак Скитальца»» unmet; `POST /quests/990026/accept` → 403 «Нужно: задание «Знак Скитальца»».

How to walk it locally (Ашари 763 after finishing quest 1 «Знак Скитальца»; or set quest 1 completed for a second character):
1. At Холм Эха (197) accept «Амулет у дороги» from Петя → journal «Этап 1: Находка».
2. Win one fight vs any mob at 197 (region 9) → stage «Решение» (bell: «Задание «Амулет у дороги»: новый этап — «Решение»»), journal shows the fork hint.
3. **Branch «Выгода»:** go 197 → 196 → 451 → 453, write an intent post «Диалог с НПС» → Дастин, open his dialogue → «Хочу продать амулет.» → `quest_update` (ready) → turn in from the journal: 40 + 150 марок, ending «Амулет продан Дастину». Back at Петя (intent post → Петя) the root shows «Насчёт того амулета…».
4. **Branch «Верность»** (second character, or admin «Перевести на этап» → «Решение» in the quest's progress panel before turning in): intent post → Петя, dialogue → «Я принёс амулет гонца.» → stage «Верность»; write a post ≥ 300 chars with intent «Диалог с НПС» → Петя at 197 → ready → turn in: 40 марок + 120 опыта, ending «Амулет возвращён Пете»; afterwards Петя offers «Как там амулет гонца?».
5. Locked answer: at Дастин «Покажу редкий товар.» stays locked until the bag holds 10× Эссенция огня (mine «Токсичная жила» at 197 twice).

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-14 (task #8)
**Result:** PASS (one small correctness fix applied by the reviewer, see #1)

#### Checks
- [x] Types match (Pydantic ↔ TS interfaces) — `QuestStageRead/Write`, `QuestCurrentStageRead`, `QuestPastStageRead`, `QuestEndingRead`, `QuestUpdateNotice`, `DialogueOptionResponse.locked/locked_reason`, `TurnInOffer.ending`, `CompletedQuest.ending/stages`, admin move request/response ↔ `types/quests.ts`; verified live (every new field rendered from real responses)
- [x] API contracts consistent (backend ↔ frontend ↔ tests) — admin `PUT /admin/quests/progress/cq/{id}/stage` (guarded by `require_permission("quests:progress")`, deviation #1 of task #1 — consistent with the panel), choose/GET dialogue, active/completed, complete
- [x] No stubs/TODO without tracking
- [x] `python -m py_compile` — OK (all changed locations-service modules)
- [x] `npx tsc --noEmit` — OK (0 errors, frontend container)
- [x] `npm run build` (`vite build`) — OK
- [x] `pytest` locations-service (`--asyncio-mode=auto`, container, after the fix) — 4334 passed, 8 skipped, 0 failed
- [x] Migration `066_quest_stages_b` on a throwaway copy of the local DB (`rev220_mig`, dropped afterwards): current 066 → downgrade -1 → 065 → upgrade → 066 → downgrade → upgrade → 066; idempotency: `stamp 065` with the 066 schema present → upgrade OK; FK `fk_qo_stage` + `ix_qo_stage`, `fk_qs_quest`, `fk_cqs_cq` present; head pins in tests green
- [x] Security checklist — JWT on choose (401 without token), ownership (403 foreign character), `npc_dialogue` gate for conditional options, conditions re-checked server-side (hidden epilogue of another ending → 403, branch on a non-held quest → 409, no character → 400), admin move 401 without token / 404 for a finished quest; public dialogue read never exposes conditional options; future stages not sent; SQL parameterised; no nginx change needed
- [x] Double reward: ending bonus is paid inside the single `active → completed` claim (stage-pinned) and one ledger op `quest_reward:cq:{id}` — live: 763 +190 (40 + 150) once, 761 +40 марок +120 XP once; snapshot carries `ending`
- [x] Frontend displays all errors to user (choose 400/403/409 → server text + re-open root; admin move / save errors → toast)
- [x] User-facing strings in Russian
- [x] Frontend rules: all new/changed files TS + Tailwind, no `React.FC`, design-system classes; `window.confirm` only in admin (existing admin pattern)

#### Issues Found
| # | File:line | Description | Assigned To | Status |
|---|-----------|-------------|-------------|--------|
| 1 | `services/locations-service/app/main.py:4489-4501` | QA note (collect take vs branch switch): the turn-in read the stage in the request's first snapshot, then committed the take marker and took the bag items over HTTP; a branch switch (admin move / second tab) in between made the claim fail → 409 with the items already gone (recoverable only by returning to the same ending). MEDIUM. **Fixed by reviewer:** after the marker commit (= fresh snapshot) the stage is re-read; changed → 409 «Задание изменилось — откройте журнал снова» before any item is taken (not active → 404). Residual window = the HTTP take itself (as before, replayed on the same ending); closing it fully would need a row lock across the HTTP call — not worth it for a self-inflicted / admin-only race. New test `test_quest_branches.py::TestRaces::test_branch_switch_before_the_collect_take_takes_nothing` | Reviewer | FIXED |
| 2 | `pages/LocationPage/NpcDialogueModal.tsx` (quest_update toast) | A branch choice shows two toasts with the same text: the dialogue's own `quest_update` toast and the WebSocket `quest_update` push toast. Cosmetic. LOW | Frontend Developer | NOTE (follow-up) |
| 3 | `CommonComponents/Header/NotificationBell.tsx` | The bell list holds only pushes received since page load (stored «Новый этап» rows are not listed after reload). Pre-existing behaviour, not FEAT-220. LOW | — | NOTE |

#### Live Verification Results (Chrome, localhost, admin account; characters Ашари 763 and Аэлис 761)
- Prerequisite «Знак Скитальца» 990017 for 763 / 761: accepted via the player API, objectives completed through the **internal batch route** (`/locations/quests/internal/auto-progress/batch`, X-Internal-Token, events rp_post/kill_mob_any/visit_location), 763 turned it in from the journal UI (stageless FEAT-219 path: toast + «Доступно новое задание»), 761 through the API. Stage-1 kills also sent through the batch route (same path battle-service uses). 763 was moved 197 → 453 → 197 by a DB update of `current_location_id` (instead of walking 3 locations); everything else through the UI.
- Admin: quest 990026 in QuestEditor — 4 stage cards (normal / «Развилка» / two «Концовка» with bonus), objectives under stages; «Сохранить» without changes → stage ids 20–23 and objective ids/stage links unchanged. Dialogue trees 11 and 12 — «Условия и ветка» editors show the branch effect (quest, target stage, «с этапов»), `quest_ending` epilogues, `has_item` ×10 with «показать с замком». Progress panel: 761 «Текущий этап: Решение» → «Перевести на этап» Верность → back to Решение (history rows via=admin), confirm stubbed (no dialog).
- Branch «Выгода» (763): board chip «Многоэтапное задание»; journal «Этап 1 Находка» → kill → «Этап 2 Решение» + «Развилка — ждёт выбора в диалоге» (notification «новый этап — «Решение»» stored); real intent post → Дастин; dialogue: FEAT-219 turn-in offer «Ремесло дороги» (not ready), locked «Покажу редкий товар.» with «Нужно: предмет «Эссенция огня» ×10», branch «Хочу продать амулет.» → toasts «новый этап — «Выгода»» + «можно сдать», in-dialogue notice; re-opened root → branch option gone. Journal «Этап 3 Выгода», «Концовка: «Амулет продан Дастину»» + 150, past stages with «Ваш выбор»; turn-in → 29 896 → 30 086 (+190); history «Концовка» + path + «Получено 190». Epilogue «Насчёт того амулета…» offered by Петя and choosable (200).
- Branch «Верность» (761): intent post → Петя (counts nothing — stage scoping), dialogue «Я принёс амулет гонца.» → toast + bell badge; second post ≥300 chars → ready notification; journal turn-in → +40 марок, +120 XP; `ending_stage_id` 22, snapshot `ending`; epilogue «Как там амулет гонца?» offered (and the other ending's epilogue → 403).
- FEAT-219 turn-in through dialogue `turn_ins` (Ремесло дороги at Дастин, NPC mode): offer «Сдать» → reward choice modal → «Квест выполнен! … Выбрано: «Кошель марок»».
- 360px (iframe 360×760 inside the page, window could not be resized): Дастин dialogue (offer, locked option, plain answers) and journal (stage block, ending bonus, past stages, turn-in buttons) and history — no horizontal overflow (`scrollWidth` 341).
- Console errors: none. Backend logs of locations / notification / inventory / character / user services: no 5xx / tracebacks during the session.
- Cleanup: all `character_quests` of 761/763/764 for quests 990017–990030 deleted (progress / stage history / grants cascade), 763 back at 197. Gold/XP/items received stay. Demo quest and trees untouched.

---

## 6. Logging (filled by all agents — in Russian)

Running log of progress updates. Each agent writes brief Russian entries here.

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
[LOG] 2026-12-14 — PM: фича создана (этап B); пользователь спит, поручил идти по этапам до конца; запускаю архитектора, пока этап A на тестах
[LOG] 2026-12-14 — Architect: проведён анализ текущего кода (после бэкенда FEAT-219) и спроектирован этап B: этапы квеста (таблица quest_stages, неявный этап для старых квестов, развилки и концовки с прибавкой к награде, продвижение этапа внутри транзакции прогресса через условный UPDATE, история этапов, правила правки квеста, который уже взят), условия на ответах в диалогах (повторное использование quest_requirements + новые виды quest_active/quest_stage/quest_ending/has_item и «НЕ», скрыть или показать с замком), ветки через действие ответа quest_set_stage; миграция locations 066_quest_stages_b; 8 задач (3 backend последовательно, старт после закрытия FEAT-219; 2 frontend; QA; демо-квест «Амулет у дороги» в цепочке «Тропа Скитальца»; ревью); 15 решений по умолчанию на подтверждение пользователю в §3.13
[LOG] 2026-12-14 — PM: FEAT-219 закрыт (DONE), запускаю backend-задачу #1
[LOG] 2026-12-14 — Backend Dev: задача #1 завершена — миграция 066_quest_stages_b (quest_stages, character_quest_stages, quest_objectives.stage_id + индекс + FK только на MySQL, character_quests.current_stage_id/ending_stage_id, dialogue_options.conditions/quest_effect/show_locked; на локальной MySQL проверены upgrade, повтор после stamp 065 (идемпотентность), downgrade -1, upgrade); модели, схемы (этапы, stage_index, условия/ветка ответов с нормализацией), новый модуль quest_stages.py (stage_graph, enter_stage-захват, advance_stages, reconcile_holders), админка квестов (дифф этапов по id, все проверки §3.7 с loc, 409 на удаление этапа/квеста из диалога, предупреждения, stages_count), сохранение/проверка/предупреждения условий в деревьях диалогов, поля этапа в панели прогресса, маршрут переноса на этап; фикстуры тестов и пины головы миграций обновлены; полный pytest locations зелёный; живой прогон на локальной MySQL (без этапов→с этапами, удаление текущего этапа, перенос админом, обратно без этапов, 409 из диалога) — ок, данные убраны; документация обновлена
[LOG] 2026-12-14 — Backend Dev: отклонения: (1) маршрут переноса на этап защищён require_permission("quests:progress"), как сама панель прогресса, а не get_admin_user; (2) текст предупреждения развилки — «…ни один активный диалог не переводит с него дальше» (ветка уводит С развилки); (3) хранимый sort_order этапов = итоговый ранг по (sort_order, индекс в запросе); (4) у не-концовки ending_title молча сбрасывается (бонус — 422); stage_index у квеста без этапов игнорируется; (5) FK fk_qo_stage создаётся только на MySQL (SQLite не умеет ALTER constraint)
[LOG] 2026-12-14 — Frontend Dev: задача #4 завершена — в редакторе квеста переключатель «Задание из нескольких этапов» и новый QuestStagesEditor (карточки этапов: название, описание, «Концовка» с названием концовки и прибавкой деньги/опыт/предметы, «Следующий этап: по порядку / этап N» у обычного этапа, подсказка «Развилка» у этапа без задач, порядок вверх/вниз, удаление с подтверждением вместе с задачами), задачи сгруппированы по этапам с выбором этапа у каждой, при сохранении уходят stages + stage_index (выключение — stages: []), ошибки 422 показываются тостом с названием этапа/задачи и прямо на карточке; в панели «Игроки с заданием» — текущий этап игрока и «Перевести на этап» (PUT …/progress/cq/{id}/stage, с подтверждением), у целей — метка этапа; в редакторе диалогов у каждого ответа сворачиваемый блок «Условия и ветка» (DialogueOptionLogicEditor: все 8 видов условий с выбором задания/этапа/концовки/предмета/края/ступени, галочка «НЕ», «скрыть / показать с замком», ветка «Перевести задание на этап» с этапами «с»), предупреждения дерева, ошибки 422 до условия/ветки на самом ответе, legacy-поле condition возвращается как было; общие типы в types/quests.ts, строки наград вынесены в RewardItemRows; tsc и build в контейнере — ок; в Chrome на localhost открыты редактор квеста (включение этапов, добавление этапа) и дерева диалога (условие + ветка) — ошибок в консоли нет, ничего не сохранялось
[LOG] 2026-12-14 — Backend Dev: задача #2 завершена — предикат текущего этапа (quest_stages.STAGE_SCOPE_SQL) в движке событий, внутреннем update_quest_progress, доставках, проверке сдачи, предложениях сдачи и журнале; принятие сажает на первый этап (история via=start); продвижение этапа внутри транзакции каждого пути (пакет — после каждого события, остаток убийств боя идёт в следующий этап; auto_progress; доставка; галочка «Особое»; внутренний single); сдача: не на концовке → 400 «Задание ещё не завершено: текущий этап «S»», бонус концовки в одной выплате с базой и вариантом, захват по current_stage_id (смена ветки во время сдачи → 409, ничего не выплачено), ending_stage_id, reward_snapshot.ending, ответ + ending; журнал has_stages/at_ending/current_stage/past_stages; доска НПС — цели первого этапа + has_stages; сдача у НПС — готовность с учётом концовки, «текущий этап «S» ещё не финальный», бонус в суммах, ending; история ending + путь этапов; уведомление «Задание «X»: новый этап — «S»» (приоритет: можно сдать > этап > цель). Новый файл тестов test_quest_stage_engine.py (17 тестов), полный pytest locations зелёный; живой прогон на локальной MySQL (временный квест 990024: принятие, реальный пакет через HTTP, развилка, 400, перенос админом, уведомления, сдача с бонусом опыта, история) — ок, данные и опыт персонажа возвращены; документация обновлена
[LOG] 2026-12-14 — Backend Dev: отклонения задачи #2: (1) choice_text пройденного этапа в журнале и истории — ответ, данный НА этом этапе (в БД лежит на строке этапа, куда он привёл; сдвиг в quest_stages.choices_made_on); (2) number текущего этапа = пройдено по своему пути + 1 (не позиция в списке этапов — не раскрывает будущее); (3) current_stage дополнительно несёт бонус концовки (reward_currency/exp/items), в журнале база квеста остаётся отдельно; (4) ключ изъятия «Собрать» у квеста с этапами получил суффикс :s{stage} (после смены концовки — новое изъятие); (5) 409 при проигранном захвате только у квестов с этапами — у квестов без этапов прежний 404; (6) внутренний single-маршрут и /quests/internal/auto-progress по-прежнему без уведомлений (как и до этапа B); (7) ключ reward_snapshot.ending пишется только у квестов с этапами — снимок квестов без этапов прежней формы; (8) в test_quest_progress_session.py обновлена проверка сигнатуры вызова auto_progress_quests (новый transitions_out). Итог pytest locations: 4063 passed, 8 skipped
[LOG] 2026-12-14 — Backend Dev: задача #3 завершена — quest_requirements: новые виды условий quest_active / quest_stage / quest_ending / has_item (только сумка), флаг «НЕ» у всех видов, тексты диалога («задание «X» выполнено / ещё не выполнено», «взято задание», «на этапе», «завершено так», «нет предмета», «уровень ниже» и т.д.), фракционное задание — «секретное задание», удалённое задание/этап/предмет — условие не выполнено при любом «НЕ»; кэш на персонажа + prefetch (один запрос на вид чтения на весь узел). Диалог: GET и следующий узел choose фильтруют ответы по персонажу (не выполнено → скрыт или «с замком» + «Нужно: …»; без персонажа такие ответы не отдаются; ветка, которая уже не применима, скрыта; is_end по видимым). choose ответа с условиями/веткой: 400 «Выберите персонажа», гейт «Диалог с НПС» + тир НПС (403), повторная проверка условий (403 «Этот ответ сейчас недоступен» [— Нужно: …]), quest_set_stage: захват этапа (via=dialogue, текст ответа, НПС) + advance_stages, один коммит, уведомление после коммита, в ответе quest_update; двойной клик — без ошибки и без записи; другая ветка после выбора / не тот этап → 409 «Выбор уже сделан»; не взято → 409 «Задание не взято»; проигранный захват → откат + свежее чтение (тот же выбор = ничего, иной = 409). Обычные ответы — как раньше (без гейта и персонажа). GET диалога после talk_to завершает снимок чтения (commit). Новый файл тестов test_dialogue_branch_choose.py (24 теста); в test_quest_requirements.py «неизвестный вид» заменён (has_item теперь настоящий вид); живой прогон на локальной MySQL (временный квест 990025 + временное дерево у НПС 33, персонаж 761: публичный GET по HTTP, замок, выбор ветки, ready-уведомление, двойной клик, 409, гонка с устаревшим снимком REPEATABLE READ в обе стороны) — ок, всё удалено, демо-квесты 990017–990020 не тронуты; документация обновлена
[LOG] 2026-12-14 — Backend Dev: итог pytest locations после задачи #3: 4087 passed, 8 skipped. Отклонения задачи #3: (1) «уже на целевом этапе → ничего не делаем» проверяется ДО повторной проверки условий (двойной клик по сделанному выбору не даёт 403, даже если условие ответа уже не выполняется); (2) целевой этап ветки удалён → 403 «Этот ответ сейчас недоступен»; задание без этапов (current_stage_id NULL) → 409 «Выбор уже сделан»; (3) существование следующего узла проверяется до применения ветки (404 до любой записи); (4) quest_update дополнительно несёт stage_id, а stage_title/stage_id — этап, где игрок оказался после advance_stages; (5) GET диалога делает commit() после talk_to (конец снимка чтения); (6) «уровень ≥ 1» с «НЕ» — всегда не выполнено (без «НЕ» по-прежнему не показывается); (7) при проигранном захвате — rollback и свежее чтение строки (на MySQL REPEATABLE READ иначе видно старое значение)
[LOG] 2026-12-14 — Backend Dev: задача #7 завершена — на локалке через админ-API создан демо-квест 990026 «Амулет у дороги» (Петя 33, после «Знак Скитальца», 40 марок; этапы 20 «Находка» kill_mob_any в регионе 9 → 21 «Решение» развилка → 22 «Верность» концовка +120 опыта с rp_post ≥300 знаков к Пете / 23 «Выгода» концовка +150 марок без задач) и первые деревья диалогов: 11 у Пети (обычные ответы, ветка «Я принёс амулет гонца.», два эпилога по quest_ending) и 12 у Дастина Дурлэ (обычные ответы, ветка «Хочу продать амулет.», «Покажу редкий товар.» с замком has_item Эссенция огня ×10 — добывается на Токсичной жиле). Предупреждений нет. Проверено для Ашари 763 до взятия: ветки и эпилоги скрыты, без персонажа условные ответы не отдаются, у Дастина ответ с замком «Нужно: предмет «Эссенция огня» ×10» (фильтр вызван в контейнере только на чтение — пост-намерение 763 у Дастина истекло), choose → 409/403/400, взятие → 403. Прогресс не создавался. Скрипт scratchpad demo_chain_220.py; как пройти обе ветки — «Demo quest 5» в §4
[LOG] 2026-12-14 — Frontend Dev: задача #5 завершена — журнал: «Этап N» + название и описание текущего этапа, у развилки плашка «Развилка — ждёт выбора в диалоге», на концовке «Концовка: «…»» и прибавка к награде, сворачиваемые «Пройденные этапы» с «Ваш выбор: …» (будущие не показываются), в строке журнала «этап N»; «готово к сдаче» = цели выполнены И at_ending; сдача из журнала передаёт суммы база + бонус концовки и название концовки в окно выбора награды, тост после сдачи называет концовку; «Выполненные»: концовка и путь этапов с выбранными ответами; диалог с НПС: ответы с замком (неактивные, причина «Нужно: …»), character_id отправляется всегда при наличии персонажа, quest_update → тост + плашка над ответами + событие quest-updated (журнал обновляется) + перезагрузка сдачи у НПС, ошибки choose показываются текстом сервера, при 409 («Выбор уже сделан» / «Задание не взято») и 403 «Этот ответ сейчас недоступен» диалог открывается заново с корня; сдача у НПС (диалог и доска) — «Концовка: …» и итоговые суммы; на доске НПС чип «Многоэтапное задание»; типы QuestEnding/QuestCurrentStage/QuestPastStage/QuestUpdateNotice/CompletedQuestStage/DialogueOptionView в types/quests.ts. tsc и build в контейнере — ок; в Chrome на localhost журнал, история и диалог проверены на подменённых ответах API (данных демо-квеста #7 ещё не было, в БД ничего не менялось), 360px — без горизонтальной прокрутки, ошибок в консоли нет; живой выбор ветки — за ревью на демо-квесте
[LOG] 2026-12-14 — QA Test: задача #6 завершена — 246 новых тестов в locations-service: test_quest_stage_admin.py (146: миграция 066 — цепочка и одна голова, индексы под FK, up/down/up и недоприменённая схема на SQLite; схема этапов и все 422 с loc; дифф по id, порядок, stages: []; 409 при удалении этапа/квеста из диалога; предупреждения; reconcile_holders для каждого вида правки + постранично; перенос админом + право quests:progress; панель прогресса; сохранение условий/ветки в деревьях — нормализация, 422 до условия, предупреждения дерева), test_quest_stages.py (40: движок на всех путях — пакет, talk_to, доставка, «Особое», внутренний single; перенос убийств; развилки; явный next; концовки — база+вариант+бонус одной операцией, множитель опыта, предметы, снимок, ending_stage_id, collect по этапу; журнал/история — будущие этапы скрыты, сдвиг choice_text, концовка после удаления этапа; доска НПС и сдача; уведомления этап/готово/ничего при принятии; совместимость без этапов; чужой персонаж), test_dialogue_conditions.py (42: все 8 видов × «НЕ», маскировка фракций, висячие ссылки, видимость/замок, правила гейта choose, один запрос на вид), test_quest_branches.py (18: захват этапа, ретрай назад, эпилог quest_ending, гонки на двух реальных сессиях — ветка против переноса админом, против сдачи, смена ветки после изъятия collect, перенос админом против сдачи). Полный pytest locations в контейнере: 4333 passed, 8 skipped. Багов не найдено. Гонки на настоящем MySQL не гонялись: у пользователя БД нет прав на отдельную тестовую базу — проверено на aiosqlite с двумя сессиями
[LOG] 2026-12-14 — Reviewer: задача #8 — проверка завершена, результат PASS. Исправлено самим ревьюером: сдача квеста с этапами и «Собрать» — после фиксации отметки изъятия этап перечитывается заново, и если ветку за это время сменили, ответ 409 «Задание изменилось — откройте журнал снова» ДО того, как предметы заберут (раньше предметы забирались, а награда не выдавалась); добавлен тест. Миграция 066 прогнана down/up/down/up и повтор после stamp 065 на копии локальной БД (копия удалена). py_compile, tsc, build — ок; полный pytest locations — 4334 passed, 8 skipped (QA было 4333 + 1 новый тест ревьюера). Живая проверка в Chrome: редактор этапов (сохранение без изменений сохраняет id), деревья диалогов 11/12, перенос на этап из панели прогресса; обе ветки «Амулета у дороги» пройдены (Ашари — «Выгода», +190 марок; Аэлис — «Верность», +40 марок +120 опыта), уведомления этапа и готовности, развилка в журнале, ответ с замком у Дастина, эпилоги у Пети, история с концовкой и путём; сдача FEAT-219 через диалог у Дастина с выбором награды; 360px журнала и диалога; ошибок в консоли и 5xx нет. Предусловие «Знак Скитальца» и убийства закрыты через внутренний пакетный маршрут, перемещение Ашари 197↔453 — правкой локации в БД. Состояние квестов 761/763/764 по демо-квестам сброшено, Ашари снова на Холме Эха. Замечания на потом: двойной тост при выборе ветки (LOW)
[LOG] 2026-12-14 — PM: пользователь подтвердил все решения по умолчанию («Всё ок, оставляй как есть»)
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Этапы квеста: обычные (сами переходят дальше), развилки (ждут выбора в диалоге), концовки (можно сдавать, у каждой своя прибавка к награде). Квесты без этапов работают как раньше.
- Задачи считаются только текущего этапа; лишние убийства одного боя переходят в следующий этап; будущие этапы игроку не видны.
- Условия на ответах в диалоге: квест взят/выполнен/на этапе/с концовкой, есть предмет, уровень/репутация/слава, у каждого «НЕ»; невыполненное — скрыто или с замком.
- Ветки: ответ в диалоге переводит квест на этап; повторный клик безопасен; гонки с выдачей награды закрыты (409, ничего не платится).
- Журнал: текущий этап, пройденные этапы с выбранными ответами; история — концовка и путь.
- Админка: редактор этапов, условия и ветки в редакторе диалогов, ручной перевод игрока на этап.
- Демо-квест «Амулет у дороги» (две концовки, эпилоги у Пети, ответ с замком у Дастина) пройден ревьюером по обеим веткам; заодно проверена сдача квеста через диалог (этап A).
- Тесты: +246 QA + тесты разработчиков; locations 4334 passed.

### Что изменилось от первоначального плана
- Ревьюер закрыл гонку «смена ветки во время сдачи»: этап перепроверяется до того, как забираются предметы.
- Предмет «амулет» в демо не выдаётся (нет такой механики) — условие с замком проверяет «Эссенцию огня» ×10.

### Оставшиеся риски / follow-up задачи
- После выбора ветки показываются два одинаковых тоста (свой + из колокольчика) — косметика.
- 15 решений по умолчанию (§3.13) ждут подтверждения пользователя.
- Гонки проверены на SQLite с двумя сессиями, не на настоящем MySQL.
