# FEAT-236: Заметная сдача задания в журнале

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-15 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
В журнале заданий (Профиль → «Задания») кнопка «Сдать задание» стоит в самом низу карточки задания — после описания, задач, наград. На длинном задании владелец её не заметил. Нужно сделать готовность к сдаче заметной сразу.

### Бизнес-правила
- Если задание можно сдать прямо из журнала (все задачи выполнены, сдача из журнала, в отряде — сдаёт этот персонаж), под заголовком карточки показывается плашка «Готово к сдаче» с кнопкой «Сдать задание». Кнопка делает ровно то же, что нижняя (тот же выбор варианта награды, то же состояние загрузки). Нижняя кнопка остаётся.
- Если задание выполнено, но сдаётся в другом месте — плашка коротко говорит где: «Готово к сдаче — у НПС «X» (Локация)» / «… на доске «X»» со ссылкой «Перейти в локацию».
- Если групповое задание сдаёт лидер — «Готово — сдаёт лидер отряда «X»».
- В списке активных заданий готовые к сдаче помечаются чипом «Можно сдать» в стиле счётчика «N готово к сдаче».
- Порядок списка не меняем.

### UX / Пользовательский сценарий
1. Игрок открывает «Задания», видит в списке чип «Можно сдать» у готовых.
2. Открывает задание — сразу под заголовком зелёная плашка «Готово к сдаче» с кнопкой.
3. Жмёт кнопку — задание сдаётся, награда начисляется.

### Edge Cases
- Задание с «Собрать» — в плашке предупреждение, что предметы заберут из сумки.
- Мобильный экран 360px — кнопка во всю ширину, без горизонтальной прокрутки.

### Вопросы к пользователю (если есть)
- нет

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| frontend | component UI | `ProfilePage/QuestsTab/QuestDetail.tsx`, `ProfilePage/QuestsTab/QuestJournalList.tsx` |

### Existing Patterns
- Turn-in flow lives in `QuestsTab.tsx` (`handleComplete` → `useQuestTurnIn.startTurnIn`), passed to `QuestDetail` as `onComplete` + `completing`.
- Readiness: `isQuestComplete`, `canTurnInFromJournal`, `canTurnInParty` in `questModel.ts`.
- Journal list order comes from the server (no client sort) — left as is.

### Cross-Service Dependencies
None (frontend only, no API changes).

### DB Changes
None.

### Risks
- None significant: the same `onComplete` handler is reused, no new logic paths.

---

## 3. Architecture Decision (filled by Architect — in English)

- `QuestDetail`: the turn-in button is extracted into a local `renderTurnInButton(className)` used both by the new banner and by the bottom actions row (single source of the button markup/handler). New `canTurnInHere` = `complete && fromJournal && partyMayTurnIn` (the old bottom condition).
- New banner block (`shrink-0`, between the identity band and the scrollable body, so on desktop it stays visible while the body scrolls). Variants: here (text + button), party leader, at NPC / at board (+ «Перейти в локацию»), generic fallback.
- `QuestJournalList`: «Можно сдать» chip (check icon + text, `stat-energy` palette identical to `readyChip` in `QuestsTab.tsx`); the redundant trailing check icon is removed so the chip fits at 360px.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Top «Готово к сдаче» banner in quest detail + ready chip in journal list | Frontend Developer | DONE | `QuestDetail.tsx`, `QuestJournalList.tsx` | — | Banner/chip visible, turn-in works from the top button, 360px no overflow, tsc + build pass |
| 2 | Review | Reviewer | DONE | all | #1 | Checklist passed |

No backend changes → no QA task.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-15
**Result:** PASS

