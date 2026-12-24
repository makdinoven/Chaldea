# FEAT-265 — Ежедневная рулетка и календарь входов («Активности»)

Status: DONE

## 1. Feature Brief (RU)
Владелец (2026-12-24). Обе активности живут на странице «Активности» (`/events`, бывшие «События», где боевой пропуск).

**Рулетка**
- Бесплатная крутка раз в день (позже условием станет голос на RPG-топе — не сейчас, но заложить место под «условие крутки»).
- Лимит — на аккаунт, не на персонажа; награда уходит выбранному (активному) персонажу. Нет активного персонажа — крутить нельзя, RU-сообщение.
- Призы: предметы (админ сам настраивает список и шансы) и марки (1–10 марок; диапазон/вес задаёт админ). В будущем с маленьким шансом — донат-монеты (заложить тип приза расширяемым, но не делать сейчас).
- Красивая анимация прокрутки (лента или колесо в стиле сайта), результат — ясная карточка приза.

**Календарь входов**
- Лояльный принцип: в месяце 20 слотов наград, админ задаёт награду в каждый слот (предмет×кол-во и/или марки).
- Раз в календарный день игрок может забрать награду — она открывает следующий по порядку слот. Пропуск дня ничем не штрафуется: забытая награда остаётся той же в своём слоте. Максимум 20 наград в месяц.
- С 1-го числа прогресс начинается заново (кто пришёл в конце месяца — получает первые слоты; это принято владельцем).
- На аккаунт; награда — выбранному персонажу.

**Общее**
- «День» = календарный день по Europe/Kyiv, смена в 00:00 (проект под Украину).
- Админка: настройка пула рулетки и 20 слотов календаря (на месяц; удобно «скопировать прошлый месяц»), только Admin (как остальные админ-функции, RBAC-разрешения через миграцию).
- Деньги в текстах — только «марки». Мир — Эйдонэя.
- Без двойной выдачи: идемпотентность и защита от гонок (два клика / две вкладки).

## 2. Analysis

- **Owner service: battle-pass-service** (async SQLAlchemy, Alembic `alembic_version_battlepass`). It already
  resolves the active character (`/users/me` → `current_character_id`, `crud.get_active_character`), delivers
  items (`crud._deliver_item` → inventory internal route) and marks (`crud._deliver_gold_xp` → character-service
  `add_rewards`, world-paid ledger posting with `idempotency_key`), and nginx already routes `/battle-pass/`.
  No new cross-service calls, no nginx / compose changes.
- Both downstream routes are idempotent: inventory `operation_key` (FEAT-218, bound to the character; repeat →
  200 `[]`) and the ledger `idempotency_key` (repeat → `duplicate=true`, nothing added).
- The existing battle-pass claim delivers *before* recording the claim (a concurrent double claim of an item could
  deliver twice); this feature does it the other way round (see §3).
- Marks use the existing op type `battle_pass_reward` (allowed in `REWARD_GOLD_OP_TYPES`); a dedicated op type
  would need edits to `econ_core.py` copies in 4 services — left as an open question.

## 3. Design

**Tables** (migration `0003_daily_activities`):
- `act_roulette_prizes(kind, item_id, quantity, marks_min, marks_max, weight, is_active)` — `kind` is a string
  (`item` / `marks`), extensible for donate coins later.
- `act_roulette_spins(user_id, day_key DATE, character_id, prize_id, kind, item_id, quantity, marks, status,
  attempts, last_error, granted_at)` — `UNIQUE(user_id, day_key)`.
- `act_calendar_slots(month_key 'YYYY-MM', slot 1..20, item_id, quantity, marks)` — `UNIQUE(month_key, slot)`.
- `act_calendar_claims(user_id, month_key, slot, day_key, character_id, item_id, quantity, marks, status, …)` —
  `UNIQUE(user_id, day_key)` and `UNIQUE(user_id, month_key, slot)`.

**Flow (spin / claim):** resolve active character (400 if none) → retry older pending rows of the account → if
today's row exists: granted → 409, pending → re-deliver; else roll (server `SystemRandom`, weighted) / take slot
`count+1` → INSERT `pending` and COMMIT (an `IntegrityError` = lost race → re-read → 409 or re-deliver) → deliver
with keys `activity_roulette:u:{uid}:d:{day}:item|marks` / `activity_calendar:u:{uid}:m:{month}:s:{slot}:item|marks`
→ `granted`. Failure → stays `pending` with `attempts/last_error`, 502 with an RU message; the retry delivers the
stored prize to the stored character with the same keys, so it is never re-rolled and never granted twice.

