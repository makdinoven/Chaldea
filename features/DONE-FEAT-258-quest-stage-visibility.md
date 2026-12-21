# FEAT-258: Показ этапов задания заранее

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-21 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Код начинать после FEAT-257 (общие файлы).

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Будущие этапы скрыты во всех заданиях. Игрок отыгрывает этап («Скопировать книгу»), додумывает, что будет дальше, и следующий этап выставляет персонажа глупо.

### Бизнес-правила
- У задания переключатель «Показывать этапы заранее». Обычные — включён, мировые — выключен (в том числе для уже созданных); меняется вручную в админке.
- Включён: путь виден до взятия (карточка у жителя, доска, прочие источники) и в журнале; текущий этап выделен, будущие приглушены.
- Путь показывается до первой развилки включительно, дальше «Дальше зависит от вашего решения». Ветки, концовки и их награды не отправляются на клиент.
- Выключен: сервер не отправляет будущие этапы (как сейчас), у цели пометка «Что будет дальше, пока неизвестно».
- ИИ-жителям будущие этапы скрытых заданий не передаются.

### Edge Cases
- Задание без этапов; развилка первым этапом; этап ведёт сразу в концовку; `next_stage_id` не по порядку.
- Последний этап скрытого задания: пометка не должна обещать продолжение, которого нет, и не должна выдавать, что этап последний.

### Вопросы к пользователю (если есть)
- [x] Показывать путь до взятия → да.
- [x] В пути видны только названия этапов и цели, описания будущих этапов не отправляются → да.
- [x] 23 обычным заданиям с сюрпризом (первая таблица `stage_texts_audit\spoilers.md`) показ выключить → да.
- [x] (решение PM, сообщено владельцу) Последний этап с целями виден в пути обычным шагом, без пометки «концовка» и без её названия, если оно отличается от названия этапа.
- [x] (решение PM, сообщено владельцу) На последнем этапе скрытого задания журнал как сейчас показывает «Концовка: …», пометки «дальше неизвестно» там нет.
- [x] ИИ-жителям будущие этапы не передаются ни для каких заданий.
- [x] Проверка текстов → запустить сразу, правки заливать после одобрения.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Paths are relative to `services/locations-service/app/` (backend) and `services/frontend/app-chaldea/src/` (frontend). Line numbers as of `a4ad6523`.

### Affected services
Only locations-service and the frontend. No other service reads `has_stages` / `stages` / the quest card. No Nginx, Docker, env or dependency change. Pydantic v1, async SQLAlchemy.

### Stage graph
- `quest_stages.py`: `Stage` (:61), `StageGraph.first` / `next_of` (:82-93; explicit `next_stage_id` if it exists in the quest, else the next stage by `(sort_order, id)`), `stage_graphs()` (:95) loads any number of quests in **two** queries (stages; objective ids). A fork = not an ending and no objectives (`is_fork`, :71).
- `crud.validate_stage_plan` (:7146) requires at least one ending and forbids cycles of normal stages, self links and a normal stage with no next one. Loops through dialogue choices are possible: history rows repeat and `current_stage.number` counts them.
- A dialogue answer can also move the holder off a **normal** stage (`apply_option_effect`, crud.py:5224; the stage need not be a fork).
- Party quests: every participant has their own `character_quests` row with its own `current_stage_id`; the rows move together (`quest_party.stage_mirror_rows`). Nothing special is needed for the path.

### Where quests are shown to a player
| Surface | Builder |
|---|---|
| NPC quest window `GET /npcs/{id}/quests` (main.py:5697) | `crud.get_available_quests_for_npc` (:9667) -> `_quest_cards` |
| Board `GET /boards/{id}/quests` (main.py:6117) | `_board_views` -> `_quest_cards` (:9983) |
| Item / place | `quest_sources._source_card` (:103), discoveries (:345) -> `_quest_cards` |
| GM offers | `quest_assign.py:297` -> `_quest_cards` |
| Journal `GET /quests/active` (main.py:6053) | `crud.get_active_quests` (:10453) + `_journal_stage_fields` (:10414), response model `ActiveQuestRead` |

`_quest_cards` (:9699) already loads all graphs of the list in one call (:9752) and sends the first stage's objectives only (:9803). The journal loads the graphs too (:10421). **So the path needs no new query.** The card routes return plain dicts (no response model filters them).

