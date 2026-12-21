# FEAT-260: Житель не знает о задании против него

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-21 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
После доработки FEAT-257 ИИ-житель узнаёт описание любого активного задания игрока, которое ведёт к нему. Если задание направлено против него (кража, слежка, обман), он может проговориться.

### Бизнес-правила
- В админке задания отмечаются жители, которые о нём не знают (выбор из участвующих жителей: в одном задании может быть и жертва, и сообщник).
- **Не знает о задании.** Для такого жителя ИИ не получает ничего об этом задании: ни описания, ни этапа, ни фишки поста, ни в памяти, ни в слухах. Он отвечает на пост как на обычный разговор.
- **Узнаёт на этапе (необязательно).** Можно указать этапы, на которых житель узнаёт правду: как только персонаж реально дошёл до такого этапа, житель знает задание как обычно. Соседняя ветка не считается.
- **Не знает одной концовки.** Вместо полного незнания можно скрыть от жителя отдельные этапы: их текст, цели и решение, которое к ним привело, он не получает, остальное задание знает.
- Выдавшего задание можно отметить только вторым способом (скрыть этапы).
- После решения игрока или передачи вещи житель знает только то, что произошло с ним самим по посту: слова игрока, сказанные ему, свой ответ и полученную вещь — без названия и описания задания.
- На само прохождение отметка не влияет: ответы диалога, гейты, фишки и засчитывание работают как раньше.
- Заодно два замечания ревью: прощальная фраза зацепки только если житель рядом; мировое задание, закрытое другим, — «опоздал(а)», а не «провалил(а)».

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Written by Backend Dev together with the design. The quest reaches an AI NPC through these inputs (all in locations-service):

| Input | Where |
|---|---|
| `<дела_скитальца>`: affairs, came-for chips, talks | `npc_ai_context.load_affairs`, `_affair_facts`, `_active_from_npc` |
| `<решение>` | `npc_ai_context.decision_block` / `format_decision` |
| `<передача>` (FEAT-259): received and owed things | `npc_ai_context._hand_over_line`, `quest_handover.owed_to` |
| Pinned decision lines of the memory | `npc_fates.pinned_facts_for` (`source='choice'`) |
| `<слухи>` and the follow-up lead | `quest_leads.rumour_candidates`, `record_follow_up` |
| Memory rewrite | `npc_ai.rewrite_memory` receives the same blocks |

The offer block (`<задания>`) only lists quests the NPC gives or presents himself. The giver can't be marked unaware.
The content check (`chaldea_demo_quests/unaware_npcs/list.md`) has 139 cases: most NPCs never learn, some learn at a
stage, and in about 27 quests one NPC (usually the giver) must not know one ending.

---

## 3. Architecture Decision (filled by Architect — in English)

### Data
`quests.npc_secrets` JSON NULL (migration `093_quest_npc_secrets`, idempotent; downgrade drops the column). At most 10
entries, one per NPC:

```json
[{"npc_id": 12, "mode": "quest",  "learns_at_stage_ids": [31]},
 {"npc_id": 9,  "mode": "stages", "hidden_stage_ids": [34]}]
```

* `quest`: the NPC doesn't know the quest. `learns_at_stage_ids` may be empty (= never). Once the character has reached
  one of these stages, he knows the quest as usual.
* `stages`: he knows the quest except these stages: their text, goals, chips, things owed there and the decision that
  led to them.
* "Reached" = the current or ending stage, or a row of the real path (`character_quest_stages`) of the character's newest
  take. Stage ids are never compared by order; a stage of a neighbour branch doesn't count.

### Behaviour (`app/quest_secrets.py`, `load(session, npc_id, character_id) -> NpcSecrets`)
* Unaware: affairs, came-for chips, talks, owed things, rumours and pinned decision lines of that quest are dropped. With
  no other business he answers as in plain talk.
