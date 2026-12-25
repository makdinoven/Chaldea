# FEAT-263 — Сезонные темы сайта (реальные праздники)

Status: DONE

## 1. Feature Brief (RU)

Оформление сайта под реальные праздники; первая тема — Новый год/Рождество («зимняя»). Решения владельца (2026-12-24):
- Фон по умолчанию меняется на зимний; свой фон игрока (site_background_url) и фоны страниц (useBodyBackground) не трогаем.
- Снега/снежинок на экране НЕТ (раздражало игроков). Исключение (владелец, 2026-12-25): аккуратный снег сверху вниз только внутри блока «Твой путь» на главной, вместо золотых огоньков; руны кольца портрета — снежинки.
- Палитра: все золотые рамки/обводки/акценты → нейтрально-голубые; тёмные подложки → тёмно-синие с той же прозрачностью.
- Иней — эффект поверх кнопок/плашек («сайт подмёрз»), ненавязчиво.
- Тихая гирлянда на шапке (без мигания).
- Логотип «замёрзший голубой» (logo_fog.png в Header.tsx и MobileHeader.tsx; вероятно CSS-фильтр или отдельный ассет).
- Расписание тем в админке — только для админов высшего уровня (Admin, не модераторы), отдельное право; у темы: включена, начало и конец (дата/время); тема включается/выключается сама.
- Приветствие на главной в дни темы: «С наступающим, <имя>!» + отсчёт до полуночи (местное время), после — «С Новым годом!».
- Подарок «Зимний свёрток»: кнопка на главной, один раз на персонажа; содержимое задаётся в настройках темы (титул, предмет×кол-во, марки).
- Нарисовать: зимний фон по умолчанию, картинку свёртка; титул и предмет создать на проде через админку.

## 2. Analysis (Explore agent, 2026-12-24, summary)

