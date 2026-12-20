# FEAT-254: Редактор постов — палитра, свои цвета, панель у выделения

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-20 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-254-slug.md` → `DONE-FEAT-254-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Общий редактор постов (`CommonComponents/WysiwygEditor/WysiwygEditor.tsx`) используется на локациях, в эпизодах, домах, на стене профиля, в админках Архива и Правил. Владелец: редактор «работает слабо». Жалобы:
1. Окна выбора цвета (и другие всплывашки тулбара) вылезают за экран или за поле ввода и обрезаются — и на ПК, и на телефоне. На телефоне в вертикальном положении палитра уходит за экран, сдвинуть нельзя — приходится поворачивать телефон.
2. Нет запоминания последнего цвета; редактор цвета неудобный: нельзя задать свой цвет кодом, нельзя сохранить набор своих цветов и выбирать их одним кликом.
3. На телефоне в длинном посте: выделил текст внизу → листаешь далеко вверх к тулбару → нажал «по центру» → редактор прыгает обратно к выделению → для следующего действия снова листать вверх.
4. Цвет фона текста (выделение маркером) не нужен — только цвет букв.

### Бизнес-правила
- Свой цвет можно задать HEX-кодом (`#RRGGBB`, также принимать `#RGB` и без `#`), с предпросмотром.
- У игрока есть **свой набор цветов, хранится в аккаунте** (один на аккаунт, общий для всех его персонажей и устройств). Добавить текущий цвет в набор, удалить из набора. Лимит — разумный (например 24 цвета). Дубликаты не плодить.
- **Последний использованный цвет** запоминается (тоже в аккаунте) — отдельная кнопка «покрасить последним цветом» в один клик, без открытия палитры.
- Готовые цвета палитры остаются.
- Кнопка «цвет фона» из редактора убирается. Старые посты с подсветкой продолжают отображаться как есть (санитайзер не ломать).
- **Мини-панель у выделения (bubble menu):** при выделении текста рядом появляется панель: жирный, курсив, подчёркнутый, зачёркнутый, цвет (последний + открыть палитру), выравнивание, ссылка. Действие применяется без прокрутки к выделению/без прыжков страницы. На телефоне панель — под выделением, чтобы не конфликтовать с системным меню «Копировать/Вставить».
- **Верхняя панель кнопок закреплена (sticky)** при прокрутке длинного поста, пока поле в фокусе/видно.
- Все всплывающие окна редактора (цвет, ссылка, картинка, архивные ссылки, тире) никогда не выходят за viewport; на узком экране (<640px) палитра открывается нижней панелью (bottom sheet) на всю ширину.
- Если сохранить набор цветов не удалось — игрок видит ошибку на русском (правило «никаких тихих ошибок»), но покрасить текст можно в любом случае.

### UX / Пользовательский сценарий
1. Игрок пишет длинный пост с телефона, выделяет фразу внизу.
2. Под выделением появляется мини-панель; жмёт «по центру», затем «цвет» → последний цвет одним тапом.
3. Хочет новый цвет — открывает палитру (нижняя панель на телефоне), вводит `#c9a227`, жмёт «Сохранить в мои цвета».
4. Позже на ПК этот цвет уже есть в его наборе.

### Edge Cases
- Неавторизованный/нет ответа сервера — палитра работает с готовыми цветами, ошибка загрузки набора показана ненавязчиво.
- Невалидный HEX — кнопка «Применить» неактивна, подсказка.
- Админки Архива/Правил используют тот же редактор — им тоже достаётся новое поведение (ссылки на Архив остаются).
- Посты из старых версий с highlight — отображаются как раньше.

### Вопросы к пользователю (если есть)
- [x] Где хранить свои цвета? → Ответ: в аккаунте (2026-12-20).

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

- Editor: `CommonComponents/WysiwygEditor/WysiwygEditor.tsx` (TipTap 2.27.2). Consumers: PostCreateForm, PostEditModal, EpisodeLocationPage, EpisodePostCard, RoomPosts, RoomPostCard, WallSection, ArchiveArticleForm, RuleForm. Props contract (`content`, `onChange`, `enableArchiveLinks`) unchanged.
- Popovers were `absolute top-full left-0` inside the toolbar, wrapper had `overflow-hidden` → clipped by the editor box and the viewport; no flip/shift. That same `overflow-hidden` also made `position: sticky` impossible.
- `editor.chain().focus()` scrolls the selection into view (TipTap default `scrollIntoView: true`) — the "jump back to the selection" from complaint 3. Toolbar buttons also took focus on mousedown.
- `@tiptap/react` 2.27 already exports `BubbleMenu` (depends on `@tiptap/extension-bubble-menu` + `tippy.js`, both installed transitively) — no new package needed.
- `common/ColorPicker.tsx` is also used by `SettingsPage/ProfileAppearanceTab.tsx` — left untouched; the editor gets its own panel.
- Sanitizer `utils/sanitizePostHtml.ts` allows `mark`/`data-color`/`background-color` — untouched, so old highlighted posts render as before.
- Per-account prefs live as columns on `users` in user-service (privacy 0030, profile settings). user-service head was `0038`. `/users/` prefix already routed by nginx — no gateway change.