History, failed quests, leads, letters, `offered_quest` under an AI post and `quest_update` notices list only passed stages, titles or the current stage. They stay as they are.

### Who else reads the same builders
- AI prompt: `npc_ai_context._offerable_quests` (:390) reads the NPC cards but copies **named fields only** (title, description, `objectives` = first stage). `_active_from_npc` (:414) and `load_affairs` (:441) read only the current stage by SQL. A new card key does not reach the prompt; adding stages to `objectives` would.
- `npc_offers.py` (:94, :115), `npc_capabilities.py:92`, `quest_leads.py:273`: status / lock / title only.
- `test_quest_boards_qa.py` `NPC_LIST_GOLDEN` (:930) compares the whole NPC card, so an additive key must be added there.

### Admin
- `Quest.is_world` (models.py:706). `create_quest` (crud.py:8371), `update_quest` (:8707, `effective_world` :8736, set :8959), `QuestCreate` / `QuestUpdate` / `QuestRead` (schemas.py:2887 / 2989 / 3096).
- `PUT /admin/quests/{id}` (main.py:5380) is already a safe partial update: every `QuestUpdate` field is optional, `exclude_unset=True`, absent = unchanged. Stages, objectives and holders are reconciled only when `stages` / `objectives` are sent.
- Alembic head: `091_post_quest_choices`. The head is asserted in 11 test files (`grep -rln 091_post_quest_choices tests --include=*.py`).

### Frontend
- Cards: `components/pages/LocationPage/QuestOfferCard.tsx` (summary with objectives :91-117; used by discoveries, read notes, GM offers), `QuestBoardModal/BoardNoteDetail.tsx` (:72-91, parchment), `NpcQuestsModal.tsx` (its own card, shows **no** objectives today). Two of them say «Задание из нескольких этапов — дальнейшие откроются по ходу дела».
- Journal: `components/ProfilePage/QuestsTab/QuestDetail.tsx` (current stage :337, passed stages :379, objectives :421). On an ending it already shows «Концовка: «…»» with the bonus.
- Editor: `components/AdminNpcsPage/QuestEditor.tsx` (world block :2202, quest type :2103, form load :893, payload :1386). All files are already `.tsx` + Tailwind.

### Content facts (prod dump from the text audit, `stage_texts_audit/_work/quests.json`)
1248 quests, all staged: 938 ordinary, 310 world. From the start, 879 ordinary quests run straight to an ending and 59 to a fork (17 of them start with it). In every straight quest the ending stage has objectives («вернуться и сдать»), so leaving it out would hide the last step. Future objective texts are at most 122 characters, no HTML; riddle objectives read «Ответить на загадку» (the question is in `params`). Ids of the 23 quests to switch off all exist, are ordinary and staged.
Two quests (1555 world, 1559 ordinary) branch from an escort stage straight into two endings, without a fork stage: a plain walk would show the first ending as if it were certain.

### Risks
- Leaking an ending or a branch -> one pure function builds the path from a whitelist of fields.
- World quests shown after a half-applied migration -> see the migration rule in 3.2.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Summary
One boolean on `quests`, one pure function over the already loaded `StageGraph`, one new key `stage_path` in the quest card and in the journal entry, one shared frontend component, one checkbox. No new endpoint, table, query or permission.

### 3.2 DB: migration `092_quest_show_stages` (revises `091_post_quest_choices`)
```sql
ALTER TABLE quests ADD COLUMN show_stages BOOLEAN NOT NULL DEFAULT 1;  -- if the column is missing
UPDATE quests SET show_stages = 0 WHERE is_world = 1;                  -- ALWAYS, also when the column was already there
```
The UPDATE is not tied to «column just added»: MySQL commits DDL at once, so a run that died between the two steps would otherwise leave all world quests open on the retry. Alembic does not rerun a finished revision, so manual choices are safe. Downgrade drops the column (manual choices are lost). Follow the shape of `083_quest_hide_source_hint.py`. The 23 ids are prod data and are **not** in the migration.
Model: `show_stages = Column(Boolean, nullable=False, default=True, server_default=text("1"))`.