**Day boundary:** `zoneinfo("Europe/Kyiv")`; `next_reset` = next local midnight (DST-aware) as UTC plus
`seconds_until_reset` (the client counts down from the server's number, independent of its own time zone).

**Spin condition hook:** `activities.check_spin_condition(db, user)` returns `None` (free daily spin). A future
vote check returns an RU message → 403.

**RBAC:** `activities:read`, `activities:update` — user-service migration `0042` (revision `0042`), no role grants
(Admin only; admin gets everything automatically). Seeded in `test_rbac_permissions.py::TestActivitiesPermissions`.

**API:** see `docs/services/battle-pass-service.md` → «Daily activities».

### 3.1 Rework: «Карты Таро» replaces the roulette (owner decision, 2026-12-24)

**Tables** (battle-pass migration `0004_tarot_cards`; drops `act_roulette_prizes` / `act_roulette_spins`):
- `act_tarot_cards(id 0..21 PK no autoincrement, name, weight, image_url)` — seeded with the 22 classic names.
- `act_tarot_rewards(card_id FK, sort_order, kind, item_id, amount)` — `kind` ∈ item / active_xp / marks /
  donate_coins (string, extensible); `amount` = item quantity (≤99) or the amount (XP/marks ≤100 000, coins ≤10 000).
- `act_tarot_settings(id=1, back_image_url)`.
- `act_tarot_draws(user_id, day_key, card_ids "a,b,c,d,e,f", status drawn|pending|granted, picked_position,
  picked_card_id, character_id, rewards_json snapshot, xp_done, attempts, last_error, …)` — `UNIQUE(user_id, day_key)`.

**Deal:** first GET of the Kyiv day → six distinct eligible cards (weight > 0 and ≥ 1 reward) by successive
weighted draws without replacement (`SystemRandom`); fewer than six → 409 «Карты Таро ещё не настроены».
INSERT races (two tabs) → `IntegrityError` → re-read the winner's six. The status exposes only `positions`
and the back image before the pick, only the chosen card after it; `card_ids` never leaves the server.

**Pick:** `POST /battle-pass/activities/tarot/pick {position}` → retry older pending draws → conditional
`UPDATE … SET status='pending', picked_* , rewards_json WHERE status='drawn'` (the loser of a race re-delivers
the winner's card) → deliver → `granted`. Keys `activity_tarot:u:{uid}:d:{day}:r:{line}:{kind}`: item →
inventory `operation_key`; marks → character-service ledger `idempotency_key`; donate coins → new user-service
`POST /users/internal/{uid}/donate-coins/credit` (ledger `donate_coin_ledger`, UNIQUE key); active XP →
raw `UPDATE character_attributes.active_experience` in the same transaction as `xp_done=1`, run after the HTTP
parts. Failure → `pending` + 502; any later pick re-delivers the same snapshot. Nginx rate limit (PM) covers
`/tarot/pick`.

**Donate coins (user-service, migration `0043`):** `users.donate_coins INT NOT NULL DEFAULT 0` +
`donate_coin_ledger(user_id, amount, reason, idempotency_key UNIQUE, created_at)`; balance on `/users/me`.
Frontend label: one constant `DONATE_COINS_LABEL = 'Донат-монеты'` (`api/activities.ts`).

**Art:** photo-service `POST /photo/upload_tarot_image` (`kind=face|back`, `card_id`, `activities:update`,
S3 `tarot_images/`); battle-pass accepts only URLs containing `/tarot_images/`. Placeholder art
(`TarotArt.tsx`): dark card, double gold frame, Roman numeral + name, 7:12 (the owner's art size).

**Frontend:** `/events/tarot` (`/events/roulette` → redirect): 6 backs (row on desktop, 3×2 on mobile), pick →
the other five char/ember/fade (`motion`), the chosen one 3D-flips; rewards beside (below on mobile) via
`RewardIcon` (new variants `active_xp`, `donate_coins`); «Возвращайся завтра» + Kyiv countdown; reduced motion
respected. Admin tab «Карты Таро» (22 expandable cards: name, weight, face upload, reward rows with ItemPicker)
+ card-back upload; page and admin-panel section renamed «Карты Таро и календарь».


### 3.2 Calendar upgrades: milestones, month theme, home hints (owner, 2026-12-24)

- **Milestones:** `act_calendar_slots.is_milestone` (migration `0005_calendar_milestones`; existing slots
  5/10/15/20 set). `CalendarSlotIn.is_milestone` omitted → default 5/10/15/20; copy-previous copies the flag.
  Player page: a milestone entry spans two grid cells (2/3/6 columns → four days + one milestone fill whole rows),
  gold double frame + glow + «веха» label. Same reward model.
- **Theme:** `act_calendar_themes(month_key PK, title ≤64, flavor ≤200, image_url, updated_at)`;
  `PUT /battle-pass/admin/activities/calendar/{YYYY-MM}/theme` (activities:update; strings trimmed, empty →
  null, all null → row deleted; image URL must contain `/calendar_images/`; bad month → 400). Not copied by
  copy-previous. Upload: photo-service `POST /photo/upload_calendar_image` (folder `calendar_images/`).
  Default when unset: title «Календарь входов» + a stock flavour line + a soft gold glow instead of a picture.
- **Diary page:** `/events/calendar` restyled as an almanac page (ruled dark parchment, inner gold frame,
  header illustration fading into the page, serif italic flavour); taken day = wax seal; today =
  «Сегодня можно забрать» + gold ring + «Забрать»; future days dimmed. Claim flow, countdown, RU errors and
  banknote icons unchanged.
- **Home hints:** `GET /battle-pass/activities/daily-hints` → `{calendar_available, tarot_available,
  battle_pass_claimable}`; read-only (does not deal the Tarot six or enrol in the BP), each part fail-safe.
  BP claimable = reached level × available track with no `bp_user_rewards` row (season active or grace), or an
  open-week mission with fresh progress ≥ target and no `completed_at` (season active).
  Frontend `HomePage/Hero/DailyGiftHints.tsx` (one call; chips «Дар дня ждёт» → /events/calendar,
  «Карта Таро не открыта» → /events/tarot, «Награда пропуска ждёт» → /events/battle-pass; error → no chips +
  `console.warn`), rendered under the portrait; Hero.tsx edit = import + one line + column flex.

## 4. Tasks

- [x] Backend: models, migration 0003, `activities.py`, schemas, routes, `_deliver_item(operation_key=…)`.
- [x] user-service: migration 0042 + RBAC tests.
- [x] QA: `tests/test_activities.py` (60 tests) + conftest mirrors (`items`), admin permissions in `ADMIN_USER`.
- [x] Frontend: `api/activities.ts`; `Events/Activities/*` (cards on `/events`, `/events/roulette`,
      `/events/calendar`); `Admin/AdminActivities/*` (`/admin/activities`, item picker); routes in `App.tsx`;
      admin panel entry in `adminSections.ts`.
- [x] Docs: `docs/services/battle-pass-service.md`.
- [x] Tarot rework: battle-pass migration 0004 + `activities.py`/schemas/routes, roulette code and tests removed;
      user-service migration 0043 + credit route + `/users/me`; photo-service upload route; frontend TarotPage,
      TarotArt, TarotCardsTab, RewardIcon variants; docs (battle-pass, user-service, photo-service).

## 5. Verification

- battle-pass-service: `pytest --asyncio-mode=auto` → 242 passed (60 new); py_compile on changed files OK.
- user-service: `pytest` → 921 passed, 5 skipped (6 test functions / 8 cases new).
- frontend: `npx tsc --noEmit` clean, `npm run build` OK.
- Live (localhost, Chrome): admin pool configured (item «Зелье здоровья (малое)» ×1 weight 10, marks 1–10
  weight 10), December 2026 calendar saved (slot 1 = item + 1 mark, slots 2–20 = N marks); one spin → item
  delivered to the active character, row `granted`; one calendar claim → slot 1 `granted`; «Возвращайся завтра»
  with the Kyiv countdown on both pages; no console errors; no horizontal overflow at 360px.
- Tarot rework: battle-pass `pytest --asyncio-mode=auto` → 255 passed (41 in `test_tarot.py`; roulette tests
  removed); user-service → 931 passed, 5 skipped (new `test_donate_coins.py`); photo-service → 288 passed (new
  `test_tarot_image.py`); tsc clean, build OK. Live: migrations 0004 / 0043 applied; 6 cards configured (all four
  reward kinds), `/events/roulette` redirected to `/events/tarot`, status JSON carried no card names / ids,
  one pick → «Солнце» (+50 active XP) to the active character, draw `granted`, `xp_done=1`, attempts 1; burn +
  flip seen; /events card shows today's arcana; no console errors; no overflow at 360px.
- Calendar upgrades: battle-pass 293 passed (`test_calendar_extras.py` 36 cases: milestones, theme CRUD and
  validation, daily hints incl. BP claimable, fail-safe; theme route added to the 403 list); photo-service
  `test_tarot_image.py` 12 passed (+3 calendar upload); tsc clean, build OK. Live: migration 0005 applied; theme
  «Месяц Инея» + flavour set for 2026-12 (no image upload); /events/calendar shows the theme, day 1 sealed,
  milestones 5/10/15/20 large, future days dimmed; /home shows one chip «Награда пропуска ждёт» (a finished
  BP task is waiting; calendar and Tarot already taken today → hidden). No console errors; calendar fits 360px.
  Pre-existing: on /home at 360px a `site-link` (not part of this feature) sticks out 4px.

## 6. Logging
[LOG] 2026-12-24 — PM: задача создана по ответам владельца, запущен full-stack агент.
[LOG] 2026-12-24 — Full-stack: разбор — владелец battle-pass-service (уже выдаёт предметы и марки, знает активного персонажа); новых межсервисных вызовов нет.
[LOG] 2026-12-24 — Full-stack: бэкенд — 4 таблицы (миграция battle-pass 0003), рулетка и календарь, запись заявки до выдачи + ключи идемпотентности, повтор «зависших» выдач.
[LOG] 2026-12-24 — Full-stack: права activities:read/update — миграция user-service 0042 (только админ), тесты RBAC.
[LOG] 2026-12-24 — Full-stack: тесты — 60 новых в battle-pass (вся служба 242 зелёных), user-service 921 зелёный.
[LOG] 2026-12-24 — Full-stack: фронтенд — карточки на /events, страницы /events/roulette и /events/calendar, админка /admin/activities; tsc и сборка проходят.
[LOG] 2026-12-24 — Full-stack: живая проверка на локалке — пул и календарь настроены, одна крутка и одна награда календаря выданы активному персонажу.
[LOG] 2026-12-24 — Full-stack: по решению владельца рулетка заменена на «Карты Таро» — миграция battle-pass 0004 (22 аркана, награды, рубашка, расклады; таблицы рулетки удалены), выдача всех четырёх видов наград с ключами идемпотентности.
[LOG] 2026-12-24 — Full-stack: донат-монеты — миграция user-service 0043 (колонка + журнал с ключом), внутренний маршрут начисления, баланс в /users/me; загрузка картинок карт в photo-service.
[LOG] 2026-12-24 — Full-stack: фронтенд — /events/tarot (горение пяти карт, переворот выбранной), редирект со старого адреса, вкладка «Карты Таро» в админке; тесты зелёные (battle-pass 255, user 931, photo 288), живая проверка пройдена.
[LOG] 2026-12-24 — Full-stack: календарь — вехи (по умолчанию 5/10/15/20, переключаются в админке, копируются с прошлым месяцем) и тема месяца (название, подпись, картинка) — миграция battle-pass 0005, загрузка картинки через photo-service.
[LOG] 2026-12-24 — Full-stack: страница календаря переоформлена под старый альманах — печать на полученных днях, «Сегодня можно забрать», вехи крупнее.
[LOG] 2026-12-24 — Full-stack: подсказки на главной — один запрос daily-hints (дар дня, карта Таро, награда пропуска), фишки под портретом; тесты зелёные, живая проверка пройдена.

## 7. Summary (RU)
Готово: ежедневная рулетка и календарь входов на странице «Активности». Лимиты на аккаунт, награда — активному персонажу,
день по Киеву. Двойная выдача исключена уникальными ограничениями в БД и ключами идемпотентности; сбой выдачи оставляет
приз «в ожидании», следующая попытка выдаёт тот же приз ровно один раз. Админка — только для администратора.
Открытые вопросы: отдельный тип операции в журнале экономики для марок (сейчас «Награда боевого пропуска»);
показывать ли игрокам шансы призов (сейчас показываются).
[LOG] 2026-12-24 — Full-stack: по ревью PM марки нарисованы бумажной банкнотой (зелёная «бумага» + lucide Banknote, токен banknote в tailwind), монет больше нет; карточка приза дня теперь называет персонажа, который его получил (а не текущего); тесты 243 зелёных, tsc и сборка проходят.

**Доработка 24.12:** ежедневная рулетка заменена на «Карты Таро» — каждый день шесть старших арканов из 22 (вес и набор наград задаются в админке: предметы, активный опыт, марки, донат-монеты), игрок открывает одну, остальные сгорают и не раскрываются. Календарь входов не менялся.

**Доработка календаря 24.12:** вехи на 5/10/15/20 днях (любой день можно сделать вехой), тема месяца с названием, подписью и картинкой, страница в стиле старого альманаха; на главной под портретом — подсказки «Дар дня ждёт», «Карта Таро не открыта», «Награда пропуска ждёт».
[LOG] 2026-12-24 — PM: ревью пройдено (PASS), задача закрыта и закоммичена.