## 3. Architecture Decision (filled by Architect — in English)

- **Storage:** two nullable columns on `users`: `editor_saved_colors TEXT` (JSON array of `#rrggbb`) and `editor_last_color VARCHAR(7)`. Migration `0039` (down → drops both). Rollback-safe: nothing else reads them.
- **API (JWT via `get_current_user`):** `GET /users/me/editor-colors` → `{saved_colors, last_color}`; `PUT /users/me/editor-colors` partial (`saved_colors` replaces the set, `last_color` sets/clears). Validation: `StrictStr` (no int coercion), regex `fullmatch` `#?([0-9a-f]{3}|[0-9a-f]{6})`, normalised to lowercase `#rrggbb`, order-preserving dedupe, cap 24 unique, raw input cap 48, single Russian 422 detail, nothing persisted on error. Stored JSON is re-validated on read (corrupt data → dropped, never 500).
- **Frontend state:** module-level store + `useSyncExternalStore` (`hooks/useEditorColors.ts`) — loaded once per account, shared by all editors on the page, optimistic save; failures → Russian toast (save) / inline message with «Повторить» (load). Last colour saved with an 800 ms debounce. Colouring always works.
- **Popovers:** `FloatingPanel` — portal to `<body>`, `position: fixed`, below the anchor, flips above, shifts horizontally, max-height + own scroll, follows scroll/resize/ResizeObserver; `sheetOnMobile` → full-width bottom sheet below 640 px (used for the colour panel). Click-away / Esc close.
- **Colour panel:** `EditorColorPanel` — HEX input with preview + «Применить» (disabled + hint when invalid), picker drives a draft (not applied while dragging), presets and own colours apply in one click, «Сохранить в мои цвета», removal mode, «Сбросить цвет». Highlight button removed; Highlight extension kept so editing an old post preserves its highlight.
- **Bubble menu:** `EditorBubbleMenu` (TipTap `BubbleMenu`): B/I/U/S, last colour, palette, align L/C/R, link. Text selections only. Placement top on desktop, bottom on coarse pointers (clears native copy menu). Appended to `#root` (not `<body>` — React event delegation would ignore clicks outside the root).
- **No jumps:** all buttons prevent mousedown (editor keeps focus/selection); commands use `focus(undefined, { scrollIntoView: false })`; from panels on touch screens no refocus (no keyboard pop-up).
- **Sticky toolbar:** wrapper `overflow-hidden` removed, toolbar `sticky top-0` with opaque background; on <640 px a single horizontally-scrollable row (47 px instead of ~146 px).

## 4. Tasks (filled by Architect, updated by PM — in English)

- [x] T1 Backend (user-service): model columns, migration 0039, schemas, GET/PUT endpoints, docs/services/user-service.md.
- [x] T2 QA: `tests/test_editor_colors.py` (38 tests: auth, roundtrip, normalisation, dedupe, caps, partial update, null clear, SQLi/XSS-like strings, non-string items, corrupt stored data, account isolation).
- [x] T3 Frontend: `api/editorColors.ts`, `hooks/useEditorColors.ts`, `WysiwygEditor/{colorUtils.ts, FloatingPanel.tsx, EditorColorPanel.tsx, EditorBubbleMenu.tsx}`, rewrite of `WysiwygEditor.tsx` toolbar/popovers.
- [x] T4 Verification: py_compile, pytest (new + full suite), tsc, build, live check in Chrome (desktop + 360 px iframe).

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-20

**Result:** PASS (after two small fixes made by the reviewer)

#### Issues found and fixed by the reviewer
| # | Severity | File | Problem | Fix |
|---|----------|------|---------|-----|
| 1 | HIGH | `WysiwygEditor/EditorBubbleMenu.tsx` | Bubble menu was appended to `#root` with z-index 900; `ModalShell` portals to `<body>` with `.modal-overlay` z-index 1000, so in `PostEditModal` (and the episode/room edit modals) the bar rendered **under the overlay** — invisible and unclickable. Verified live: `elementFromPoint` at the bar hit the modal's text. | `appendTo: (ref) => ref.closest('[role="dialog"]') ?? #root ?? body`. The ModalShell dialog is `!overflow-visible` (no clipping) and lives in a React portal on `<body>`, so React events work. Verified live: bar on top, «Жирный» applies `<strong>` inside the edit modal. |
| 2 | MEDIUM | `hooks/useEditorColors.ts`, `EditorColorPanel.tsx` | `saved_colors` PUT replaces the whole set. After a failed load (`status: 'error'`, local set empty) «Сохранить в мои цвета» stayed enabled and would send `[newColor]`, wiping the colours stored in the account. | Button disabled unless `status === 'ready'`; `addSavedColor` also refuses with a Russian message when the set is not loaded. |