### 3.3 Admin semantics (`show_stages: Optional[bool] = None` in `QuestCreate` and `QuestUpdate`, `show_stages: bool = True` in `QuestRead`)
| Case | Result |
|---|---|
| Create, absent / null | `not is_world` |
| Create / update, explicit value | that value, for ordinary and world alike |
| Update, absent / null, `is_world` does not change | unchanged |
| Update, absent / null, `is_world` changes | reset to `not effective_world` |

The last row makes the switch safe by default: a quest turned into a world one is hidden even when a script sends only `is_world`. `QuestRead` treats NULL of a transient quest as on (like `consume_source_item`).
The flag is read on every request, so a change applies at once to quests already taken.

**After the deploy:** 23 calls `PUT /locations/admin/quests/{id}` with body `{"show_stages": false}` for 1005, 1006, 1010, 1021, 951, 960, 1540, 872, 878, 889, 852, 856, 862, 865, 867, 902, 1030, 1034, 1035, 588, 964, 974, 933; then GET each one and compare it with the copy made before. The PUT re-validates the stored quest, so a refusal means older bad data: report it, do not force it. No bulk route is added: 23 one-field calls do not justify one.

### 3.4 Computing the path (`quest_stages.py`, pure)
`stage_graphs()`: its second query also selects `description, target_count`; `Stage` gets `objectives: List[dict]` (`{"description", "target_count"}`) next to `objective_ids`. Still two queries.

```
visible_path(graph, start) -> {"stages": [{"title", "objectives": [{"description", "target_count"}]}], "decision_ahead": bool}
  forkless = graph has no fork stage and at least 2 endings     # 1555 / 1559: the branch is made without a fork
  cur = start; seen = {}
  while cur and cur.id not in seen:
      add cur
      if cur.is_ending: stop
      if cur.is_fork: decision_ahead = True; stop               # the fork itself is shown
      nxt = graph.next_of(cur)
      if nxt is an ending and forkless: decision_ahead = True; stop   # that ending is NOT shown
      cur = nxt
```
- `start` = `graph.first` for a card, the holder's `current_stage_id` for the journal. A decided fork is behind the holder, so the walk continues along the chosen branch. Passed stages come from the existing `past_stages` (real history).
- `next_of` is reused, so order and `next_stage_id` always match the engine. `seen` stops a loop in old bad data; a loop through a dialogue passes a fork and stops there.
- A straight quest's last stage is shown as an ordinary step: title and objectives. **`is_ending`, `ending_title`, descriptions, rewards, fail conditions, option texts, `params`, `target_id`, target names, objective types and stage ids are never in `stage_path`.** The response does not mark the last stage as an ending.
- No trimming of objective texts: they are short, and the place and NPC in brackets are what the player needs.

### 3.5 API contract (additive)
Quest card (all five surfaces) and `ActiveQuestRead` get:
```
stage_path: Optional[QuestStagePathRead] = None
class QuestStagePathStep(BaseModel):  title: str; objectives: List[QuestStagePathObjective] = []
class QuestStagePathObjective(BaseModel):  description: str; target_count: int = 1
class QuestStagePathRead(BaseModel):  stages: List[QuestStagePathStep]; decision_ahead: bool = False
```
| `has_stages` | `stage_path` | Meaning |
|---|---|---|
| false | null | no stages: no path, no note |
| true | object | shown; `stages[0]` = the first stage (card) / the current stage (journal) |
| true | null | hidden: the client shows the note |

A hidden quest sends the same `null` on every stage, so the response says nothing about the number of stages or whether this one is the last. `objectives`, `current_stage`, `past_stages` and `has_stages` do not change.
- `_quest_cards`: `visible_path(graph, graph.first)` when `getattr(q, "show_stages", False)`; a missing flag hides (fail closed). An already taken quest's card shows the same start path, as its `objectives` do today; the live position is in the journal.
- Journal: append `q.show_stages` as the **last** column of the `get_active_quests` SELECT (rows are read by index) and pass it to `_journal_stage_fields`. No valid current stage -> `null`.

### 3.6 AI residents
Nothing is added to the prompt, for hidden **and** for shown quests. For hidden ones it is the rule. For shown ones it is a recommendation: the resident would start retelling or skipping steps the player has not reached, and every reply would cost more tokens. The player reads the path in the quest window. A comment in `_offerable_quests` says that `stage_path` must not be copied, and a test guards it.