#### Code review
- Frontend-only diff in `QuestDetail.tsx` and `QuestJournalList.tsx`; no SCSS, TypeScript, no `React.FC`, design-system tokens (`stat-energy`, `site-link`, `gold`), Russian UI text.
- Single turn-in path: both buttons come from `renderTurnInButton` → the same `onComplete` → `QuestsTab.handleComplete` → `useQuestTurnIn.startTurnIn` (reward-choice modal, errors shown as toasts). No duplicated logic.
- Double submit: both buttons share `disabled={busy}` (`completing || abandoning`) and `startTurnIn` returns early while `turningInId` is set; while the choice modal is open, the overlay blocks the page.
- `canTurnInHere = complete && fromJournal && partyMayTurnIn` is exactly the old bottom-button condition; the banner is shown only when `complete`, so non-ready quests and staged quests at a fork (`at_ending === false` → not complete) get no banner. Party members who are not allowed to turn in see «Готово — сдаёт лидер отряда «X»» and no button.
- The list chip uses the same `isQuestComplete` as the tab counter «N готово к сдаче».

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS (0 errors)
- [x] `vite build` (frontend container, separate outDir) — PASS
- [x] `py_compile` / `pytest` — N/A (no backend changes)
- [x] `docker compose config` — PASS
- [x] Live verification (Claude in Chrome, localhost) — PASS

#### Live Verification Results
- Page tested: `/profile?tab=quests` (local character 761, local DB only).
- Seeded a ready journal quest with 2 reward options and a non-ready one. The list shows the «Можно сдать» chip only on the ready one. The non-ready detail has no banner and no turn-in button.
- On the ready quest, the banner «Готово к сдаче» + «Сдать задание» appears under the header. The top button opened the reward-choice modal, «Монета» was picked, and the quest was turned in: status `completed`, `reward_option_id` set, it left the list.
- 360px (iframe): banner button full width, list chip fits inside the card, no horizontal page scroll.
- Console errors: NONE.
- Cleanup: test quests, objectives, options, progress and character_quests rows deleted; reward (+2 currency, +1 exp) reverted; character 761 back to baseline (2837 / 974 / level 5).


---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-15 — Frontend Dev: фича создана, изучил QuestsTab (QuestDetail, QuestJournalList, questModel)
[LOG] 2026-12-15 — Frontend Dev: плашка «Готово к сдаче» под заголовком + общая кнопка сдачи, чип «Можно сдать» в списке
[LOG] 2026-12-15 — Frontend Dev: tsc --noEmit и npm run build в контейнере frontend — OK
[LOG] 2026-12-15 — Frontend Dev: живая проверка на localhost (десктоп + 360px через iframe): плашки для журнала/НПС/лидера отряда, сдача верхней кнопкой прошла, ошибок в консоли нет; тестовые задания удалены, награда (1 монета/1 опыт) откатана
[LOG] 2026-12-15 — Frontend Dev: статус REVIEW
[LOG] 2026-12-15 22:00 — Reviewer: начал проверку
[LOG] 2026-12-15 22:24 — Reviewer: tsc и сборка в контейнере frontend — OK; живая проверка: плашка, чип «Можно сдать», сдача верхней кнопкой с выбором награды, 360px — всё работает, ошибок в консоли нет; тестовые данные удалены, награда откатана
[LOG] 2026-12-15 22:25 — Reviewer: проверка завершена, результат PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- В карточке задания (журнал) сразу под заголовком появилась зелёная плашка «Готово к сдаче»:
  - если сдать можно отсюда — с кнопкой «Сдать задание» (та же логика, что у нижней кнопки, включая выбор награды и предупреждение про «Собрать»);
  - если сдаётся у НПС / на доске — «Готово к сдаче — у НПС «X» (Локация)» со ссылкой «Перейти в локацию»;
  - если групповое и сдаёт лидер — «Готово — сдаёт лидер отряда «X»».
- Плашка закреплена вне прокручиваемой части карточки — на десктопе не уезжает при прокрутке длинного описания.
- Нижняя кнопка «Сдать задание» осталась на месте.
- В списке активных заданий у готовых к сдаче — чип «✓ Можно сдать» в стиле счётчика «N готово к сдаче» (лишняя галочка справа убрана, чтобы чип помещался на телефоне).
- Мобильная версия 360px: кнопка во всю ширину, горизонтальной прокрутки нет.

### Что изменилось от первоначального плана
- Порядок списка не менялся (сортирует сервер).

### Оставшиеся риски / follow-up задачи
- Нет.