* `<решение>`: he keeps the player's words said to him, his own answer and his gift; no title, no outcome.
* `<передача>`: only the thing itself («отдал тебе …»), no quest title. He doesn't know that he is waiting for anything.
* The option, its gate, chips, hand-overs and counting never read the column.
* If the marks can't be read, the AI answer fails like any context error (ready line or silence): a secret is never told
  because of an error.

### Validation (422, Russian, `loc = ["body", "npc_secrets", i, …]`)
* NPC must take part in the quest: giver, customer, turn-in NPC, objective target / recipient, `rp_post` addressee,
  «Судьба жителя», or an NPC whose dialogue refers to the quest → «Житель не участвует в этом задании».
* The giver only in `mode = stages`, also when the giver is changed to a marked NPC.
* Stage ids must belong to this quest. New stages have no ids yet, so they can be named only after the quest is saved.

### Deletions
* A deleted stage is dropped at the next save. A `stages` entry left empty disappears; a `quest` entry stays and then
  means "never learns". Until that save, a reached stage that was deleted still counts.
* A deleted NPC is dropped at the next save. An NPC that no longer takes part is kept (harmless), so that editing
  objectives never fails because of a mark.

### Frontend contract (admin quest form)
`QuestCreate` / `QuestUpdate`: optional `npc_secrets` in the shape above. PUT: absent or null = unchanged, `[]` = clear.
`GET / POST / PUT /locations/admin/quests…` answers (`QuestRead`, admins only) add:

```json
"npc_secrets": [{"npc_id": 12, "npc_name": "Марта", "mode": "quest", "learns_at_stage_ids": [31], "hidden_stage_ids": []}],
"npc_secret_candidates": [{"npc_id": 9, "npc_name": "Наставник", "is_giver": true}]
```

`npc_secret_candidates` = involved NPCs to choose from (as of the last save). `npc_name` null = the NPC was deleted. For
`is_giver` offer only the "hide stages" mode. Stages are chosen from the saved `stages[]` of the same answer. No player
route returns these fields.

### Two review findings
* Follow-up lead: if the giver isn't where the character is, the record is written with `source_npc_id = NULL` and neutral
  wording (pools `rumour_untold`, `rumour_untold_early`); the farewell wording needs the giver nearby.
* A world quest the character held that somebody else finished: journal status `missed` («опоздал(а)»), not `failed`. An own failure
  stays `failed`.

### Limits
* Memory notes written by the AI before the mark was set are not cleaned.
* The dialogue window still shows the NPC's own tree as written by the author.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends on | Acceptance |
|---|---|---|---|---|---|---|
| 1 | Column, validation, admin output, AI inputs, the two review findings | Backend Developer | DONE | `services/locations-service/app/quest_secrets.py`, `alembic/versions/093_quest_npc_secrets.py`, `npc_ai_context.py`, `npc_fates.py`, `quest_leads.py`, `quest_leads_text.py`, `crud.py`, `schemas.py`, `models.py` | FEAT-259 | Section 3 |
| 2 | Tests | QA Test | DONE | `services/locations-service/app/tests/test_npc_secrets.py`, `test_quest_leads.py`, `test_quest_leads_rumours.py` | #1 | No title / description / stage text in any model input of an unaware NPC |
| 3 | Admin quest form: «Кто не знает о задании» | Frontend Developer | DONE | admin quest form | #1 | Contract above; 360px+ |
| 4 | Review and live check | Reviewer | DONE | all | #1–#3 | — |
| 5 | Fill the marks from the content list | PM | TODO | game data | #1 deployed | `unaware_npcs/list.json` |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-21
**Result:** PASS

#### Automated Check Results
- [x] `npx tsc --noEmit`: PASS
- [x] `npm run build` (temporary outDir): PASS
- [x] `py_compile` of every changed module: PASS
- [x] `pytest`, whole locations-service suite (run started by PM, 5 shards): 7623 passed, 9 skipped, 0 failed; the three feature files again by the Reviewer: 87 passed
- [x] Migration 093 down / up / up on dev MySQL: PASS (44 quests kept, all NULL). No quest had marks, so losing marks on downgrade was not observed
- [x] `docker compose config`, `git diff --check`: PASS