### 3.7 Frontend
New `components/CommonComponents/QuestSteps.tsx` (Tailwind, no `React.FC`), used everywhere:
- **Cards** (`QuestOfferCard` summary, `BoardNoteDetail` with `tone="parchment"`, `NpcQuestsModal` above the rewards). With `stage_path`: header «Что предстоит», a numbered list; step 1 in normal text, the following ones muted, objectives under each title in small text. With `decision_ahead`: last line «Дальше зависит от вашего решения» with the fork icon. Without `stage_path`: «Что сделать» with the first stage's objectives, plus the note «Что будет дальше, пока неизвестно» when `has_stages`. The old sentence «Задание из нескольких этапов…» is removed. Step 1 is not highlighted as current when `player_status === 'active'`.
- **Journal** (`QuestDetail`): below the objectives of the stage, block «Дальше по заданию»: the current stage as a highlighted title line (its objectives are already above), the future ones muted with their objectives, numbered from `current_stage.number`. Shown only if there is more than one step, or `decision_ahead` while the stage is not `awaiting_choice` (the fork banner already says it). Passed stages keep their own collapsible list.
- **Journal, hidden quest**: the note under the objectives on every stage. It is left out only where the existing «Концовка: «…»» block is shown: the journal itself has already announced the ending there (current behaviour, not changed).
- 360px: one column, `min-w-0 break-words`, no horizontal scroll, text not smaller than the neighbouring blocks.
- **Editor**: checkbox «Показывать этапы заранее» right after the «Мировое событие» block. Hint: «Игрок видит названия этапов и цели до первой развилки — до взятия и в журнале. Описания, ветки и концовки не показываются. Для мировых заданий по умолчанию выключено». New quest: on. Ticking / unticking «Мировое событие» sets it to the opposite at once and it can be changed back before saving. A quest type change that drops the world flag switches it on; one that does not drop it leaves it alone. The value is always sent.
- No new API calls, so no new error handling.

### 3.8 Security
No new endpoint. The card and journal routes keep `require_private_access`, the admin routes `get_admin_user`; no new permission. Hidden stages are cut on the server, not in the browser. Input: one boolean validated by Pydantic.

### 3.9 Data flow
```
Player -> GET npc / board / item / place / offers -> _quest_cards -> stage_graphs (2 queries, whole list) -> visible_path(first)
Player -> GET /quests/active -> _journal_stage_fields -> the same graphs -> visible_path(current stage)
Admin  -> PUT /admin/quests/{id} {show_stages} -> quests.show_stages -> next read
AI     -> _offerable_quests -> named fields only (stage_path ignored)
```

