# FEAT-232: Порядок в админке

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
На странице админки ~38 плиток одним плоским списком — нужное ищется глазами. Делаем порядок: группы, поиск, избранное и недавние, счётчики «что ждёт» на плитках и переключатель «плитки / список». Маршруты и права не меняются — это переделка подачи плюс счётчики.

### Бизнес-правила
- Группы (порядок и состав окончательные): 🛎 Входящие — Тикеты, Заявки, Модерация постов; 🌍 Мир — Локации, Мир, Квесты краёв, Игровое время, Подземелья, Дома и участки, Корабли, Плавающие структуры; 📜 Квесты и НПС — НПС, Персональные задания; ⚔️ Мобы и бои — Мобы, Стаи мобов, Активные мобы, Бои; 🧙 Персонажи и прокачка — Персонажи, Расы, Происхождения, Деревья классов, Навыки, Перки, Титулы, Уровни и опыт, Стартовые наборы, Экипировка классов; 🎒 Предметы и ремёсла — Предметы, Профессии, Рецепты, Косметика; 💰 Экономика и общество — Экономика, Фракции, Репутация, Батл Пасс; 📚 Тексты — Правила, Архив; ⚙️ Система — Пользователи и роли.
- Группы сворачиваются, состояние запоминается для каждого админа. Группа без видимых плиток скрыта.
- Поиск «Найти раздел…»: «/» — фокус (если не печатаешь в поле), Esc — очистить; ищет по названию и синонимам, без учёта регистра и «ё»; при поиске — плоский список, Enter открывает выбранный, стрелки двигают выбор.
- «Избранное» (звёздочка на плитке) и «Недавние» (последние 5 открытых разделов) — для каждого админа в localStorage.
- Счётчики: Тикеты (открытые), Заявки (ждут решения), Модерация постов (ждут), «Квесты краёв» (как было), «Бои» (как было). Не загрузился — без числа, «!» с подсказкой и предупреждение в консоли.
- Вид «плитки / список» запоминается; на телефоне (<640px) по умолчанию список.

### UX / Пользовательский сценарий
1. Админ открывает /admin — сверху поиск и переключатель вида, ниже «Избранное», «Недавние», затем группы.
2. Нажимает «/», пишет «скупщик» — видит «Экономика», Enter — открыта экономика.
3. Возвращается — «Экономика» уже в «Недавних».

### Edge Cases
- Модератор без части прав видит только свои плитки; пустые группы скрыты.
- Сломанный/чужой localStorage читается как пустые настройки; запись не удалась — тост.

### Вопросы к пользователю (если есть)
- Нет — решения владельца окончательные (см. постановку).

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| frontend | admin page refactor, registry, counters | `components/Admin/AdminPage.tsx`, `components/Admin/adminPanel/*`, `api/adminCounters.ts`, `components/App/Layout/Layout.tsx` |
| character-service | new count endpoint | `app/main.py`, `app/crud.py`, `app/schemas.py` |
| locations-service | new count endpoint | `app/main.py`, `app/crud.py`, `app/schemas.py` |

### Existing Patterns / findings
- `AdminPage.tsx` held a flat `sections` array; tile visibility = exact preview of `ProtectedRoute` (FEAT-158): `permission` > `anyPermissions`+`staffOnly` > any permission of `module`.
- Counters that already existed: tickets — `GET /notifications/tickets/admin/count` (`tickets:read`, all non-closed tickets) via `ticketSlice.fetchAdminOpenCount`; battles — `GET /battles/admin/join-requests?status=pending&per_page=1` → `total` (`battles:manage`); «Квесты краёв» — `GET /locations/admin/region-quests/attention/count` (FEAT-231).
- Missing: requests — the page downloaded the whole `GET /characters/moderation-requests` (every request with joins, all statuses) and counted `pending` client-side; post moderation — no count at all (three list endpoints with enrichment HTTP calls).
- No frontend test runner (no vitest/jest in `package.json`).

### Cross-Service Dependencies
None new: each counter is a direct frontend → service call through the gateway.

### DB Changes
None.

### Risks
- Route shadowing for `/characters/moderation-requests/count`: checked — no `/{x}/count` GET route under the `/characters` prefix in any router.
- Tile visibility rules for three sections are wider than their routes (pre-existing; logged to `docs/ISSUES.md`, not changed per the brief).

---

## 3. Architecture Decision (filled by Architect — in English)

### API Contracts

#### `GET /characters/moderation-requests/count` (character-service)
Auth: `require_permission("characters:approve")` (same as the list). Response: `{ "pending": int }` — `character_requests.status = 'pending'`, creation and claims. 500 on DB error without details.

