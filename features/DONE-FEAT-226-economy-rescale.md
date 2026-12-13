# FEAT-226: Пересчёт экономики в «малые числа» (÷8–10)

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Цены предметов и денежные константы на проде были примерно на порядок выше, чем денег в мире
(казны краёв Ороса — 1,3–9,4 тыс. марок, налог 50–280 за пересчёт). Исследование
`chaldea_demo_quests/economy_scale.md` предложило масштаб «÷8–10»; владелец его утвердил.
Сначала пересчитываем старые цены и все админские денежные данные, затем — захардкоженные значения в коде.

### Бизнес-правила
- Цены предметов делятся примерно на 8–10 по таблице исследования; оружие — `max(2, round(старая/8))`.
- Продаваемый предмет не дешевле 2 марок; товары для скупщика краденого — не дешевле 5.
- Предметы без цены (NULL) и с ценой 0 получают явную цену (0 и NULL иначе считаются по базовой цене группы товаров).
- Новые персонажи стартуют с 10 марками (было 100).
- Кошельки игроков (персонажи, принадлежащие аккаунтам) с суммой больше 10 приводятся ровно к 10 через
  проводки `admin_adjust` (решение владельца, принято в ходе работ).
- Пересчитываются: штрафы закона, корабли (цены, ремонт за пункт корпуса, жалованье матросов, билеты),
  дома (стройка, налог), потолок займа и минимальная сумма банка, курс пожертвований фракциям,
  краденые тюки, строки лавок НПС, опыт гильдии за марку (0.1 → 0.8, чтобы опыт не упал).
- Симуляция краёв (базовые цены групп, кошельки, казны, караваны) не пересчитывается.

### UX / Пользовательский сценарий
1. Игрок видит в лавках, у кораблей, в доме и у стражи цены в единицах и десятках марок.
2. Новый персонаж получает 10 марок.
3. Воскрешение в подземелье стоит 40 марок, золото в комнатах — около половины уровня.

### Edge Cases
- Целочисленное округление при малых ценах: продажа предмета ценой 1 торговцу невозможна — поэтому минимум 2.
- Предмет «Трансмутированный ресурс (мифический)» нельзя сохранить через админку (валидатор запрещает
  мифическую редкость не у снаряжения) — цена осталась 2500, нужен ответ владельца.

### Вопросы к пользователю (если есть)
- [ ] Предмет 30 (мифический ресурс): сменить редкость на легендарную или разрешить сохранение? → Ответ: ...
- [ ] Боевой пропуск: награды золотом (50/100) и задания «заработать 499 / потратить 250» — менять только через
      деструктивную пересборку уровней/заданий (сбрасывает полученные награды и прогресс). Делать ли это или
      писать неразрушающий эндпоинт? → Ответ: ...
- [ ] 5 неигровых по смыслу, но не-НПС персонажей без владельца (id 10, 14, 212, 213, 699, по 100–130 марок) —
      кошельки не трогали. Урезать ли их тоже? → Ответ: ...
- [ ] Цены, заданные по формуле: Броня Скитальца 28, Мегалинк 16, Церемониальный меч 13 — подтвердить. → Ответ: ...

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Source: `chaldea_demo_quests/economy_scale.md` (full out-of-scale table and risks).

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| dungeon-service | constants | `app/gameplay.py` (`DEFAULT_REVIVE_COST`), `app/generator.py` (`GOLD_BASE`, `GOLD_PER_LEVEL`, `MERCHANT_PRICE_PER_LEVEL`) |
| character-service | API input default | `app/sea_admin.py` (`ShipCreateIn.fare_base` / `fare_per_zone` defaults) |
| frontend | admin form defaults, player fallback | `NpcShopEditor.tsx`, `PropertyPanel.tsx`, `ShipClassesCard.tsx`, `ShipForm.tsx`, `DungeonRoom.tsx` |
| prod data (admin API only) | items, NPC shop rows, law, sea, houses, sim params, factions, starter kits, dungeon room, player wallets | see `chaldea_demo_quests/econ_rescale/changes.md` |