### 3.10 Rollout, rollback, known limit
- Additive in both directions: an old client ignores `stage_path`, and a new client with an old server shows the note. Rollback: revert the code; the column may stay (it has a default) or be dropped by the downgrade.
- Between the deploy and the 23 PUTs those quests show their path for a few minutes. Run the PUTs right after the deploy.
- Limit: if a quest has a fork stage **and** also lets a dialogue pull the player off an earlier ordinary stage, the path shows the ordinary route. There is no such quest in the dumps checked; an editor can switch the display off.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Migration, model, schemas, create / update rules (3.2, 3.3); `stage_graphs` + `visible_path` (3.4); `stage_path` in cards and journal (3.5); the comment in the AI context (3.6). Update the service doc | Backend Developer | DONE | `services/locations-service/app/`: `alembic/versions/092_quest_show_stages.py`, `models.py`, `schemas.py`, `crud.py`, `quest_stages.py`, `npc_ai_context.py` (comment only); `docs/services/locations-service.md` | — | `py_compile` passes. Upgrade / downgrade / upgrade works on local MySQL, and an upgrade with the column already present still switches world quests off. `stage_path` matches the 3.5 table on all five surfaces. The number of SQL queries per list does not grow. `PUT {"show_stages": false}` changes only that field |
| 2 | `QuestSteps` component, cards, journal, editor checkbox, types (3.7) | Frontend Developer | DONE | `services/frontend/app-chaldea/src/`: `components/CommonComponents/QuestSteps.tsx` (new), `components/pages/LocationPage/QuestOfferCard.tsx`, `components/pages/LocationPage/NpcQuestsModal.tsx`, `components/pages/LocationPage/QuestBoardModal/BoardNoteDetail.tsx`, `components/ProfilePage/QuestsTab/QuestDetail.tsx`, `components/ProfilePage/QuestsTab/questModel.ts`, `components/AdminNpcsPage/QuestEditor.tsx`, `types/quests.ts` | — for the code (contract fixed in 3.5), #1 for the live check | `npx tsc --noEmit` and `npm run build` pass. Shown, hidden, fork and stageless quests look as in 3.7 in the NPC window, on a board, in a read note / discovery / GM offer and in the journal. Nothing overflows at 360px. The checkbox saves, reloads and follows the world flag |
| 3 | Tests. `visible_path`: straight, fork first, fork later, first stage leads straight to an ending, `next_stage_id` out of order, `(sort_order, id)` fallback, loop, forkless branch (1559), start inside a branch. Leak test: the exact key set of `stage_path`; descriptions, ending titles, rewards, riddle questions / answers and other branches are nowhere in the card JSON. Hidden quest: the same `null` on every stage, the last included; stageless. Journal: before and after a decided fork, party member. Every row of the 3.3 table, access (player -> 403) and a non-boolean value -> 422. Card on all five surfaces. AI: a future stage of a shown and of a hidden quest is absent from the prompt. Query count. Migration 092. Update the golden card and the Alembic head in the existing tests | QA Test | DONE | `services/locations-service/app/tests/test_quest_stage_path.py` (new), `tests/test_quest_boards_qa.py`, the test files that assert head `091_post_quest_choices` (in `test_quest_choice_post.py` only if it asserts the head: its check of revision 091 itself stays) | #1 | The new tests and the whole locations-service suite pass in the container; no existing test is weakened |
| 4 | Final review: rules of section 1, leak check on real responses, cross-service check, tsc / build / pytest / py_compile, live check (local stand, 360px included) | Reviewer | DONE (part E only, see Review #2) | all | #1, #2, #3 | Checklist passed, no console or 5xx errors. A raw response of a hidden and of a shown forked quest was inspected by hand |

After the deploy (PM, not a developer task): the 23 PUTs from 3.3.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-21
**Result:** PASS (A, B, C and D). Scope: the whole uncommitted tree. A = FEAT-258; B = notebook statuses and the follow-up rumour (FEAT-249); C = what the AI resident knows about the player's quests (FEAT-257); D = stat upgrade and lost perks (character-attributes-service). `features/FEAT-259-*.md` appeared during the review and is not part of it.

#### Findings (none blocking)
| # | File | Severity | Description | Assigned To |
|---|------|----------|-------------|-------------|
| 1 | `quest_leads_text.py` (`_RUMOUR_PARTING`), `quest_leads.py` (`record_follow_up`) | LOW | The lead always reads as a farewell from the giver, also when the quest was turned in from the journal, on a board or to another resident. Seen live: the character stood in «Холм Эха», the record says «Уже собрался уходить, а Юлиас добавляет…», Юлиас is in another location | Backend Developer |
| 2 | `quest_letters.py` (`_follow_up_safely`), called from `main.py` `_after_quest_completion` | LOW | The search runs inside the turn-in request, without a time limit, once per party member. It cannot break or roll back a turn-in (after the commit, errors swallowed), only delay the answer. A search took 118 ms on the small dev DB; a guard or innkeeper giver searches a whole region (at most 60 candidates). Suggest `wait_for`, like the 1.5 s cap of the post hook | Backend Developer |
| 3 | `quest_leads.py` `_journal_views` (failed before missed) | LOW | A world quest the character held and somebody else finished first reads «провалила дело» / «зря взялась», not «опоздала». Covered by a test, so deliberate; wording question for the owner | PM |
| 4 | `npc_ai_context.py` `load_affairs` / `_affair_facts` | LOW | The resident is told the quest description also when the quest is directed against him (steal from him, spy on him), and is told not to deny it. The current stage text already reached him before; the description widens this. Needs a content check, no code defect | PM / content |
| 5 | `npc_ai_context.py`, `npc_ai.py` `rewrite_memory` | LOW | Prompt growth: up to 3 quests of roughly 4 000 characters each, sent twice (reply + memory). Bounded by the limits; typical size is a few hundred characters. Watch the daily cost | PM |

#### What was checked in the code
- A: `visible_path` is a whitelist; loops end by `seen`; a fork stops the walk; an ending behind a forkless branch is not shown. A missing flag hides. The four rows of 3.3 match the code. Migration 092 sets world quests to 0 on every run.
- B: active wins over completed, completed over failures; a retakeable failure reopens the lead, a cooldown reads as «рано». Follow-up: no duplicate (`source_quest_id` + unique lead row), only quests takeable now, hidden-source and secret-faction quests excluded by the shared gates.
- C: only the current stage and stages really passed are read; both publish routes collect the chips before the post counts and pass only recorded ones.
- D: `reconcile_perks` gets the request's session, but the coroutine only awaits meanwhile, so it is never used by two threads at once; `attr` is reloaded lazily after the commit, as before. A certain failure still revokes, unknown neither grants nor revokes. The other callers treat None as false (`crud.py` title check, `evaluate_perks`). The upgrade is the only `async def` route that reconciles; all the others are sync and already run in worker threads.

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS; `npm run build` — PASS
- [x] `py_compile` (14 files of locations-service, 2 of character-attributes-service) — PASS
- [x] `pytest`, targeted — locations-service 399 passed (5 files); character-attributes-service 95 passed, 1 xpassed (2 files)
- [x] Full locations-service run (started by PM, 5 shards): 7525 passed, 3 failed, all in `TestHisOwnPart`. The failing tests used mob 1, the fixture has mob 4; the file was corrected at 16:37, while that run was going. The current file passes, alone and after neighbouring files. The full suite was not repeated on the final file
- [x] Migration 092 down / up on the dev MySQL — PASS: 42 ordinary quests on, 2 world quests off
- [x] `git diff --check` — no whitespace errors; `docker compose config` — PASS

#### Live Verification Results (localhost, characters Годрик and Аэлис)
- Notebook: taken not struck through, done struck through, failed and missed dimmed with a red note; the record changed after a turn-in and on the tab's «visible» event (dispatched by script).
- A real turn-in from the journal gave exactly one follow-up lead and one notification; a second attempt wrote nothing.
- NPC window: shown forked path up to the fork, hidden quest with the note, an accepted quest stays with «Задание принято». Journal: path from the current stage.
- Raw card of a shown and of a hidden forked quest, the hidden quest's journal entry and the AI prompt: no future stage, ending or future objective of the hidden quest.
- 360px (frames of that width): no horizontal overflow. No console errors.
- D: two one-point upgrades of a level 6 character: 16 of 16 perk rows unchanged, the timed one answered 200 in 314 ms.
- Not seen live: a real AI reply (no model calls), publishing a post with a quest chip, board / find / GM offer cards, the editor checkbox, the FEAT-257 confirmation text, party turn-in, an unanswered character-service.
- Test data removed, characters restored. The down / up run reset `show_stages` on the dev DB to the defaults; earlier manual choices there, if any, were not recorded.

### Review #2 — 2026-12-21 (part E: labels «Живучесть» / «Выносливость»)
**Result:** FAIL for E (one line left). A–D stay PASS. `features/FEAT-260-*.md` appeared meanwhile and is not reviewed.

#### Issues Found
| # | File:line | Severity | Description | Assigned To | Status |
|---|-----------|----------|-------------|-------------|--------|
| 1 | `components/ProfilePage/PerksTab/PerkDetailModal.tsx:111` | MEDIUM | The perk CONDITION on `endurance` still reads «Выносливость N+». Seen live on the active perk «Всегда готов бежать» (endurance >= 100): «Выносливость 100+», bonus «+5 к выносливости» (stamina). The player raises the wrong stat. Should be «Живучесть» | Frontend Developer | DONE |
| 2 | `components/Admin/PerksPage/PerkForm.tsx:91`, `Admin/TitlesPage/TitleForm.tsx:59`, `Admin/CharactersPage/tabs/AttributesTab.tsx:52`, `Admin/MobsPage/AdminMobTemplateForm.tsx:32`, `Admin/DungeonsPage/editor/PropertyPanel.tsx:85` | LOW | Admin forms still call `endurance` «Выносливость»; an editor picks the wrong stat. Not blocking | Frontend Developer | OPEN |
| 3 | `components/ProfilePage/TitlesTab/TitleCard.tsx:74` | LOW | `current_stamina` is still «Тек. стамина» next to the corrected labels. Not blocking | Frontend Developer | OPEN |

#### Checks
- [x] `npx tsc --noEmit`, `npm run build`, on the final tree with these edits — PASS
- [x] Live: perks «Начинающий охотник», «Вертлявый», «Деньги нужны в дороге» (endurance) read «+5 к живучести», stamina perks «+5 к выносливости»; no console errors. The title card, gem window, bestiary and the new resistance labels were read in code only.

---

## 6. Logging (filled by all agents — in Russian)

[LOG] 2026-12-21 — PM: владелец утвердил правила; фича создана, код после FEAT-257, проверка текстов запущена отдельно

[LOG] 2026-12-21 — PM: проверка текстов готова (1248 заданий, 36 правок в 34, chaldea_demo_quests\stage_texts_audit\), ничего не залито; предложено владельцу: в пути показывать только названия этапов и цели, без описаний; 23 обычным заданиям выключить показ (список в spoilers.md) — ждёт ответа

[LOG] 2026-12-21 — PM: владелец одобрил правки текстов и скрытие пути у 23 заданий, запускаю заливку текстов (правка 11 снята: Авелана — фамилия рода)

[LOG] 2026-12-21 10:59 — Architect: анализ и проектирование готовы: переключатель show_stages (миграция 092), путь считается на сервере без новых запросов, 4 задачи; ИИ-жителям будущие этапы не передаются

[LOG] 2026-12-21 11:23 — Backend Dev: задача #1 завершена: флаг show_stages (миграция 092, вверх/вниз/вверх и недоделанный запуск проверены на локальном MySQL), `visible_path`, `stage_path` в карточках и журнале, документация сервиса; контракт 3.5 не менялся

[LOG] 2026-12-21 11:23 — QA: задача #3 завершена: 79 новых тестов в test_quest_stage_path.py; старый тест «будущие этапы не отправляются» теперь проверяет задание с выключенным показом, рядом добавлен такой же для включённого; плавающий тест test_houses.py (не связан с фичей) дописан в ISSUES.md

[LOG] 2026-12-21 15:51 — Frontend Dev: задача #2 завершена: этапы в карточках и журнале, галочка в админке; проверено вживую (житель, доска, находка, журнал, развилка, скрытое, без этапов, 360px), tsc и сборка проходят. Заодно два огреха FEAT-257: точка в подтверждении решения; взятое задание больше не пропадает из окна жителя

[LOG] 2026-12-21 16:55 — Reviewer: проверка завершена, результат PASS по всем частям (этапы, записная книжка, ИИ-жители, перки при прокачке); 5 замечаний низкой важности в разделе 5, тестовые данные убраны

[LOG] 2026-12-21 16:58 — Reviewer: подписи характеристик (часть E) — FAIL: в условии перка живучесть всё ещё названа выносливостью (PerkDetailModal.tsx:111); остальные части PASS, tsc и сборка проходят

[LOG] 2026-12-21 — PM: подписи живучести из ревью №2 исправлены (перки, титулы, админка), tsc и сборка проходят; фича закрыта

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Путь этапов виден до взятия задания (карточка жителя, доска, находка, предложение ГМ) и в журнале; у задания есть переключатель «показывать путь».
- Записная книжка: завершённые задания зачёркиваются, проваленные помечаются; после сдачи задания, не открывшего ничего нового, житель даёт одну зацепку.
- ИИ-жители знают, с каким делом пришёл игрок и какова их роль в нём, даже если задание выдал другой.
- Перки за уровень, деньги и задания больше не слетают, когда другой сервис не ответил (вложение очков).
- Подписи живучести и выносливости исправлены.

### Остаётся
- Замечания ревью низкой важности №1, №3 и №4 — в FEAT-260; рост промпта ИИ — следить за расходом.
- После выкатки выключить показ пути у 23 заданий с сюрпризом.