#### Live Verification Results
- Admin form: giver offered only "Не знает об этапах"; a stage deleted meanwhile -> server 422 shown on the row and in a toast; corrected, saved, re-read. 360px: no horizontal scroll (checked with no marks in the list).
- Refusals through the API: giver as unaware, foreign NPC, foreign stage, NPC twice: 422 in Russian. PUT without the field keeps the marks, `[]` clears them.
- Six player answers (active and completed quests, NPC quests, dialogue, location, composer options): no secret fields; the dialogue one answered 404, so it proves nothing.
- Real context built on dev MySQL without a model: the unaware NPC got only "отдал тебе «Зелье энергии»", purpose "просто поговорить", no title, no objective. The giver with a hidden ending got the player's words and her own answer, no ending. The "learns at a stage" branch, the neighbour branch, rumours and the pinned line were checked by tests, not live.
- Console: no errors.
- Not seen live: AI replies, the two notebook wordings (tests only).

#### Findings (not blocking)
| # | File:line | Severity | Description | Assigned To |
|---|---|---|---|---|
| 1 | `services/locations-service/app/npc_ai_context.py:768` | LOW | `<недавние_посты>` is not filtered (and cannot be by quest): if an accomplice and the victim stand in one location, the victim reads the player's and the accomplice's public posts about the plan. Add it to Limits and keep it in mind when filling the marks | PM |
| 2 | `services/locations-service/app/npc_ai_context.py:634` | LOW | While the current stage is hidden, `texts` (the NPC's own dialogue lines whose conditions hold on that stage) still go into `<дела_скитальца>`, although the docstring says a hidden stage leaves no trace. Harmful only if the author wrote a line there that gives the stage away | Backend Developer |

---

## 6. Logging (filled by all agents — in Russian)

[LOG] 2026-12-21 — PM: владелец одобрил; поиск заданий запущен, код — после выкатки FEAT-258
[LOG] 2026-12-21 17:17 — Backend Dev: правила раздела 1 дополнены по итогам проверки заданий, проект описан; поле `quests.npc_secrets` (миграция 093), проверка в админке, скрытие задания во всех данных для ИИ, нейтральная зацепка вдали от заказчика, «опоздал(а)» для закрытого мирового задания
[LOG] 2026-12-21 17:17 — QA Test: добавлен `test_npc_secrets.py`, дополнены тесты зацепок; прогнаны затронутые файлы, не весь набор
[LOG] 2026-12-21 17:40 — Frontend Dev: задача #3 завершена: в редакторе задания блок «Кто не знает о задании»; tsc и сборка проходят, проверено вживую на localhost (выбор, сохранение, перечитывание, очистка, 360px)
[LOG] 2026-12-21 17:55 — Reviewer: проверка завершена, результат PASS; форма, отказы сервера и данные для ИИ проверены на localhost, два мелких замечания (LOW)

[LOG] 2026-12-21 — PM: ревью PASS, полный прогон 7623 без падений; мелочи ревью исправлены, фича закрыта
[LOG] 2026-12-21 20:28 — Backend Dev: по случаю с прода (задание 891, Ализа): житель помнит дела, в которых уже участвовал, и завершённые за 14 дней — только до своего последнего этапа, с учётом `npc_secrets`; тесты в `test_npc_secrets.py`

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- `quests.npc_secrets` (миграция 093) и блок «Кто не знает о задании» в админке: житель не знает о деле (может узнать на этапе) или не знает отдельных этапов.
- Блокнот: «опоздал(а)» для мирового дела, закрытого другим; прощальная фраза, только если житель рядом.

### Остаётся
- После выкатки проставить отметки (102 задания, `chaldea_demo_quests\unaware_npcs\final.json`).
- Ограничения: недавние посты на локации не фильтруются; реплики диалога самого жителя для скрытого этапа видны ИИ.
