# FEAT-251: Условия на персонажа в заданиях и диалогах (пол, класс, раса, титул)

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-19 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Лорадмин просит задания и ветки, доступные только определённым персонажам. Пример — Джестина ан Рошфор-Люмьер, «Поиски супруга»: ветка «Я сам» только для **мужчины-мага 35+ уровня** (`chaldea_demo_quests/mattanheim_lore_requests/proposal.md`, карточка 15 и раздел 4, объём S). Сейчас в условиях есть уровень, задания, репутация, слава, предметы и «память мира», но нет пола, класса и расы. Владелец одобрил («можно не откладывать»).

### Бизнес-правила
- Новые виды условий в **условиях взятия задания**, **условиях ответа в диалоге** и (автоматически, тот же список) **условиях доступа к доске**:
  - **пол** персонажа (мужской / женский / бесполый);
  - **класс** (один или несколько: «Маг», «Воин или Плут»);
  - **раса / подраса** (одна или несколько рас и/или подрас — «любая из»);
  - **есть титул** X (дёшево — делаем сразу).
- Каждое условие можно перевернуть флагом «НЕ», как остальные.
- Закрытое задание / ответ показывает привычное «Нужно: …» («Нужно: уровень 35; пол: мужской; класс: Маг»).
- В условия провала новые виды **не** добавляем (пол/класс/раса не меняются по ходу задания).
- «Зацепки» (FEAT-249): задание, закрытое полом/классом/расой, игроку **никогда** не станет доступно — такую «рано»-зацепку не пишем и «!» не ставим. Нехватка титула — обычное «рано» (вид «прочее»).
- Групповое задание: условия взятия проверяются у каждого участника (как сейчас).

### UX / Пользовательский сценарий
1. Админ в редакторе задания (или ответа в диалоге) добавляет условие «Пол: мужской», «Класс: Маг», «Уровень 35».
2. Персонаж-женщина видит ответ «Я сам» закрытым с «Нужно: пол: мужской» (если у ответа включено «показывать закрытым») или не видит его вовсе.
3. Мужчина-маг 35 уровня выбирает ветку.

### Edge Cases
- Класс / раса / подраса / титул удалены → условие «больше не выполнимо» (как с удалённым предметом).
- Подраса не той расы, что выбрана — не ошибка: «раса X **или** подраса Y».
- У персонажа нет подрасы / класса в данных — условие не выполнено.

### Вопросы к пользователю (если есть)
- [ ] См. Open questions в §3 (Q1–Q3) — у всех есть рекомендации.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | 4 new requirement kinds (evaluator + context reads + texts), payload normalisation, reference validation, FEAT-249 lock handling | `app/quest_requirements.py`, `app/schemas.py` (`DIALOGUE_CONDITION_KINDS`, `normalize_dialogue_condition`), `app/crud.py` (`_validate_condition_refs` + the dialogue-option ref check), `app/quest_leads.py` (`lock_kind`, `gate_details`) |
| frontend | 4 kinds in the shared condition editor, types, labels, hints | `src/types/quests.ts`, `src/components/AdminNpcsPage/QuestConditionListEditor.tsx` |
| character-service | none (tables are read directly from the shared DB; existing public lists reused by the admin UI) | — |

