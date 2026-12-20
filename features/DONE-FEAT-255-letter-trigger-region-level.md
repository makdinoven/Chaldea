# FEAT-255: Письмо-зазывалка — вход в край с уровня

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-20 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
В FEAT-249 этап 3 у задания есть письмо-зазывалка с условием отправки. `reach_level` срабатывает во всём мире — опытный
игрок разом получает пачку писем из краёв, где не был; `enter_region` шлёт письма даже на задания «на вырост».
Добавляем к `enter_region` необязательный `level`: письмо уходит, только когда персонаж в этом крае И его уровень ≥ level.

### Бизнес-правила
- `{kind: "enter_region", region_id, level?}`; без `level` — как раньше (старые триггеры работают).
- Уровень, набранный уже в крае, тоже даёт письмо: проверка при прибытии, после сдачи задания и при открытии журнала,
  край — по текущей локации персонажа.
- `level` — целое 1..1000, ошибки 422 по-русски.
- Миграция не нужна (колонка JSON).

### UX / Пользовательский сценарий
1. Админ в редакторе задания выбирает «Вошёл в край», край и (необязательно) «С уровня».
2. Под условием видна строка «Письмо придёт при входе в выбранный край с N уровня…».
3. Игрок 10 уровня в крае письма не получает; набрал 20 — получает при следующей сдаче задания / открытии журнала.

### Edge Cases
- Высокий уровень, но персонаж в другом крае — письма нет.
- Набрал уровень, ушёл из края — письмо придёт, когда вернётся.
- Битый `level` в старой записи — игнорируется (как без уровня), ничего не падает.

### Вопросы к пользователю (если есть)
- нет

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | schema + trigger logic | `app/schemas.py`, `app/quest_letters.py` |
| frontend | admin quest editor | `src/components/AdminNpcsPage/QuestLeadContentSection.tsx` |

### Existing Patterns
- Async SQLAlchemy, raw SQL in `quest_letters.py`; Pydantic v1 validators.
- `due_letters` already resolves the region of `characters.current_location_id` plus fresh arrivals for every check
  (`on_arrivals`, `after_completion`, `on_journal_open`), and reads `characters.level` every time — so the combined
  trigger only needs the level test inside `trigger_fired`.

### Cross-Service Dependencies
- None new. `characters.level` is written by other services; locations-service reads it lazily (as for `reach_level`).

### DB Changes
- None (JSON column `quests.lead_letter_trigger`).

### Risks
- Old rows: `parse_trigger` keeps working; an invalid stored `level` is dropped (the letter behaves as before).

---

## 3. Architecture Decision (filled by Architect — in English)

- `schemas.LEAD_TRIGGER_OPTIONAL = {enter_region: ("level",)}`; `LeadLetterTrigger.level` is validated by
  `lead_trigger_level` (pre validator, Russian message `MSG_LEAD_TRIGGER_LEVEL`, 1..`LEAD_TRIGGER_LEVEL_MAX`=1000;
  also applies to `reach_level`, replacing the English conint message). The root validator keeps the kind's field plus
  its optional fields.
- `trigger_for_storage` keeps the optional `level` (omitted when absent — the old shape is stored unchanged).
- `trigger_fired(enter_region)`: region in regions AND (no level OR level >= trigger.level).
- Frontend: optional «С уровня» input for `enter_region`, `describeLeadTrigger` summary line.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Task | Agent | Status |
|---|------|-------|--------|
| 1 | Schema + storage + trigger logic | Backend | DONE |
| 2 | Editor field + description | Frontend | DONE |
| 3 | Tests (trigger, lazy checks, old format, validation, bulk PUT) | QA | DONE |
| 4 | Docs `docs/services/locations-service.md` | Backend | DONE |

---

## 5. Review Log (filled by Reviewer — in English)

_Pending._

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-20 — Агент: заведён файл фичи, изучен quest_letters.py: все три точки проверки уже берут край текущей локации и уровень персонажа
[LOG] 2026-12-20 — Агент: schemas.py — необязательный level у enter_region, русская валидация уровня (1..1000)
[LOG] 2026-12-20 — Агент: quest_letters.py — trigger_for_storage/parse_trigger сохраняют level, trigger_fired требует край И уровень
[LOG] 2026-12-20 — Агент: редактор задания — поле «С уровня (необязательно)» и строка-описание условия
[LOG] 2026-12-20 — Агент: тесты — класс TestRegionLevelTrigger + bulk PUT по HTTP; закреплённый тест parse_trigger обновлён (level больше не отбрасывается)
[LOG] 2026-12-20 — Агент: обновлена документация locations-service (этап 3)
[LOG] 2026-12-20 — Агент: проверки — pytest locations-service целиком 7132 passed / 9 skipped; tsc и npm run build прошли; py_compile ок; вживую в редакторе задания поле «С уровня» и описание отображаются, ошибок в консоли нет (задание не сохранялось)
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
См. логи.

### Что изменилось от первоначального плана
- Сообщение об ошибке уровня у `reach_level` тоже стало русским (раньше было стандартное английское pydantic).

### Оставшиеся риски / follow-up задачи
- Уровень проверяется лениво: письмо придёт не в момент повышения уровня, а при следующей сдаче задания / открытии журнала / прибытии.