#### `GET /locations/admin/moderation/count` (locations-service)
Auth: `require_permission("moderation:read")` (same as the queues; moderators included). Response:
```json
{ "deletion_requests": 0, "reports": 0, "gate_requests": 0, "total": 0 }
```
Plain COUNTs of `pending` rows in `post_deletion_requests`, `post_reports`, `post_gate_requests` — exactly what the moderation page lists.

### Security Considerations
- Both endpoints are read-only COUNTs behind the same permission as the data they count; no input parameters.
- Rate limiting: gateway defaults (no new nginx config).

### Frontend Components
- `adminPanel/adminSections.ts` — registry: `id, label, route, description, group, icon, keywords, module/permission/anyPermissions/staffOnly, counter`; `ADMIN_GROUPS`; `isSectionVisible` (rules carried over verbatim).
- `adminPanel/adminSearch.ts` — pure: `normalizeSearchText` (lowercase, ё→е), `searchSections` (every query word must match the label or a keyword; ranks label prefix < label substring < keyword prefix < keyword substring; a keyword ≥4 chars also matches a longer query word starting with it), `matchSectionByPath` (longest route that equals the path or is a segment prefix).
- `adminPanel/adminPrefs.ts` — pure: one JSON entry `chaldea.adminPanel.v1.<userId>` = `{favorites, recents(≤5), collapsed, view|null}`; tolerant `loadPrefs`, read-modify-write `updatePrefs`, `effectiveView` (choice, else list below 640px).
- `adminPanel/useTrackAdminRecent.ts` — mounted in `Layout`: records the matching section on every route visit (tile, search, header, deep link, back) — one source for «Недавние».
- `adminPanel/useAdminCounters.ts` — loads all permitted counters in parallel; failure → `console.warn` + `error` (rendered as «!» with tooltip, plus a one-line hint under the search).
- `adminPanel/AdminSectionCard.tsx` — tile / one-line list row sharing one dark surface (`bg-black/50 backdrop-blur-md`), star button (sibling of the link, not nested), `CounterBadge`.
- `AdminPage.tsx` — header + view toggle (dark pill, active = `chip-outline-active` gold), search, favorites, recents chips, collapsible groups (a collapsed group shows the sum of its counters).