### Existing Patterns
- Requirement framework (`quest_requirements.py`, FEAT-219/220/221/227): a record `{kind, ...params, not}`; `requirement_from_dict(raw, allowed)`; per-kind async evaluator returning `_Outcome(met, text, text_not, broken)`; lazy per-request `RequirementContext` caches; `prefetch` batches ids; `evaluate()` applies `not` and `broken` uniformly; `locked_reason()` builds «Нужно: …».
- Three consumers share `DIALOGUE_CONDITION_KINDS` (both in `quest_requirements.py` and the duplicate tuple in `schemas.py:1326`): dialogue options (`crud.filter_dialogue_options` / `_condition_requirements`, `show_locked`), quest take conditions (`take_requirements`, `crud.quest_requirement_results`, `quest_notify` unlock pushes), board access conditions (`schemas` + `crud.py:8021`). Adding a kind to both tuples enables it in all three.
- `FAIL_CONDITION_KINDS` is a separate tuple — untouched.
- Data: `characters.sex` ENUM('male','female','genderless'), `characters.id_class`, `id_race`, `id_subrace`; `classes(id_class, name)`, `races(id_race, name)`, `subraces(id_subrace, id_race, name)`, `titles(id_title, name, is_active)`, `character_titles(character_id, title_id)` — all character-service tables in the shared MySQL, already read by locations-service raw SQL elsewhere (`characters`, `titles` in `crud.reward_titles`).
- Party quests: `crud._take_block` runs the take requirements for the leader AND every member (`crud.py:10196-10219`) — new kinds inherit that.
- Admin UI: one shared `QuestConditionListEditor.tsx` (used by `QuestEditor.tsx` take conditions, `DialogueOptionLogicEditor.tsx`, `QuestBoardsEditor/BoardForm.tsx`, `QuestStagesEditor.tsx`, `QuestTimeFailSection.tsx`). Kind lists come from `types/quests.ts` (`DIALOGUE_CONDITION_KIND_LABELS`, `FAIL_CONDITION_KIND_LABELS`). Pickers available: `constants/npc.ts` (`NPC_SEXES`, `NPC_CLASSES`), `GET /characters/races` (races with subraces; used by `AdminNpcsPage.tsx:148`), `GET /characters/classes`, `TitleSelect` from `components/Admin/FactionsPage/adminShared.tsx` (already used by `QuestEditor.tsx:2112`).
- FEAT-249: `quest_leads.lock_kind()` maps unmet kinds to `level / reputation / fame / faction / other`; `_lock_is_chain_only()` makes a chain-only lock ineligible for an «рано» lead (Q1 of FEAT-249). `gate_details()` returns `GateDetail(status ∈ ready|early|chain, lock)`; `eligible_quests()` keeps ready (+early when asked).

### Cross-Service Dependencies
```
locations-service ──SQL read──> characters, classes, races, subraces, titles, character_titles (character-service tables, shared DB)
frontend (admin) ──HTTP──> character-service GET /characters/races, GET /characters/classes, titles list used by TitleSelect
```
No new HTTP calls between services.

### DB Changes
- None. Conditions are JSON records in existing columns (`quests.take_conditions`, `dialogue_options.conditions`, `quest_boards.access_conditions`).
- No Alembic migration → no head move, no test re-pin.

### Risks
- **Duplicate kind tuples** (`schemas.DIALOGUE_CONDITION_KINDS` vs `quest_requirements.DIALOGUE_CONDITION_KINDS`): forgetting one = the kind saves but never evaluates (silent failure — see memory «Тихие отказы»). Mitigation: a QA test asserting the two tuples are equal as sets.
- **Typo in a column name swallowed** (same memory): the new context reads must NOT be wrapped in a blanket `except` that turns errors into «met». Unmet-on-error only for an unreadable optional table (titles), with a logged warning.
- **Leads**: an identity lock mapped to `other` would tell a woman «Чего-то мне пока не хватает» forever. Mitigation: identity kinds make the card ineligible for leads (§3.4).
- **SQLite test DB** lacks `classes / races / subraces / character_titles` in some fixtures → tests must create them.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 New requirement kinds

| kind | params | met when | text (positive) | text with `not` |
|---|---|---|---|---|
| `char_sex` | `{sex: 'male'\|'female'\|'genderless'}` | `characters.sex == sex` | `пол: мужской` / `пол: женский` / `пол: бесполый` | `пол не мужской` … |
| `char_class` | `{class_ids: [int, 1..5 unique]}` | `characters.id_class ∈ class_ids` | `класс: Маг` / `класс: Воин или Плут` | `класс не Маг` / `класс не Воин и не Плут` |
| `char_race` | `{race_ids: [int, 0..10], subrace_ids: [int, 0..20]}` (at least one id in total) | `id_race ∈ race_ids` OR `id_subrace ∈ subrace_ids` | `раса: Эльф` / `раса: Эльф или Человек` / `подраса: Лесной эльф` / mixed `раса: Эльф или подраса: …` | `раса не Эльф` … (same composition with «не») |
| `has_title` | `{title_id: int}` | a `character_titles` row (any — equipped or not) | `титул «Рука Вдовы»` | `нет титула «Рука Вдовы»` |