- Gold: tailwind tokens are static hex (gold.light #fff9b8, gold #f0d95c, gold.dark #bcab4c; site.bg rgba(9,10,16,.62)); ~2170 token uses in ~476 files — convert tokens to CSS vars `rgb(var(--gold) / <alpha-value>)` + `html.theme-winter` overrides covers ~90%.
- index.css @layer components: ~40 literal gold hex/rgba (gold-text gradient, gold-outline, scrollbars, chip-outline-active, rarity borders, hover-gold-overlay, dark fills rgba(14,15,21,.98)/rgba(9,10,16,.62)); global.scss mixins; seal-glow keyframe in tailwind config.
- Hardcoded elsewhere: ~176 lines/66 files (shadow-[…rgba(240,217,92…)] ×32 in 24 files; SVG fill/stroke/stopColor; ReactFlow styles).
- Keep gold (semantic / out of scope): rarity-legendary, stamina, currency, cosmetic frames, parchment/lore UI (Bestiary, Archive, book-page), colour-picker presets, admin zone colours, player pawn colours, canvas/WebGL/3D (Books3D, dungeon three, Arena3D).
- Default background: index.css body rule (background-main.png) → `html.theme-winter body {…}`; user bg set inline in Layout.tsx wins automatically.
- Class toggle point: next to components/App/ClientPrefsEffects.tsx (already toggles reduce-motion on <html>).
- Header: components/CommonComponents/Header/Header.tsx (<header> ~line 73), MobileHeader.tsx (~166).
- ~420 `bg-black/NN` panels incl. header won't turn blue unless migrated selectively.

## 3. Open design points
- Where to store themes + gift claims (user-service has RBAC; titles/currency/items live in character/inventory services) — Architect to decide; new permission via Alembic migration + RBAC test seed (CLAUDE.md §10.13).

### 3a. Decision (full-stack agent, 2026-12-24)
- Owner: **battle-pass-service** — it already delivers items and marks to the active character with idempotency keys
  (activities.py), knows Kyiv time, and the title grant has an idempotent internal route in character-service
  (`POST /characters/internal/titles/grant`, FEAT-233). Nothing forces user-service: RBAC only needs the new
  permission row (user-service migration 0044).

## 4. Implementation (infrastructure part)
Backend (battle-pass-service):
- Migration `0006_site_themes`: `site_themes` (slug, name, enabled, starts_at/ends_at naive UTC, gift_title_id,
  gift_item_id, gift_item_quantity, gift_marks) + `site_theme_gift_claims` (UNIQUE(theme_id, character_id), status
  pending→granted, attempts, last_error). Seed: «Новый год», `winter`, DISABLED, 2026-12-24 00:00 → 2027-01-14 23:59
  Kyiv, no gift.
- `app/site_themes.py` + routes in `main.py`:
  - `GET /battle-pass/site-theme/active` (public, `Cache-Control: public, max-age=60`) → `{theme, starts_at, ends_at}`;
    live = enabled and starts_at <= now < ends_at (half-open).
  - `GET /battle-pass/activities/gift`, `POST /battle-pass/activities/gift/claim` — once per (theme, character);
    contents snapshot at claim time; title (idempotent route), item (`operation_key`
    `site_theme_gift:t:{id}:c:{char}:item`), marks (`idempotency_key …:marks`); failure → 502, row stays pending, the
    next click retries with the same keys. 404 without a live theme / with empty contents, 409 when already granted.
    Fits the existing Nginx limit `^/battle-pass/activities/[a-z]+/(spin|pick|claim)$` — no Nginx change.
  - Admin `GET/POST /battle-pass/admin/site-themes`, `PUT/DELETE …/{id}` — `require_permission("themes:manage")`;
    times in/out as Kyiv wall-clock `*_kyiv`; validation: known slug, end > start, quantity 1..99 with an item,
    marks 0..100 000, item/title exist (400), no overlapping enabled windows (409); delete refused once claimed (409).
- user-service migration `0044` (`themes:manage`, no role grants → Admin only); RBAC test seeded explicitly
  (`TestThemesPermissions`).
Frontend:
- `api/siteTheme.ts`; `hooks/useSiteTheme.ts` (module store + `useSyncExternalStore`): fetch on start, every 10 min
  and on window focus; toggles `theme-<slug>` on `<html>` via `components/App/SiteThemeEffects.tsx` (mounted next to
  ClientPrefsEffects); preview `?theme=winter` / `?theme=none` (sessionStorage, `?theme=auto` clears) — open to
  everyone, purely cosmetic; fetch failure → no theme + console.warn.
- `Greeting.tsx`: in the winter theme «С наступающим, <ник>!» + live countdown to local 1 Jan 00:00, then
  «С Новым годом, <ник>!»; game date pill kept.
- `Hero/WinterGift.tsx` (rendered in Hero.tsx above DailyGiftHints, which is untouched): button only while the
  server theme is live and the gift is available; modal with the unwrapping animation and the list of contents;
  image `assets/winter_gift.png`.
- Admin `/admin/site-themes` «Оформление сайта» (`Admin/AdminSiteThemes/`, adminSections group «Система»,
  ProtectedRoute `themes:manage`): enabled, Kyiv start/end, state badge, gift editor (TitlePicker, reused ItemPicker,
  quantity, marks), claim counters.

## 5. Verification
- battle-pass-service: 330 passed (new `tests/test_site_themes.py`, 35 tests: window boundaries + DST conversion,
  public endpoint w/o auth, moderator 403 on all admin routes, validation, overlap, once per character + second
  character, lost race, pending → idempotent retry of all three parts, inactive theme, empty contents, migration seed).
- user-service: 938 passed, 5 skipped (incl. 7 new RBAC tests). py_compile OK on all modified Python files.
- Frontend: `npx tsc --noEmit` clean, `vite build` OK.
- Live (localhost): enabled the winter theme with title «Тест FEAT-233: Спаситель», item #1 × 3, 50 марок; `/home`
  shows `theme-winter` on <html>, «С наступающим, S!» + «до Нового года 6 дн 23:59:39»; the gift opened once
  (modal listed all three parts, title notification arrived), a repeat claim → 409, status `claimed`; admin page
  shows «Сейчас активна» and «Получили: 1»; `?theme=none` removes the class. No console errors.

## Visual theme (frontend, 2026-12-25)

- The `gold`, `gold-light`, `gold-dark` and `site-bg` Tailwind tokens are now CSS variables (`rgb(var(--gold) / <alpha-value>)`, and `site-bg` is `rgb(var(--site-bg) / 0.62)`). Their defaults live in index.css `:root`, and `html.theme-winter` overrides them. The ~40 literal gold and dark-fill values in index.css `@layer components` and the global.scss mixins were moved onto the same variables. Without the class every computed value is unchanged; I checked this in the browser.
- The winter block in index.css, all scoped under `html.theme-winter`: an icy palette (#d6eeff / #7cc4f5 / #5c9cd6 on navy #0b1426); `bg-black/NN` panels become navy at the same alpha; a frost sheen made of background layers (top edge plus two frosted corners); the `.site-header::after` garland, which breathes over 7 s and has no animation under reduce-motion; a `.site-logo` hue-rotate filter; the default background `background-winter.jpg`; `.hero-embers` hidden so nothing looks like snow.
- `keep-gold` opt-out (resets the variables): currency spans in the header, Lucide coin icons, Bestiary, Archive, the Arena3D HUD, the skill-tree books, parchment classes and rarity-legendary.
- 27 hardcoded `shadow-[…rgba(240,217,92…)]` in 20 visible files now use `rgb(var(--gold)/…)`. Long tail left: ~38 TS/TSX files (SVG fills/strokes, Arena3D, admin, ReactFlow) and 2 SCSS modules.
- The dev Vite process caches the ESM tailwind.config.js. Restart `frontend` once so dev picks up the variable tokens; `npm run build` already uses them.

## 6. Logging
[LOG] 2026-12-24 — PM: решения владельца и анализ записаны; задача отложена до завершения FEAT-262.
[LOG] 2026-12-24 — PM: владелец дал старт. Параллельно: full-stack (расписание тем, класс html.theme-winter, приветствие, «Зимний свёрток», админка), frontend (зимняя палитра, иней, гирлянда, логотип, фон), художник (зимний фон, картинка свёртка). Контракт между ними: класс `theme-winter` на <html>.
[LOG] 2026-12-24 — Full-stack: расписание тем и «Зимний свёрток» в battle-pass-service (миграция 0006), право themes:manage (user-service 0044, только админ), публичный /battle-pass/site-theme/active.
[LOG] 2026-12-24 — Full-stack: фронт — класс theme-winter на <html> по расписанию (+ предпросмотр ?theme=winter/none), новогоднее приветствие с отсчётом, кнопка и окно подарка на главной, админка «Оформление сайта».
[LOG] 2026-12-25 — Full-stack: тесты зелёные (battle-pass 330, user-service 938), tsc и сборка проходят; локально тема включена с тестовым подарком, подарок получен один раз, повтор — 409.
[LOG] 2026-12-25 — Frontend: токены gold/site-bg переведены на CSS-переменные, литералы золота в index.css и global.scss — тоже; без класса theme-winter вид не меняется (проверено в браузере).
[LOG] 2026-12-25 — Frontend: зимняя тема — ледяная палитра, тёмно-синие подложки, иней, тихая гирлянда на шапке (без мигания, при «облегчённой графике» без анимации), «замёрзший» логотип, зимний фон; искры на главной скрыты (чтобы не походили на снег). Золото оставлено для валюты, лора/пергамента, 3D и легендарной редкости.
[LOG] 2026-12-25 — Frontend: tsc и сборка проходят; скриншоты /home, /events, /events/tarot, локации, профиля, админки и шапки на 360px — ошибок в консоли нет. Dev-сервер нужно перезапустить, чтобы подхватить новый tailwind.config.js.
[LOG] 2026-12-25 — PM: по просьбе владельца в «Твоём пути» огоньки заменены на тихий снегопад (выключается в «Экономии графики»), кольцо портрета перекрашено через переменные, ромбики-руны в зиме — снежинки.
[LOG] 2026-12-25 — PM: ревью PASS, задача закрыта и закоммичена. На проде тема выключена — владелец включает её в «Оформлении сайта».