#### Notes (not blocking)
- Esc inside a popover opened in `PostEditModal` also reaches ModalShell's own Escape handler (both on `document`) and closes the modal. Same as before the feature (old popovers had no Esc handling at all), so not a regression.
- Ctrl+A produces an `AllSelection`; the bubble menu shows only for `TextSelection`, so it does not appear after select-all (toolbar still works). Acceptable.
- `save()` ignores responses and does not serialise requests; two very fast set edits could theoretically land out of order on the server. Each PUT carries the full set computed locally, so the local view stays right; low risk.

#### Code review
- Backend: migration `0039` → `down_revision '0038'`, single head (`alembic heads` = 0039), nullable `TEXT` + `VARCHAR(7)` — MySQL-safe, clean downgrade. Endpoints use `get_current_user`, StrictStr (no coercion), fullmatch regex + length cap, lowercase `#rrggbb`, order-preserving dedupe, raw cap 48 / unique cap 24, nothing persisted on 422, partial update via `exclude_unset`, `last_color: null` clears, corrupt stored JSON → empty list (no 500). Pydantic v1 style. Route `/users/me/editor-colors` does not collide with `/{user_id}/…` routes.
- Frontend: TS only, no `React.FC`, Tailwind + design-system classes (`dropdown-menu`, `btn-blue`, `input-underline`, `gold-scrollbar`), no SCSS added. FloatingPanel: portal + fixed, flip/shift/max-height, listeners (resize, capture scroll, ResizeObserver, pointerdown, keydown) all removed on cleanup; bottom sheet <640px. Errors visible in Russian (toast on save, inline + «Повторить» on load). Highlight button removed, extension kept; `sanitizePostHtml` untouched. Props contract of `WysiwygEditor` unchanged → all 9 consumers compile.
- Security: auth on both endpoints, input validated server-side, no raw SQL, colours rendered only via inline style from normalised hex.
- QA: `tests/test_editor_colors.py` (38 tests) present.

#### Automated checks
- [x] `py_compile` (main, models, schemas, migration, test) — PASS
- [x] `pytest` user-service — 38/38 new; full suite 876 passed, 5 skipped — PASS
- [x] `npx tsc --noEmit` — PASS (re-run after fixes)
- [x] `npm run build` — PASS (re-run after fixes)
- [x] `docker-compose config` — N/A (no Docker/Nginx changes)

#### Live Verification Results
- Location post form (loc 706): highlight button gone; bubble menu appears over a word selection; palette opened from the bubble; invalid HEX `zz1` → «Применить» disabled + hint; `c9a227` → applied as `color: rgb(201,162,39)`, saved to «Мои цвета», last-colour button updated; after reload saved colour and last colour persisted (API `GET /users/me/editor-colors` 200).
- Popover near the bottom edge: flipped above the anchor, fully inside the viewport.
- 360px (iframe): toolbar one scrollable row, 47px high, no horizontal page overflow; palette opens as a full-width bottom sheet inside the viewport.
- Edit modal (loc 197): bug #1 reproduced, fixed, re-verified.
- Profile wall editor: works, saved colour and last colour available there too.
- Console errors: 0.
- Cleanup: account colours reset via PUT (`[]`, `null`), my test draft removed (local + server draft 323), edit modal cancelled without saving, tab closed.

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-20 — PM: фича создана по жалобам владельца, свои цвета храним в аккаунте; запускаю разработку
[LOG] 2026-12-20 — Analyst/Architect: разобран редактор; причины — absolute-всплывашки внутри overflow-hidden и focus() со скроллом к выделению; храним цвета в users (user-service, миграция 0039)
[LOG] 2026-12-20 — Backend Dev: колонки editor_saved_colors/editor_last_color, миграция 0039, GET/PUT /users/me/editor-colors; применено на локальной БД
[LOG] 2026-12-20 — QA: 38 тестов test_editor_colors.py зелёные, весь набор user-service — 876 passed, 5 skipped
[LOG] 2026-12-20 — Frontend Dev: всплывашки через портал с переворотом/сдвигом, палитра — нижняя панель на телефоне, HEX и свои цвета, последний цвет, мини-панель у выделения, закреплённый тулбар; кнопка фона убрана
[LOG] 2026-12-20 — Frontend Dev: живая проверка — мини-панель сначала не реагировала на клики (tippy уносил её в body вне React-корня), исправлено; всплывашки в пределах экрана на ПК и на 360px, цвета сохраняются после перезагрузки, ошибок в консоли нет; тестовые цвета и черновик убраны
[LOG] 2026-12-20 — Reviewer: исправлено 2 бага — мини-панель пряталась под затемнением в окне редактирования поста (теперь крепится к окну), и «Сохранить в мои цвета» при неудачной загрузке набора стёр бы цвета в аккаунте (кнопка заблокирована до загрузки); tsc, сборка, pytest 876 зелёные, живая проверка пройдена; проверка завершена, результат PASS
```

## 7. Completion Summary (filled by PM on close — in Russian)
