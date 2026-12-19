# FEAT-248: Узники берут задания внутри своей тюрьмы

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-19 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Персонаж, отбывающий срок (FEAT-198 отделение стражи / FEAT-202 тюрьма страны), сейчас не может ни брать, ни сдавать задания — движок блокирует всё. Владелец разрешил узникам выполнять задания, которые выдаются ВНУТРИ их тюрьмы. Контент уже есть на проде: Витэланд (край 39), тюрьма Германлина, доска КМ — безбоевые рутины КМ3 (1470), КМ4 (1471), КМН2 (1473).

### Бизнес-правила
- Узник может взять, выполнять и сдать задание, если его источник (житель-квестодатель, доска, житель/доска сдачи) стоит в локации тюрьмы, где узник сейчас сидит.
- Тюрьма страны = весь район-тюрьма с вложенными районами и локациями (снимок `jail_district_id`); отделение стражи края = одна локация, где сидит узник.
- Все остальные задания для узника заблокированы как раньше (тот же текст «Персонаж в тюрьме — осталось …»).
- Задания из записок, «находок» вне тюрьмы и предложения Летописца узнику по-прежнему недоступны.
- Через диалог с жителем внутри тюрьмы узник может только взять задание (`give_quest`); телепорт, подарки, лечение, бой — как раньше заблокированы.
- Свободных игроков изменение не касается.

### UX / Пользовательский сценарий
1. Узник Германлина пишет пост «Изучить доску» у доски КМ.
2. Берёт КМ3, пишет посты в Тюремном Зале и у Брата Эмилина (посты в тюрьме уже были разрешены).
3. Сдаёт задание из журнала — сервер пропускает, т.к. доска КМ стоит в тюрьме.

### Edge Cases
- Доступ к доске КМ открывается после А3 (1445) — узник, не проходивший А3, доску не увидит (контент, не движок).
- Задание с условием провала «в тюрьме» (`jailed`) по-прежнему провалится — это настройка контента.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | lock checks of quest endpoints | `app/main.py` |
| frontend | jail banner hint text | `src/components/pages/LocationPage/JailBanner.tsx` |

### Existing Patterns
- The prisoner block is the generic activity lock (`activity_lock.get_activity_lock`, reason `jail`), raised by `check_not_activity_locked` on: accept, item take, discovery take, GM offer accept, complete, reward retry, dialogue choose / action, deliver.
- Objective progress (rp_post / write_chars_in_location / npc_dialogue intents) goes through `/posts/` and `move_and_post`, which already let prisoners post in place / inside the prison district (FEAT-198/202) — no change needed.
- Prison location set: `_jail_position` (current_location_id, jail_district_id) + `crud.prison_location_ids(district)` (FEAT-202).
- Frontend does not hide NPC / board / journal quest buttons for prisoners (only enemies, caravans, dungeon, posting are gated) — only the banner text said quests are forbidden.

### DB Changes
- None. The rule is location-based; prisons are their own district / station location, so no flag needed.

### Risks
- A region guard station that is also an ordinary town location would let its prisoner take quests of NPCs/boards standing in that very location. Accepted: the prisoner is held there.

---

## 3. Architecture Decision (filled by Architect — in English)

New helper `check_not_locked_for_quest(db, character_id, source_location)` in `main.py`: the usual lock check, except a `jail` lock passes when the lazily resolved source location is in the prison set (`_prison_locations`: district subtree, else the current location). Source resolution:
- accept: `_quest_origin_location` — board quest -> board location, NPC quest -> giver location, otherwise None (blocked);
- complete: `_quest_turn_in_location` — effective NPC / board turn-in location, journal turn-in -> origin;
- discovery take: the route location;
- dialogue choose / action / deliver: the NPC's location; dialogue action additionally re-applies the full lock for every action except `give_quest`.

No API contract change, no migration.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Prison-aware lock for quest endpoints | Backend Developer | DONE | `app/main.py` | — | prisoner inside passes, outside 409 |
| 2 | Banner hint text | Frontend Developer | DONE | `JailBanner.tsx` | #1 | tsc + build pass |
| 3 | Tests | QA Test | DONE | `tests/test_prison_quests.py`, `tests/test_dialogue_actions.py` | #1 | pytest pass |
| 4 | Review | Reviewer | TODO | all | #1–#3 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

_pending_

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-19 — Backend Dev: найдена блокировка узника (activity lock «jail») в 9 квестовых эндпоинтах locations-service
[LOG] 2026-12-19 — Backend Dev: добавлен check_not_locked_for_quest — узник проходит, если источник задания в его тюрьме
[LOG] 2026-12-19 — Frontend Dev: обновлён текст баннера тюрьмы (задания внутри тюрьмы можно брать)
[LOG] 2026-12-19 — QA: написан test_prison_quests.py (28 тестов), поправлен test_dialogue_actions под новый вход
[LOG] 2026-12-19 — QA: полный прогон locations-service — 6068 passed, 4 failed (старые тесты патчили check_not_activity_locked / ждали 409 при жителе «в тюрьме» из мока); поправлены test_dialogue_conditions, test_internal_auth, test_law_locations (+1 тест: узник говорит с жителем в своей тюрьме), test_quest_sources_qa
[LOG] 2026-12-19 — QA: перепрогон затронутых файлов — 453 passed, 5 skipped
[LOG] 2026-12-19 — Backend Dev: py_compile OK; tsc --noEmit и npm run build во frontend-контейнере OK
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Узник может брать (с доски, у жителя, через диалог `give_quest`, «находку»), продвигать (доставка жителю, ветки диалога) и сдавать задания, если их источник/место сдачи стоит в его тюрьме. Всё остальное — как раньше 409 «Персонаж в тюрьме — осталось …».
- Миграций нет, флаг не понадобился: тюрьма страны — отдельный район, отделение стражи — одна локация.
- Текст баннера тюрьмы больше не говорит, что задания брать нельзя совсем.

### Оставшиеся риски / follow-up задачи
- Доска КМ открывается после А3 (1445), а тексты КМ3/КМ4 обращаются к «свободному человеку» — лорадмину стоит решить, открыть ли доску узникам и поправить тексты.
- Повтор выдачи наград (`/quests/rewards/retry`), записки и предложения Летописца для узника по-прежнему закрыты до освобождения.