- Names come from `classes.name`, `races.name`, `subraces.name`, `titles.name`. Any referenced id missing → `_broken()` (unmet whatever `not` says, «условие больше не выполнимо»), exactly like a deleted item. A title switched off (`titles.is_active = 0`) still counts (the character holds it).
- The character row missing a value (NULL class / subrace) → unmet (not broken).
- Constant names: `REQ_CHAR_SEX = "char_sex"`, `REQ_CHAR_CLASS = "char_class"`, `REQ_CHAR_RACE = "char_race"`, `REQ_HAS_TITLE = "has_title"`; `IDENTITY_KINDS = (REQ_CHAR_SEX, REQ_CHAR_CLASS, REQ_CHAR_RACE)`; `SEX_TEXT = {"male": "мужской", "female": "женский", "genderless": "бесполый"}`; `CLASS_IDS_MAX = 5`, `RACE_IDS_MAX = 10`, `SUBRACE_IDS_MAX = 20`.
- Added to `DIALOGUE_CONDITION_KINDS` in **both** `quest_requirements.py` and `schemas.py`. NOT added to `FAIL_CONDITION_KINDS`.

### 3.2 `RequirementContext` additions (one query per kind per request)
- `identity()` → `(sex, id_class, id_race, id_subrace)` — `SELECT sex, id_class, id_race, id_subrace FROM characters WHERE id = :cid`, read once.
- `class_names(ids)`, `race_names(ids)`, `subrace_names(ids)`, `title_names(ids)` → `{id: name | None}`, missing ids fetched in one `IN (...)` query each (same shape as `item_names`).
- `held_titles()` → set of `title_id` from `character_titles`, read once.
- `prefetch()` collects class / race / subrace / title ids from the records (one query per kind for a whole dialogue node / NPC list).
- Error policy: the `characters` / `classes` / `races` / `subraces` reads are NOT wrapped (a failure is a bug, not «open»). `character_titles` / `titles` reads may be wrapped with a logged warning → treated as «no titles» (unmet; never a false «met»).

### 3.3 Validation (admin save)
- `schemas.normalize_dialogue_condition` gains the four shapes (Russian `ValueError` messages: «Выберите пол», «Выберите хотя бы один класс», «Выберите расу или подрасу», «Выберите титул», «Не больше N …»). Unknown keys dropped; id lists de-duplicated and sorted (canonical form, so the existing exact-duplicate collapse still works).
- `crud._validate_condition_refs` (take conditions, board access) and the dialogue-option save path (the FEAT-220 ref check — locate by `MSG_COND_ITEM_NOT_FOUND`) check existence: every class id in `classes`, race ids in `races`, subrace ids in `subraces`, title id in `titles` → 422 at the record's loc with «Класс не найден» / «Раса не найдена» / «Подраса не найдена» / «Титул не найден».

### 3.4 FEAT-249 leads («рано» / «!»)
- `gate_details()`: when the card is locked and ANY unmet requirement (party-leader ignored) has a kind in `IDENTITY_KINDS` → new `GateDetail("never")`. `eligible_quests()` treats `never` like `chain` (not eligible, ready or early) → no «рано» lead, no «!» marker, no AI-rumour candidate (stage 2 uses the same gate).
- `lock_kind()`: `has_title` (and any future kind) falls to `LOCK_OTHER` (no new phrase set; the existing «Чего-то мне для этого пока не хватает» variants fit a missing title). Identity kinds never reach `lock_kind` (filtered above); defensive mapping to `other` if they do.
- Existing leads of a quest that later gains an identity condition: the journal re-evaluates gates at read time; an open lead whose card is now `never` reads as a normal open lead until archived (14 days) — acceptable, document it. (Alternative in Q3.)