### Data Flow Diagram
```
AdminPage → useAdminCounters ─┬→ notification-service /notifications/tickets/admin/count
                              ├→ character-service    /characters/moderation-requests/count   (new)
                              ├→ locations-service    /locations/admin/moderation/count       (new)
                              ├→ battle-service       /battles/admin/join-requests?per_page=1
                              └→ locations-service    /locations/admin/region-quests/attention/count
Layout → useTrackAdminRecent → localStorage[chaldea.adminPanel.v1.<userId>]
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Pending requests count endpoint | Backend Developer | DONE | character-service `main.py`, `crud.py`, `schemas.py` | — | `{pending}`, `characters:approve` |
| 2 | Post moderation count endpoint | Backend Developer | DONE | locations-service `main.py`, `crud.py`, `schemas.py` | — | per-queue + total, `moderation:read` |
| 3 | Registry, search, prefs, counters, page | Frontend Developer | DONE | `Admin/AdminPage.tsx`, `Admin/adminPanel/*`, `api/adminCounters.ts`, `App/Layout/Layout.tsx` | #1, #2 | tsc + build pass; live check |
| 4 | Tests | QA Test | DONE | `character-service/app/tests/test_moderation_requests_count.py`, `locations-service/app/tests/test_post_moderation.py` | #1, #2 | pytest pass |
| 5 | Review | Reviewer | DONE | all | #1–#4 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-14 — PASS

No issues found; no fixes were needed.

#### Checklist
- 38 tiles: all 37 pre-FEAT-232 tiles plus FEAT-231 «Квесты краёв» present; route and visibility rule (`module` / `permission` / `anyPermissions`+`staffOnly`) of each matches `git show HEAD:.../AdminPage.tsx` one by one; `isSectionVisible` is the old filter verbatim.
- Groups and order match the owner's list exactly (verified in code and in the live DOM: 3/8/2/4/10/4/4/2/1 = 38).
- Styling: list rows `rgba(0,0,0,0.5)` + blur (same surface as tiles); view toggle on a `bg-black/50` pill, active option `chip-outline-active` (gold gradient, gold border and text) — clearly distinct.
- Search: synonyms («скупщик» → Экономика), case/«ё» («КРАЕВ» → Квесты краёв), `/` focuses (ignored inside inputs / with modifiers), Esc clears then blurs, ↑/↓ move the highlight, Enter navigates.
- Prefs: one key per user id (`chaldea.adminPanel.v1.<id>`); a corrupted entry (`{broken`) reads as empty and is overwritten cleanly on the next write; failed write → toast / console.warn.
- Counters: parallel, each gated by the endpoint's own permission (battles keeps the old `admin || battles:*` gate; moderator has `battles:manage`); failure → «!» with Russian tooltip + one-line hint + `console.warn` (forced a 404 live).
- Endpoints: `require_permission` with the same permission as the data; plain `COUNT(*) WHERE status='pending'` (gate queue count = list, the list uses outer joins); 401 anon, 200 admin/moderator, 403 covered by tests; ~70–120 ms through the gateway.
- `useTrackAdminRecent`: effect on `pathname`/`userId` only, early return for logged-out users, pure path matching, no network; localStorage write only on admin section routes.
- Frontend rules: Tailwind only, TS, no `React.FC`, design-system classes (`gold-text`, `input-underline`, `chip-outline`, `rounded-card`), 360px without horizontal overflow, list view default below 640px.
- Docs: character-service, locations-service docs list the new endpoints; the ISSUES.md LOW entry is accurate (`/requestsPage` → `characters:approve`, starter kits / levels → `characters:update`, races → `races:create` in `App.tsx`).
- FEAT-231 not broken: tile, badge (2 new) and `/admin/region-quests` page work.

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS (0 errors)
- [x] `vite build` (outDir /tmp) — PASS
- [x] `py_compile` — PASS (8 files)
- [x] `pytest` character-service `test_moderation_requests_count.py` + `test_endpoint_auth.py` — PASS (19 passed)
- [x] `pytest --asyncio-mode=auto` locations-service `test_post_moderation.py` + `test_region_quests.py` — PASS (140 passed)
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- Pages: `/admin` (admin id 4, moderator id 64), `/admin/region-quests`, `/admin` in a 360px iframe.
- Console errors: none (only the forced-404 warning while testing the error state).
- Network: all counter requests 200 for admin and moderator; moderator sees no «Игровое время», no «Система» group.


---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-14 21:10 — Backend Dev: проверил существующие счётчики: тикеты и бои уже есть, для заявок и модерации постов эндпоинтов нет
[LOG] 2026-12-14 21:25 — Backend Dev: добавлены GET /characters/moderation-requests/count и GET /locations/admin/moderation/count
[LOG] 2026-12-14 21:35 — QA: тесты на оба счётчика (доступ 401/403, подсчёт только pending, 500 без деталей) — проходят
[LOG] 2026-12-14 21:50 — Frontend Dev: реестр разделов, поиск, избранное/недавние, счётчики, переключатель вида; tsc и build чистые
[LOG] 2026-12-14 21:55 — Frontend Dev: проверка чистой логики поиска и хранилища — 22 проверки проходят (в репозитории нет vitest)
[LOG] 2026-12-14 22:05 — Frontend Dev: живая проверка на localhost: админ, модератор, 360px, отказ счётчика
[LOG] 2026-12-14 22:10 — Frontend Dev: по просьбе владельца строки списка и переключатель вида получили тёмный фон как у плиток
[LOG] 2026-12-14 22:15 — Frontend Dev: обнаружено расхождение видимости трёх плиток с правами маршрутов, добавлено в ISSUES.md
[LOG] 2026-12-14 22:20 — Reviewer: tsc, build, py_compile, pytest (19 + 140) — всё проходит
[LOG] 2026-12-14 22:25 — Reviewer: живая проверка админом и модератором (группы, поиск, избранное, недавние, счётчики, отказ счётчика, 360px), «Квесты краёв» работают — PASS, замечаний нет
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Админка разложена на 9 групп со сворачиванием, поиском по синонимам, избранным, недавними, счётчиками и видом «плитки / список».
- Два лёгких эндпоинта-счётчика: заявки (character-service) и модерация постов (locations-service).

### Что изменилось от первоначального плана
- Ничего; все 38 плиток попали в группы из списка владельца, маршруты и права плиток не менялись.
- По просьбе владельца строки списка и переключатель вида получили тёмный фон, активный вариант подсвечен золотом.

### Проверка
- tsc и сборка чистые; тесты: character-service 19, locations-service 140 — все проходят.
- Вживую на localhost админом и модератором: группы, поиск («скупщик», «краев» без «ё», «/», стрелки, Enter, Esc), избранное, недавние, счётчики и «!» при отказе, экран 360px.

### Оставшиеся риски / follow-up задачи
- Видимость трёх плиток шире прав маршрута (запись в `docs/ISSUES.md`).
