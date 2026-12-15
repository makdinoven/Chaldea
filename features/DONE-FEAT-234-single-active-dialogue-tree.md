# FEAT-234: Одно активное дерево диалога на НПС

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-15 |
| **Author** | PM (Orchestrator) |
| **Priority** | LOW |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
У НПС было два активных дерева диалога (НПС 62 на проде) — игрок видел одно из них непредсказуемо. Нужно, чтобы у НПС могло быть только одно активное дерево.

### Бизнес-правила
- Создание дерева с «активно» или включение выключенного дерева, когда у НПС уже есть активное, — отказ с сообщением «У этого НПС уже есть активное дерево диалога (id N). Выключите его или добавьте варианты в него.».
- Выключенных деревьев (черновиков) может быть сколько угодно.
- Игроку всегда показывается одно и то же дерево (самое старое активное), даже если старые данные содержат два.
- Ограничение в базе не вводится — проверка в приложении. Миграция данных не нужна (на проде НПС 62 уже сведён).

### UX / Пользовательский сценарий
1. Админ открывает «Диалоги» НПС — у каждого дерева метка «Активно» / «Выключено».
2. Новое дерево у НПС с активным деревом создаётся выключенным; галочка «Активно — игроки видят это дерево».
3. Если включить галочку при уже активном дереве — сразу видно предупреждение; при сохранении отказ сервера показывается тостом и красной плашкой над кнопками.

### Edge Cases
- Пересохранение активного дерева — разрешено.
- Деревья разных НПС друг другу не мешают.

### Вопросы к пользователю (если есть)
- нет

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

- `crud.create_dialogue_tree` / `crud.update_dialogue_tree` (locations-service, async) had no uniqueness check; `get_active_dialogue_for_npc` picked `.limit(1)` without `ORDER BY` (non-deterministic on MySQL).
- Admin routes `POST/PUT /locations/admin/dialogues` (`get_admin_user`). Frontend: `components/AdminNpcsPage/DialogueEditor.tsx` never sent `is_active` (create defaulted to `true`), so the second tree for an NPC was always active.
- Local dev data has the same legacy case (NPC 62, trees 5 and 6).

---

## 3. Architecture Decision (filled by Architect — in English)

- `crud.ensure_single_active_tree(session, npc_id, exclude_tree_id=None)` -> `HTTPException(409, MSG_SECOND_ACTIVE_TREE)` naming the oldest other active tree. Called on create when `is_active` (default true) and on update only when the tree switches from inactive to active.
- 409 (conflict with existing state) rather than 422 (the payload itself is valid).
- No DB constraint (MySQL has no partial unique index); the race of two simultaneous admin saves is accepted (admin-only, rare; the deterministic pick keeps the player view stable anyway).
- `get_active_dialogue_for_npc` orders by `DialogueTree.id`.
- Frontend: editor sends `is_active`, a checkbox (new tree defaults to off if the NPC already has an active tree), a pre-save warning, an «Активно/Выключено» badge in the list, and a persistent `role="alert"` box with the server error in addition to the toast.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Acceptance Criteria |
|---|-------------|-------|--------|-------|---------------------|
| 1 | Backend check + deterministic pick | Backend Developer | DONE | `locations-service/app/crud.py` | 409 on create/update, ORDER BY id |
| 2 | Editor: active toggle, badge, visible error | Frontend Developer | DONE | `AdminNpcsPage/DialogueEditor.tsx` | tsc + build, 360px |
| 3 | Tests | QA Test | DONE | `locations-service/app/tests/test_dialogue_single_active_tree.py` | pass in container |
| 4 | Review + live check | Reviewer | DONE | — | live 409 + UI error |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-15 (self-review)
**Result:** PASS
- [x] `py_compile` crud.py; frontend container `tsc --noEmit` 0 errors, `vite build` built
- [x] `test_dialogue_single_active_tree.py` + all 15 locations test files that create dialogue trees: 732 passed, 1 skipped
- [x] live: API 409 on second active create and on switching a draft on; inactive draft created and removed; UI shows the warning and the red alert; 360px fits

### Review #2 — 2026-12-15 (independent Reviewer)
**Result:** PASS (one small UI defect fixed by the Reviewer)

- Backend: `ensure_single_active_tree` on create when `is_active` (default true) and on update only on an
  inactive -> active switch; re-saving / editing nodes of an already active tree is never refused (also with legacy
  two-active data). The 409 names the oldest other active tree (`ORDER BY id`); `get_active_dialogue_for_npc` now
  `ORDER BY id`. No other code path writes `dialogue_trees.is_active`.
- **Fixed:** the editor's pre-save warning named the first active tree of the list (newest first, id 6 on NPC 62)
  while the server's 409 names the oldest one (id 5). `DialogueEditor.tsx` now picks the lowest id, so warning and
  409 agree. Verified live after the fix.
- Frontend: TS, Tailwind, no `React.FC`, red `role="alert"` box + toast with the server text, badges «Активно /
  Выключено», new tree defaults to off when an active one exists; 360px — editor fits (scrollWidth = clientWidth).

Automated checks:
- [x] `py_compile` crud.py; locations `test_dialogue_single_active_tree.py` in the 698-passed run (container)
- [x] frontend container `npx tsc --noEmit` 0 errors (also after the fix), `npx vite build` built
- [x] live (localhost, NPC 62 with legacy trees 5 and 6): API create active -> 409 with the exact text; PUT re-save of
      active tree 6 -> 200; UI: «Создать дерево» -> checkbox off by default, switched on -> warning (id 5), save ->
      toast + red alert «…(id 5)…», editor stays open; nothing was created.

Remaining risks: two simultaneous admin saves can still produce two active trees (accepted, player pick is stable);
toggling only the «Активно» checkbox does not mark the editor dirty (unsaved-changes guard ignores it) — minor.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-15 — PM: фича создана по решению владельца после случая с НПС 62 (два активных дерева)
[LOG] 2026-12-15 — Backend Dev: проверка «одно активное дерево» при создании и включении дерева (409), выбор дерева игроку по ORDER BY id
[LOG] 2026-12-15 — Frontend Dev: галочка «Активно», метки «Активно/Выключено» в списке, предупреждение до сохранения и красная плашка с ошибкой сервера
[LOG] 2026-12-15 — QA: test_dialogue_single_active_tree.py — 10 тестов (создание, включение, выключить-включить, пересохранение, другой НПС, старые данные, маршрут)
[LOG] 2026-12-15 — Reviewer: живая проверка на localhost (НПС 33): 409 с нужным текстом на создание и включение, черновик создан и удалён; в редакторе видно предупреждение и плашку; на 360px помещается
[LOG] 2026-12-15 — Reviewer (независимое ревью): предупреждение в редакторе называло дерево id 6, а сервер — id 5 (самое старое); исправлено в DialogueEditor.tsx (берётся наименьший id). Проверено: 409 при создании, пересохранение активного дерева — 200, плашка и тост видны, 360px помещается; tsc 0 ошибок, сборка OK, тесты зелёные. Результат: PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

У НПС теперь может быть только одно активное дерево диалога: второе активное не создаётся и не включается (409 с подсказкой), редактор показывает статус деревьев и ошибку. Игроку всегда отдаётся самое старое активное дерево. Ограничения в базе нет — проверка в приложении; одновременное сохранение двумя админами теоретически может обойти её, но выбор для игрока всё равно стабилен.