### 3.5 Security Considerations
- Authentication / authorization: no new endpoints. Saving conditions stays behind the existing admin routes (`get_admin_user` for quests, the dialogue tree admin routes, `locations:update` for boards).
- Input validation: strict schema per kind (enum sex, bounded int lists, ids ≥ 1 and ≤ `_ID_MAX`), existence checked on save; at read time a malformed stored record is `_broken` (unmet), never «met».
- Information leak: the «Нужно: …» text reveals only the required sex / class / race / title — acceptable (the proposal wants it visible for Джестина's branch). Admins who want it hidden simply leave `show_locked` off on the option.
- Rate limiting: n/a (read-time evaluation inside existing endpoints; at most 5 extra indexed queries per request).

### 3.6 Frontend Components
- `types/quests.ts`: `DialogueConditionKind` += `'char_sex' | 'char_class' | 'char_race' | 'has_title'`; `DialogueCondition` gains optional `sex?: 'male' | 'female' | 'genderless'`, `class_ids?: number[]`, `race_ids?: number[]`, `subrace_ids?: number[]`, `title_id?: number`; labels in `DIALOGUE_CONDITION_KIND_LABELS` («Пол персонажа», «Класс персонажа», «Раса / подраса персонажа», «Есть титул»); hints in a new `CHARACTER_CONDITION_HINTS` merged into the hints the editor already receives (e.g. «Пол не меняется по ходу игры — закрытое так задание игрок не увидит в «Зацепках»»).
- `QuestConditionListEditor.tsx` (already `.tsx`, Tailwind): `conditionError()` + `cleanCondition()` cover the new keys; `ConditionRow` renders: sex `<select>` (`NPC_SEXES`), classes as toggle chips (`GET /characters/classes`, fallback `NPC_CLASSES`), races + subraces as a grouped chip list (`GET /characters/races`), title via `TitleSelect`. Lists fetched once per page (module-level promise cache) with a visible Russian error on failure («Не удалось загрузить список рас»). Mobile 360px: chips wrap (`flex-wrap gap-1.5`), selects `w-full`. No `React.FC`. Design-system classes (`input-underline`, existing chip styles of the editor).
- No player-facing UI change: «Нужно: …» strings come from the backend.

### 3.7 Data Flow
```
Admin → QuestEditor / DialogueOptionLogicEditor / BoardForm → PUT/POST admin route (locations-service)
      → schemas.normalize_dialogue_condition → crud ref validation → JSON column
Player → NPC list / dialogue node / board → crud._quest_cards / filter_dialogue_options / board access
      → quest_requirements.evaluate(ctx) → ctx.identity() / held_titles() / names (shared DB reads)
      → locked_reason «Нужно: пол: мужской; класс: Маг»
```

### 3.8 Open questions (with recommendations)
- **Q1. One sex value or a list?** Recommend one value + `not` («не женский» = мужской или бесполый). Covers every proposal case with a simpler editor.
- **Q2. `has_title`: any held title, or only the equipped one?** Recommend «any held» (titles are achievements; equipping is cosmetic). Equipped-only can be a later param.
- **Q3. Existing open leads of a quest that becomes identity-locked** — keep until archive (recommended, zero code) vs. hide immediately at read time (small extra check in `_journal_views`). Recommend keep.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Requirement kinds `char_sex`, `char_class`, `char_race`, `has_title`: constants, texts, `RequirementContext` reads (§3.2), evaluators, `prefetch`, `_EVALUATORS`; add to `DIALOGUE_CONDITION_KINDS` (not to fail kinds). Update the module docstring. | Backend Developer | DONE | `services/locations-service/app/quest_requirements.py` | — | `evaluate()` returns the texts of §3.1, honours `not`, broken on missing refs; `py_compile` OK |
| 2 | Schema normalisation of the 4 shapes in `normalize_dialogue_condition` + `schemas.DIALOGUE_CONDITION_KINDS`; ref existence checks in `crud._validate_condition_refs` and the dialogue-option save path (§3.3) | Backend Developer | DONE | `services/locations-service/app/schemas.py`, `services/locations-service/app/crud.py` | #1 | Bad payloads → 422 with Russian messages; canonical form sorted/deduplicated; take conditions, dialogue options and board access accept the new kinds |
| 3 | FEAT-249: `GateDetail("never")` for identity locks, excluded in `eligible_quests` (no early lead, no «!», no rumour); `has_title` → `LOCK_OTHER` (§3.4) | Backend Developer | DONE | `services/locations-service/app/quest_leads.py` | #1 | A male-only quest seen by a female character writes no lead; a title-locked quest writes an «рано» lead with lock `other` |
| 4 | Admin UI: types, labels, hints, editor rows / validation / cleaning for the 4 kinds (§3.6); lists from `/characters/races`, `/characters/classes`, `TitleSelect`; errors shown in Russian; 360px layout | Frontend Developer | DONE | `services/frontend/app-chaldea/src/types/quests.ts`, `services/frontend/app-chaldea/src/components/AdminNpcsPage/QuestConditionListEditor.tsx` | #2 (contract only) | `npx tsc --noEmit` and `npm run build` pass; the kinds appear in quest take conditions, dialogue options and board access; not in fail conditions |
| 5 | Tests: evaluator per kind (met / unmet / `not` / broken / NULL class), texts, prefetch query count, normalisation 422s, ref validation 422s, `schemas` vs `quest_requirements` kind tuples equal, dialogue option locked text «Нужно: …», take condition blocks accept (incl. a party member failing it), leads: identity lock → not eligible, title lock → early/other. Security: SQL-injection-ish strings in params rejected by schema. | QA Test | DONE | `services/locations-service/app/tests/test_quest_character_conditions.py` (new) | #1, #2, #3 | `pytest` passes in the locations-service container; no other test changes needed (no migration) |
| 6 | Docs: requirement kinds table in `docs/services/locations-service.md`; mention in the Technobook article on quests is the PM's follow-up (not this task) | Backend Developer | DONE | `docs/services/locations-service.md` | #1–#3 | Docs list the four kinds and the leads rule |
| 7 | Review (static checks + live: an option «Я сам» with `char_sex=male`, `char_class=[Маг]`, `min_level 35`, `show_locked` — checked with a male mage and a female character locally) | Reviewer | DONE | all | #1–#6 | Checklist passed, live verification recorded |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-20
**Result:** PASS

Scope reviewed: `quest_requirements.py` (4 kinds, context reads, prefetch, texts), `schemas.py` (normalisation, kind tuple), `crud.py` (ref checks for take conditions, board access, dialogue options), `quest_leads.py` (`never` gate), `types/quests.ts`, `QuestConditionListEditor.tsx`, `test_quest_character_conditions.py`, docs.

Checklist:
- Contracts: `schemas.DIALOGUE_CONDITION_KINDS` and `quest_requirements.DIALOGUE_CONDITION_KINDS` contain the same 4 new kinds (a test pins equality); `FAIL_CONDITION_KINDS` untouched (frontend fail labels too). Frontend payload keys (`sex`, `class_ids`, `race_ids`, `subrace_ids`, `title_id`) match the normaliser.
- Silent-failure pattern: every raw-SQL column checked against dev MySQL (`characters.sex/id_class/id_race/id_subrace`, `classes.id_class`, `races.id_race`, `subraces.id_subrace`, `titles.id_title`, `character_titles.title_id`). Identity / reference reads are not wrapped; only `titles` / `character_titles` are wrapped, logged, and fall to «unmet / broken», never «met». The QA-found `_eval_char_sex` TypeError on a malformed stored value is fixed (`isinstance` check) and the former xfail now passes as a normal test.
- Security: no new endpoints; save paths stay behind the existing admin auth; ids bounded and parameterised (table / column names are module constants); injection strings → 422 (tested).
- Frontend: `.tsx`, Tailwind only, no `React.FC`, design-system classes (`input-underline`), load errors shown in Russian, chips wrap at 360px.
- Texts in Russian; docs (`locations-service.md`) list the kinds and the leads rule.

Non-blocking notes: an open lead of a quest that later gets an identity condition stays until archived (Q3, as designed).

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS
- [x] `npm run build` (frontend container) — PASS (built in 1m 11s)
- [x] `py_compile` — PASS (every changed / new Python file of locations-, character- and battle-service, incl. migrations and tests)
- [x] `pytest` targeted (`--asyncio-mode=auto`): locations-service 12 files (escort, character conditions, fates + the 9 head-pinned files) — 913 passed; character-service 5 files (fate apply, follow, 3 head-pinned) — 416 passed; battle-service `test_escorted_npc_attack.py` — 13 passed, 1 skipped (source-text check, runs in CI)
- [x] `pytest` full suites: battle-service — 2516 passed, 11 skipped; character-service — 11811 passed, 2 skipped; locations-service — 7013 passed, 9 skipped (30 min)
- [x] `docker compose config` — PASS
- [x] Live verification (Chrome on localhost + curl) — PASS

#### Migrations
- locations: `087_location_movements` → `088_npc_fates` → `089_quest_escorts` (linear, single head; ids 13 / 17 chars); character: `060_npc_ai_fields` → `061_npc_follow` (14 chars). All three are guarded (re-runnable) and have downgrades. Dev MySQL is at `089_quest_escorts` / `061_npc_follow`; the tables / column exist.

#### Live Verification Results (shared session for FEAT-251/252/253)
- No token: `GET/POST /locations/admin/npc-fates*`, `/locations/admin/npcs/{id}/deactivate-content`, `/locations/admin/npc-ai/pinned`, `/locations/quests/escort/start` → 401; `/characters/internal/npc-escort/start`, `/characters/internal/npc-fate/apply` through nginx → 403.
- Admin token: `GET /locations/admin/npc-fates?status=all` / `count` → 200; bad status filter → 422.
- `/admin/npcs` → new quest form: take-condition kind list shows «Пол персонажа / Класс персонажа / Раса / подраса персонажа / Есть титул»; each row renders (sex select, class chips from `/characters/classes`, race + subrace chips from `/characters/races`, `TitleSelect`) with its hint; «Судьба жителя при сдаче задания» editor renders (place chips, role, bio, deactivate, pin line, mode, non-world warning); objective type «Сопроводить жителя» renders NPC / destination / time (1440 default) / «после прибытия». The draft was discarded, nothing saved.
- NPC «Вечная Вдова» (#52): «Память ИИ» tab shows «Закреплённые строки»; the «Снять повторяемые и деревья» button is present. Pinned API: add 201, duplicate 409, delete 204, delete again 404, 301-char line 422 (test row removed).
- `/admin/region-quests?tab=fates`: a test `pending` fate (bio line on NPC #52, inserted in DB) is listed with the preview; approve via API → `applied`, `before_state` stored, repeated approve → 409; CS appended the biography line; the «Применённые и отклонённые» filter shows the audit («Было до судьбы», «Решение»). The biography was restored byte-exact and the test row deleted.
- Browser console: zero errors on both pages.
- Not driven live by me: a full two-browser escort walk (the backend developer recorded it on dev: start, follow, badge, attack refused, arrival, timeout → home, abandon → home) and the 360px viewport (checked in code: `flex-wrap`, `min-w-0`, `w-full sm:w-auto`, no fixed widths).

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-19 — Analyst+Architect: анализ и проектирование завершены; миграций нет, 7 задач (3 backend, 1 frontend, 1 QA, 1 docs, 1 review)
[LOG] 2026-12-20 — Backend+Frontend Dev: начал работу, статус IN_PROGRESS; открытые вопросы — по рекомендациям архитектора (пол — одно значение + НЕ; титул — любой полученный; старые зацепки — до архива)
[LOG] 2026-12-20 — Backend Dev: quest_requirements.py — виды char_sex / char_class / char_race / has_title, чтения контекста (identity, имена классов/рас/подрас/титулов, полученные титулы), prefetch, тексты; добавлены в DIALOGUE_CONDITION_KINDS в quest_requirements.py И schemas.py (списки совпадают, проверено), в условия провала не добавлены
[LOG] 2026-12-20 — Backend Dev: schemas.normalize_dialogue_condition — 4 формы (списки id сортируются и очищаются от повторов, русские 422); crud — проверка существования класса/расы/подрасы/титула для условий взятия, доступа к доскам (_validate_condition_refs) и ответов диалога (_validate_option_logic)
[LOG] 2026-12-20 — Backend Dev: quest_leads — статус never для замка полом/классом/расой (ни «рано», ни «!», ни слуха), титул → обычное «рано» (other); документация locations-service.md обновлена
[LOG] 2026-12-20 — Frontend Dev: types/quests.ts + QuestConditionListEditor.tsx — пол (select), классы и расы/подрасы (чипы, списки из /characters/classes и /characters/races, ошибки загрузки видны), титул (TitleSelect), подсказки CHARACTER_CONDITION_HINTS; tsc --noEmit и npm run build — OK
[LOG] 2026-12-20 — Backend Dev: py_compile OK; дымовой прогон оценщика в контейнере (тексты, НЕ, удалённые ссылки, 422) — OK; профильные тесты locations-service (диалоговые условия, требования, зацепки, доски, мировые задания; --asyncio-mode=auto как в CI) — 821 passed
[LOG] 2026-12-20 — QA: написан tests/test_quest_character_conditions.py — 130 тестов: оценка 4 видов с НЕ и текстами, удалённые/битые ссылки, класс/подраса NULL, пакетное чтение узла (по одному запросу на справочник), нормализация и русские 422, отказ в условиях провала, совпадение списков видов schemas/quest_requirements, проверка ссылок при сохранении (взятие, ответы диалога, доски), ветка «Я сам», принятие задания (соло и участник отряда), доступ к доске, зацепки (never / «рано» other / без «!»), безопасность (401/403, инъекции → 422 и ничего не сохранено); 129 passed + 1 xfail
[LOG] 2026-12-20 — QA: найден баг FEAT-251 — _eval_char_sex: сохранённый некорректный sex-список/словарь (`sex not in SEX_TEXT`) падает TypeError вместо «условие больше не выполнимо»; тест помечен xfail(strict), чинить не стал (не мой код)
[LOG] 2026-12-20 — QA: полный прогон locations-service (--asyncio-mode=auto, 41 мин под нагрузкой) — 6822 passed, 3 failed, 9 skipped, 1 xfailed; все 3 падения (голова Alembic в test_quest_riddles_qa / test_quest_shadow, test_internal_auth про схему choose) — от параллельной работы FEAT-252 (миграция 088 и правки main.py в процессе), при повторном запуске все 3 проходят; к FEAT-251 не относятся
[LOG] 2026-12-20 03:46 — Reviewer: начал проверку (FEAT-251 вместе с FEAT-252/253)
[LOG] 2026-12-20 04:17 — Reviewer: проверка завершена, результат PASS — tsc, build, py_compile, тесты (целевые и полные прогоны) и живая проверка редактора условий без ошибок; баг _eval_char_sex, найденный QA, уже исправлен
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Добавлены четыре новых условия для заданий, ответов в диалогах и досок: **пол**, **класс** («любой из»), **раса или подраса** и **есть титул**. Каждое можно перевернуть флагом «НЕ». Закрытое задание показывает привычное «Нужно: пол: мужской; класс: Маг». Задание, закрытое полом, классом или расой, никогда не попадает в «Зацепки» и не получает «!». Нехватка титула — обычное «рано».

Ревью пройдено (PASS): сборка, тесты и живая проверка редактора — без ошибок. Миграций нет.