### Existing Patterns
- Everything except the dungeon constants and the frontend defaults is admin-editable data; it was changed on prod
  through the existing admin endpoints, no SQL.
- `econ_core.item_base_price`: price `NULL` **and `0`** fall back to the goods-group base price (weapons 120, jewellery 200),
  so "0 = worthless" does not hold — every item got an explicit positive price.

### Cross-Service Dependencies
None changed: no API contract or schema changes.

### DB Changes
- None (no migrations). Prod data changed through admin endpoints (logged with old → new in `changes.md`).

### Risks
- Guild orders: `econ_guild_orders` stores only units/price_mult/markup (no frozen price); pay is computed live from
  `items.price`. Cheaper items mean more pieces per order, but the total marks an order can pay out are unchanged
  (sim scale, 84 open orders, ~658k marks). Owner decision: per-character daily payout cap (task #8, see §3).
- Battle pass rewards/missions not rescaled (admin flow is destructive, see questions).
- Code fallbacks that mirror DB column defaults / the JSON sim-params defaults (`SimParams.bank_*`, `guild_xp_*`,
  `EconSettings.donation_marks_per_point`, `npc_sailor_wage`, migration seeds for law levels, ship classes, house
  build costs) were intentionally NOT changed: they only apply to a fresh DB, and changing them without a migration
  would make the code disagree with the column `server_default`s. A fresh install therefore still starts on the old scale.

---

## 3. Architecture Decision (filled by Architect — in English)

Scale ÷8–10 per the report. Values chosen:
- Dungeon: revive 500 → 40; room gold `max(1, round((1 + 0.5·L)·U(0.7,1.3)))` (was `10 + 4·L`); merchant fallback
  price per level 5 → 1 (markup 1.5 kept). Frontend fallback `revive_gold_cost ?? 40` kept in sync.
- Frontend admin defaults: NPC shop editor buy price 100 → 10; dungeon merchant item 100 → 10; ship class price
  1000 → 200 and repair 5 → 1; ship fare 10/5 → 2/1 (backend `ShipCreateIn` defaults mirror it).
- Prod data: see §6 of `chaldea_demo_quests/econ_rescale/plan.md` and the full log `changes.md`.

### Guild payout cap (tasks #8–#10, owner decision)
- New sim param `guild_marks_daily_cap` (int, default 40, bounds 0…1e6, 0 = no limit), editable on the admin
  «Экономика → Гильдия» tab via the existing `PUT /admin/economy/sim` (`economy:settings`).
- Counter: new column `econ_guild_xp_days.marks` on the existing per-character/per-UTC-day row (UTC midnight = 03:00 MSK,
  same boundary as locations-service daily quests). The hand-in already creates the row in a short transaction
  (`ensure_xp_day_row`) and now locks it FOR UPDATE **before** the acceptance (lock order orders → xp_days unchanged),
  so concurrent hand-ins of one character serialize on it — race-safe, no ledger scans.
- Acceptance: `pieces_by_cap = floor(cap_left / unit_price)`; only fully-paid pieces are taken, the rest stays in the bag
  (partial 200 with reason); 0 pieces → 409 with «лимит исчерпан» or «остатка не хватит на 1 шт.».
- View: `payout {daily_cap, used_today, left_today|null}`; `offers[].max_accept` also bounded by the cap.
- Migration `057_guild_marks_daily_cap`: guarded ADD COLUMN + writes the key (40) into the stored params JSON when
  missing; downgrade removes both.

### Security Considerations
- No new endpoints. Prod writes used the owner's admin session and existing RBAC-protected endpoints.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Rescale prod admin data via admin API (before snapshots, log) | Backend Developer | DONE | `econ_rescale/*` | — | re-GET matches plan |
| 2 | Cut player wallets > 10 to 10 via `admin_adjust` | Backend Developer | DONE | `econ_rescale/changes.md` | — | invariant ok, ledger_sum 0 |
| 3 | Dungeon constants | Backend Developer | DONE | `gameplay.py`, `generator.py` | — | tests pass |
| 4 | Frontend defaults | Frontend Developer | DONE | 5 `.tsx` files | — | tsc + build pass |
| 5 | Tests for the rescaled dungeon numbers | QA Test | DONE | `tests/test_feat177_generator.py` | #3 | pytest pass |
| 6 | Docs | Backend Developer | DONE | `docs/services/dungeon-service.md`, `docs/services/character-service.md` | — | — |
| 7 | Review | Reviewer | DONE | all | #1–#6, #8–#10 | Checklist passed |
| 8 | Guild orders: per-character daily payout cap (`guild_marks_daily_cap`, default 40, migration 057) | Backend Developer | DONE | `econ_sim.py`, `econ_guild.py`, `economy_guild_crud.py`, `models.py`, `schemas.py`, `alembic/versions/057_guild_marks_daily_cap.py` | — | capped hand-in, 409 texts, view `payout` |
| 9 | Guild window shows the daily allowance; admin param field + hint + guide line | Frontend Developer | DONE | `GuildModal.tsx`, `EconomyGuild.tsx`, `paramHints.ts`, `EconomyGuide.tsx`, `types/economy.ts` | #8 | tsc + build pass |
| 10 | Tests for the cap | QA Test | DONE | `tests/test_econ_guild_marks_cap.py` (+ fixtures/head asserts in 4 existing test files) | #8 | pytest pass |

---

## 5. Review Log (filled by Reviewer — in English)

### Review 2026-12-14 — PASS

**Checked**
- Dungeon constants (`DEFAULT_REVIVE_COST` 40, gold `1 + 0.5·L`, merchant fallback `1·L`) and the frontend mirror
  (`DungeonRoom.tsx` `?? 40`), admin form defaults, `ShipCreate` fare defaults 2/1 — constants only, no contract change.
- Guild cap race safety: the `econ_guild_xp_days` row is now locked FOR UPDATE right after the order row and BEFORE
  money/acceptance/inventory — this matches the documented global order (`econ_guild_orders → econ_guild_xp_days →
  … → character_inventory`; the old code locked it after `character_inventory`, so the move also fixes that ordering).
  Parallel hand-ins of one character serialize on the row; counter written in the same transaction as the posting.
- Math: `pieces_by_cap = cap_left // price`, only fully paid pieces; `limited_by = daily_cap` only when the cap is the
  strict minimum; 0 = unlimited (`marks_left → None`); counter increments even with cap 0; row missing with cap > 0 →
  409 retry (only possible at the UTC midnight edge between `ensure_xp_day_row` and the flow; retry works).
  Ledger metadata gets `marks_daily_cap`, `marks_used_before`; `acc.total == paid_purse + paid_treasury`.
- Migration 057: id 25 chars, single head (tests updated), guarded ADD COLUMN, key written only when missing,
  downgrade removes both; local DB is at 057 with `marks` column and key 40.
- Cross-service: `econ_guild_xp_days` is read by no other service; `GuildView.payout` is optional (older frontends OK).
- Security: no new endpoints; param goes through the existing `economy:settings` PUT with bounds 0…1e6, int-only.
- Frontend: all touched files are `.tsx`/`.ts`, Tailwind only (no SCSS in GuildModal / EconomyGuild), no `React.FC`,
  new banner uses `text-xs sm:text-sm` and flows inside the existing responsive modal; errors shown via toast (`detail`).

**Fixed by Reviewer**
- `GuildModal.tsx`: with the cap exhausted every offer has `max_accept = 0`, and the hint under the quantity said
  «у жителей не хватает денег» — misleading. Added `capBlocksSelected` (cap on, `left_today < unit_price`) → the hint
  now names the daily limit and the 03:00 MSK reset.

**Automated checks**
- `py_compile` on all modified Python (character-service, dungeon-service) — OK.
- character-service full suite (`pytest tests --asyncio-mode=auto -x`, 11 515 collected) — exit 0, no failures;
  guild cap + guild API + guild admin files — 136 passed.
- dungeon-service full suite (948 collected) — exit 0; `test_feat177_generator.py` — all pass.
- frontend `npx tsc --noEmit` — 0 errors; `vite build` (outDir /tmp) — built (after the fix).

**Live verification (localhost, Chrome)**
- Admin «Экономика → Гильдия»: field «Лимит выплат персонажу в сутки, денег» = 40; `GET /characters/admin/economy/guild`
  returns `guild_marks_daily_cap: 40`; zero console errors.
- Player guild window (temp NPC + temp order, cleaned up — see §6): banner «Сегодня гильдия заплатит вам ещё до 40 марок»;
  `max_accept` bounded by the cap (10-mark item: 4 of 5); hand-in of 5 → 200 partial «Принято 4 из 5 шт. — дневной лимит
  выплат гильдии (40 марок) исчерпан…», wallet +40; next hand-in → 409 «Гильдия сегодня больше не платит вам…»;
  cap raised to 45 → 30-mark item 409 «…ещё только 5 марок — этого не хватит даже на 1 шт. (цена 30 марок)…», 5-mark
  item partial 1 of 3; cap restored to 40. Exhausted banner + fixed hint rendered; zero console errors.

**Notes (not blockers)**
- With prod `guild_xp_per_mark` 0.8 and the 40-mark cap, guild XP is effectively ≤ 32/day (the 200 XP cap is not reached)
  — an owner balance decision, mention to the owner.
- «Сколько примут (1)» shows 1 even when `max_accept = 0` — pre-existing behaviour, untouched.

Self-checks done:
- `python -m py_compile` on modified Python files — OK
- dungeon-service `pytest tests --asyncio-mode=auto --timeout=30 --timeout-method=signal` — all pass (incl. 7 new tests)
- character-service `pytest tests --asyncio-mode=auto` — 11 498 tests, 0 failures, 0 errors, 2 skipped
- frontend `npx tsc --noEmit` — OK; `vite build` (outDir /tmp) — OK
- Guild cap (#8–#10): `tests/test_econ_guild_marks_cap.py` 13 tests + all guild/reputation-guild/admin tests — pass;
  character-service full suite — 11 513 passed, 2 skipped, 0 failed; frontend tsc + build — OK; migration 057 up/down/up on local MySQL — OK;
  live: `GET /characters/admin/economy/guild` returns `guild_marks_daily_cap: 40`, admin «Гильдия» tab shows the field
  (Chrome, localhost). Player window not checked live (no guild NPC in the local DB) — covered by API tests.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-13 — Backend Dev: снят срез данных прода (предметы, лавки, закон, море, дома, параметры симуляции, фракции, стартовые наборы, данж, кошельки) в econ_rescale/before_*
[LOG] 2026-12-13 — Backend Dev: план пересчёта записан в econ_rescale/plan.md
[LOG] 2026-12-13 — Backend Dev: на проде пересчитаны 132 предмета (предмет 30 не сохраняется — валидатор редкости), 5 строк лавок, штрафы, 3 класса кораблей, 30 кораблей, жалованье матросов, 57 ступеней стройки, налог на дом, параметры банка и гильдии, курс пожертвований, 3 стартовых набора (10 марок), отдых в данже 1
[LOG] 2026-12-13 — Backend Dev: по решению владельца 28 кошельков игроков приведены к 10 марок проводками admin_adjust (снято 15 617), инвариант ok, ledger_sum 0
[LOG] 2026-12-13 — Backend Dev: боевой пропуск не тронут — единственный админский путь удаляет и пересоздаёт уровни/задания с потерей полученных наград и прогресса
[LOG] 2026-12-13 — Backend Dev: константы данжа (воскрешение 40, золото 1+0.5·ур., запасная цена торговца 1·ур.) и дефолты фронтенда пересчитаны, тесты и сборка проходят
[LOG] 2026-12-13 — QA: character-service 11 498 тестов — 0 падений; dungeon-service — все проходят (+7 новых)
[LOG] 2026-12-13 — Backend Dev: по решению владельца добавлен дневной лимит выплат гильдии на персонажа (guild_marks_daily_cap, 40 марок, сутки с 03:00 МСК), счётчик в econ_guild_xp_days.marks, миграция 057
[LOG] 2026-12-13 — Frontend Dev: окно гильдии показывает остаток дневного лимита; параметр, подсказка и строка гайда в админке экономики; tsc и сборка проходят
[LOG] 2026-12-13 — QA: 13 тестов лимита (под лимитом, частичный приём, лимит исчерпан, новые сутки, смена параметра, раздельно по персонажам)
[LOG] 2026-12-14 — Reviewer: в окне гильдии при исчерпанном лимите подсказка у товара говорила «у жителей не хватает денег» — исправлено в GuildModal.tsx (теперь называет дневной лимит); tsc и сборка проходят
[LOG] 2026-12-14 — Reviewer: живая проверка на локалке — временно создан НПС-гильдиец (id 1000133) и тестовый заказ (id 4, «Шкуры и ткани», регион 15), персонаж 761 перенесён в локацию 1161; после проверки НПС удалён, заказ закрыт, персонаж возвращён в 197. Проводки сдач (операции на 45 марок) остались в локальной БД
[LOG] 2026-12-14 — Reviewer: ревью пройдено (PASS)
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Прод: полный журнал с «было → стало» — `D:\zdesyalyajitdudka\chaldea_demo_quests\econ_rescale\changes.md`
  (срезы «до» — `before_items.txt`, `before_settings.json`, `before_wallets.json`, план — `plan.md`).
- Код (не закоммичено): константы dungeon-service, дефолты админских форм и запасная цена воскрешения на фронтенде,
  дефолт билета при создании корабля в character-service, тесты, документация.

### Что изменилось от первоначального плана
- Добавлено урезание кошельков игроков до 10 марок (решение владельца в ходе работ).
- Цены «дикий лук» и «ювелирный лом» — 2, а не 1 (правило «не дешевле 2»).

### Оставшиеся риски / follow-up задачи
- Предмет 30, боевой пропуск, персонажи без владельца, цены по формуле — см. вопросы в §1.
- Константы данжа вступят в силу только после деплоя (до него воскрешение на проде стоит 500).
- Тексты/статьи Технобука и диалоги, где названы старые цены, не проверялись.
- Миграция 057 (колонка `marks` и параметр лимита 40) применится на проде автоматически при деплое character-service.
- При курсе опыта 0,8 за марку и лимите 40 марок опыт от гильдии на проде фактически не больше ~32 в сутки
  (лимит опыта 200 не достигается) — стоит решить владельцу, устраивает ли это.

### Итог ревью (2026-12-14)
- Вердикт: **PASS**. Дневной лимит выплат гильдии защищён от гонок (строка дня блокируется до приёма, в правильном
  порядке блокировок), частичный приём и отказы с русскими текстами работают; миграция 057 безопасна (одна голова,
  защищённые шаги, откат).
- Ревьюер исправил подсказку в окне гильдии: при исчерпанном лимите она ошибочно говорила «у жителей не хватает денег».
- Проверки: character-service — 11 515 тестов, 0 падений; dungeon-service — 948 тестов, 0 падений; tsc и сборка
  фронтенда — без ошибок; вживую на локалке проверены админская вкладка «Гильдия» и окно гильдии игрока (сдача в пределах
  лимита, частичный приём, отказ при исчерпанном лимите), ошибок в консоли нет.
- Изменения не закоммичены.
