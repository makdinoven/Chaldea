# FEAT-274: Вредная еда и напитки (минус к здоровью сразу)

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-31 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Лорадмин хочет вредные напитки (аквавита и т. п.): при питье они отнимают здоровье.
Исследование: `chaldea_demo_quests\consumables\aquavita_proposal.md`, раздел «движок», путь 2.
Сейчас минус молча не работает: inventory-service обнуляет отрицательное восстановление,
сервис атрибутов отклоняет его 400.

### Бизнес-правила
- У еды и напитков (`is_food`, в т. ч. `is_drink`) отрицательное мгновенное восстановление здоровья отнимает здоровье при употреблении.
- Никогда не ниже 1 ОЗ (именованная константа). Тот, у кого уже 1 ОЗ и меньше, своё сохраняет (как шторм на корабле).
- Положительное восстановление работает как раньше.
- Мана/энергия/выносливость — тот же цикл кода, поэтому минус разрешён и им, с полом 0.
- Сообщение по-русски: «Вы теряете 25 здоровья».
- Пояс и быстрые слоты (бой) — вне фичи, не трогаем.

### UX / Пользовательский сценарий
1. Игрок видит в карточке напитка красное «−25 здоровья сразу».
2. Выпивает — тост «Вы выпили: … Напиток действует 24 ч. Вы теряете 25 здоровья».
3. Здоровье уменьшилось, но не ниже 1.

### Edge Cases
- Здоровье уже 1 → ничего не отнимается, строки «Вы теряете» нет.
- Минус больше текущего здоровья → остаётся 1, в сообщении реальная потеря.
- Минус у не-еды → 422 при сохранении предмета.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| character-attributes-service | endpoint logic + response field | `app/main.py`, `app/schemas.py`, `app/constants.py` |
| inventory-service | eat-food payload/message, ItemCreate validator | `app/main.py`, `app/schemas.py` |
| frontend | display + admin form | `utils/foodRecovery.ts`, `CommonComponents/RecoveryLine.tsx`, `ItemStatsView.tsx`, `DungeonInventory.tsx`, `BackpackStrip.tsx`, `dungeonItems.ts`, `ItemForm.tsx`, `itemFormRules.ts`, `profileSlice.ts` |

### Existing Patterns
- Floor pattern: `POST /attributes/internal/storm-damage` (FEAT-214) — HP not below `min_health`, a character already at/below the floor keeps their HP. (It lives in character-attributes-service, called from character-service `sea_weather.py`, not in locations-service.)

### DB Changes
- None.

### Risks
- Contract: new optional response field `recovery_applied` in both services; old callers ignore it, inventory tolerates its absence.

---

## 3. Architecture Decision (filled by Architect — in English)

### API Contracts
- `POST /attributes/internal/{id}/satiety`: negative `recovery.*` no longer 400. Response gains `recovery_applied: Dict[str, int]` (real non-zero deltas).
- `POST /inventory/{id}/eat-food`: sends recovery unclamped; response gains `recovery_applied`; message gets «. Вы теряете N здоровья[, M маны]» when something went down.
- `ItemCreate`: negative `*_recovery` only with `is_food` → otherwise 422 «Отрицательное восстановление бывает только у еды и напитков».

### Security Considerations
- Internal endpoint stays behind `X-Internal-Token`; admin item edit stays behind `items:create/update`. Floor prevents knock-out (0 HP = «без сознания»).

---

## 4. Tasks

| # | Description | Agent | Status | Files |
|---|-------------|-------|--------|-------|
| 1 | Harmful recovery with floor in satiety endpoint | Backend Developer | DONE | attributes `main.py`, `schemas.py`, `constants.py` |
| 2 | eat-food: unclamped payload, loss message, validator | Backend Developer | DONE | inventory `main.py`, `schemas.py` |
| 3 | Display «−N … сразу» in red, admin form negatives for food | Frontend Developer | DONE | see section 2 |
| 4 | Tests | QA Test | DONE | attributes `tests/test_satiety.py`, inventory `tests/test_food_satiety.py` |
| 5 | Review | Reviewer | TODO | all |

---

## 5. Review Log (filled by Reviewer — in English)

**Verdict: PASS** (2026-12-31)

- Contract: `recovery_applied` optional on both sides (`= {}` default; inventory `_int_deltas` tolerates absence/junk). Only caller of `/internal/{id}/satiety` is inventory `eat_food`. Pydantic v1 syntax.
- Belt / fast slots / `use_item` / backpack use still take only `> 0` recovery; food is refused in fast slots and `consume_item` — battle untouched.
- Frontend: TS only, no `React.FC`, Tailwind tokens (`text-site-red`), `break-words`, errors still toasted.
- Checks: py_compile OK (attributes, inventory); pytest attributes `test_satiety.py` 53 passed / 2 skipped; inventory `test_food_satiety.py` + `test_outgoing_internal_headers.py` 77 passed; `npx tsc --noEmit` OK; `npm run build` OK.
- Live (localhost): admin form shows red -25 + hint, item created; non-food negative POST → 422 with the Russian message; card shows red «−25 здоровья сразу»; eat at 1675 → 1650, toast «… Сытость на 24 ч. Вы теряете 25 здоровья»; eat at 10 HP → 1; zero console errors. Test item, satiety rows removed, HP restored.
- Prod read-only: 1355 items, 0 with any negative `*_recovery` (food or not) — validator is safe for existing data.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-31 12:00 — Backend Dev: фича создана, изучен раздел «движок» в aquavita_proposal.md и шторм /internal/storm-damage
[LOG] 2026-12-31 12:20 — Backend Dev: сервис атрибутов — минус к ресурсам с полом (ОЗ ≥ 1, остальное ≥ 0), поле recovery_applied
[LOG] 2026-12-31 12:35 — Backend Dev: inventory — eat-food без обнуления, «Вы теряете …» в сообщении, валидатор «минус только у еды»
[LOG] 2026-12-31 12:50 — QA: тесты: attributes 1103 passed; inventory 2818 passed + 1 упал из-за окна маркера в test_outgoing_internal_headers — комментарий перенесён, тест зелёный
[LOG] 2026-12-31 13:10 — Frontend Dev: «−25 здоровья сразу» красным в ItemStatsView и всплывающих меню рюкзака/подземелья, админка принимает минус у еды
[LOG] 2026-12-31 13:25 — Frontend Dev: tsc --noEmit и npm run build в контейнере frontend — OK
[LOG] 2026-12-31 13:30 — Backend Dev: обновлены docs/services (inventory, attributes) и docs/guides/rest-and-food.md; статус REVIEW
[LOG] 2026-12-31 14:30 — Reviewer: проверки (py_compile, pytest, tsc, build) и живая проверка на localhost пройдены, на проде 0 предметов с минусом — PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

_Заполняется при закрытии._
