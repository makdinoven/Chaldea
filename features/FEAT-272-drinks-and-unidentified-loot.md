# FEAT-272: Напитки — свой слот сытости; неопознанная редкая добыча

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
Решения владельца от 31.12 (по итогам исследования расходников, `chaldea_demo_quests/consumables/research.md`):

**А. Напитки — отдельный слот сытости.** Сейчас напиток считается едой: выпил чай — обед уже не съесть.
Нужно, чтобы у персонажа одновременно было одно активное действие еды и одно — напитка. Каждый слот
держится 24 ч и даёт свою небольшую прибавку к характеристикам и к восстановлению; прибавки складываются.

**Б. Неопознанная редкая добыча.** Механика опознания есть (флаг, эндпоинт, свитки, значок в интерфейсе), но
ни один источник не создаёт неопознанных вещей. Новое правило: предметы редкости «редкая» и выше из добычи
мобов и подземелий приходят неопознанными. Обычные — опознанными, как сейчас. Награды заданий, покупки,
крафт, выдача админом и обмен — опознанными.

### Бизнес-правила
- Персонаж может быть одновременно сыт (еда) и под напитком; второй напиток, пока действует первый, — нельзя.
- Бонусы еды и напитка складываются: статы — суммой модификаторов, восстановление — база × (1 + еда + напиток).
- Напиток помечается в редакторе предметов («Напиток» внутри блока «Еда»). Существующие напитки на проде
  остаются едой, пока их не перепометят.
- Неопознанной приходит только добыча (мобы, подземелья) снаряжения редкости «редкая» и выше.
- Неопознанное нельзя надеть, заточить, вставить камень, продать торговцу/скупщику, обменять и бросить на
  землю; можно опознать свитком подходящего уровня, выставить на аукцион, положить в кладовую.

### UX / Пользовательский сценарий
1. Игрок ест блюдо, затем пьёт чай — оба действия видны в «Показателях» отдельными плашками («Сытость», «Напиток»).
2. В меню предмета-напитка пункт «Выпить», в строке типа — «Напиток».
3. Редкий меч с моба приходит с меткой «?»; «Надеть» отвечает «Предмет не опознан», «Опознать» тратит свиток.
4. На аукционе такой лот помечен «? Не опознан».

### Edge Cases
- Еда и напиток истекают независимо; после истечения слот снова свободен.
- Стопки не смешивают опознанные и неопознанные строки.
- При раздаче добычи подземелья купленное у торговца подземелья выдаётся опознанным.

### Вопросы к пользователю (если есть)
- [ ] Неопознанной становится только **снаряжение** «редкая+» (не ресурсы/расходники). Оставить так или расширить на все типы?
- [ ] Бонус напитка к восстановлению — половина бонуса еды той же редкости (+25/50/75/100 %). Подходит?
- [ ] Кухня дома продлевает и напитки (как еду). Оставить?
- [ ] Неопознанное нельзя обменять между игроками (обмен переносит предметы по `item_id` и потерял бы флаг). Ок?

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| character-attributes-service | model + migration + endpoint + regen | `app/models.py`, `app/constants.py`, `app/regen.py`, `app/main.py`, `app/schemas.py`, `app/crud.py`, `alembic/versions/011_satiety_drink_slot.py` |
| inventory-service | model + migration + endpoints | `app/models.py`, `app/schemas.py`, `app/main.py`, `app/crud.py`, `alembic/versions/041_item_is_drink.py` |
| battle-service | loot grant flag | `app/main.py` |
| dungeon-service | loot grant flag, origin split | `app/gameplay.py`, `app/http_clients.py` |
| locations-service | sell/drop identified-only | `app/crud.py`, `app/main.py` |
| frontend | rest panel, admin form, labels, auction badge, trade filter | see section 4 |

### Existing Patterns
- Satiety: `character_satiety` (one row per character, `UNIQUE(character_id)`), lazily settled in `regen.settle_regen`.
  Food = `items.is_food`, consumed via `POST /inventory/{cid}/eat-food` → `POST /attributes/internal/{cid}/satiety`.
  No drink marker existed (drinks on prod were plain food).
- Identification: `character_inventory.is_identified` (NOT NULL default 1), `POST /inventory/{cid}/identify`,
  `crud.RARITY_IDENTIFY_LEVEL`, `items.identify_level` on scrolls. Equip / sharpen / sockets / backpack already refuse
  unidentified rows; auction and house storage preserve the flag. No grant path ever created `is_identified = 0`.
- Loot paths: battle-service `_distribute_pve_rewards` (mob kills, incl. dungeon fights) and dungeon-service group
  inventory (`distribute_loot`, `_deliver_leftovers_to_leader`) — both through
  `POST /inventory/internal/characters/{cid}/items`. character-service only serves `mob-reward-data` (loot table),
  it grants nothing. Location loot (`location_loot`) is only player-dropped items.

### Gaps found (identification)
- Stacking ignored the flag (`_add_item_to_inventory_core`, `return_item_to_inventory`, `_add_items_to_inventory`).
- Trade moves by `item_id` and creates fresh rows — an unidentified item would arrive identified.
- NPC sell / fence / drop-on-ground removed by `item_id` (any row) and sell-offers counted all rows — unidentified
  gear could be sold, and drop + pickup would launder it.
- Equip without `inventory_item_id` picked the largest row — could refuse while an identified copy exists.

### DB Changes
- character-attributes: `character_satiety.kind VARCHAR(10) NOT NULL DEFAULT 'food'`, unique → `(character_id, kind)`.
- inventory: `items.is_drink BOOLEAN NOT NULL DEFAULT 0`.

### Risks
- Old rows: all existing satiety rows become `kind='food'` (default) — no behaviour change.
- Downgrade of 011 deletes drink rows without reverting their modifiers (documented; expire first).

---

## 3. Architecture Decision (filled by Architect — in English)

### API Contracts

#### `POST /attributes/internal/{id}/satiety` (internal)
Request gains optional `kind: 'food' | 'drink'` (default `food`, else 422). 409 detail per kind:
«Вы уже наелись» / «Вы уже напились». Response `satiety.kind`.

#### `GET /attributes/{id}/rest-status`
Adds `drink: SatietyInfo | null`; `satiety` stays the food slot; `SatietyInfo.kind`; `regen_percent_per_hour`
= base × (1 + food bonus + drink bonus) × sleep × (1 + shrine).

#### `POST /inventory/internal/characters/{cid}/items` (internal)
Optional `as_loot: bool = false`. With `true`, rare+ gear (`crud.loot_arrives_unidentified`) is stored with
`is_identified = false`. The admin route ignores it.

#### `DELETE /inventory/{cid}/items/{item_id}?quantity=N&identified_only=true`
Optional; only identified rows are removed; only unidentified ones held → 400 Russian message.

#### Items
`is_drink: bool` on ItemBase (create/update/read); only valid with `is_food`.

### Stacking rule (food + drink)
Additive: stat modifiers of both slots are applied; regen bonuses are summed while both run.
Drink bonus table = half the food one (`SATIETY_DRINK_REGEN_BONUS_BY_RARITY`).

### Security Considerations
- `as_loot` and `kind` only on internal routes (`X-Internal-Token`); admin grant route ignores `as_loot`.
- `kind` whitelisted by a validator; `identified_only` is a bool query param.
- No new admin permissions (item editor reuses `items:create/update`).

### Frontend Components
- `RestStatusPanel` — `SatietyCard` per slot («Сытость», «Напиток»).
- `ItemForm` — «Напиток» checkbox under «Еда»; `DRINK_HINT`.
- `UnidentifiedBadge` (new) — auction card, detail, my listings, storage.
- Labels «Выпить» / «Напиток»; drop-on-ground hidden and trade selector filtered for unidentified rows.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Drink slot in attributes (model, migration 011, regen, rest-status, satiety endpoint) | Backend Developer | DONE | character-attributes-service | — | food + drink coexist, bonuses add up |
| 2 | `items.is_drink` (migration 041), eat-food kind, admin validation | Backend Developer | DONE | inventory-service | #1 | drink fills drink slot |
| 3 | `as_loot` grant + stacking + trade/sell/drop/equip gaps | Backend Developer | DONE | inventory-service, locations-service | — | rare+ loot gear unidentified, no laundering |
| 4 | Loot callers set the flag | Backend Developer | DONE | battle-service, dungeon-service | #3 | mob + dungeon loot sent as loot; merchant goods not |
| 5 | Frontend: rest panel, admin form, labels, auction badge, trade filter | Frontend Developer | DONE | see section 3 | #1, #2 | tsc + build pass |
| 6 | Tests | QA Test | DONE | `test_satiety_drink.py`, `test_feat272_drinks_and_loot.py`, `test_feat272_dungeon_loot.py`, `test_feat272_unidentified_sell.py`, `test_pve_rewards.py` | #1–#4 | pytest pass |
| 7 | Review | Reviewer | DONE | all | #1–#6 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

**2026-12-31 — PASS.** Checked: `as_loot` only on the internal grant (admin route ignores it), rare+ gear only (`loot_arrives_unidentified`), stacking by identification state; `identified_only=true` on locations sell / fence / drop, 400 with a Russian message when only unidentified rows exist; dungeon merchant rows (`Торговец: …`) are granted identified, handouts split by origin. Migrations: 011 (`011_satiety_drink_slot`, 22 chars, down 010, no FK on character_id) and 041 (`041_item_is_drink`, down 040) — single heads, applied locally. Pydantic v1 validators. Frontend: TS, Tailwind, no React.FC, errors shown via toast. Checks: tsc + build pass; py_compile OK in 6 containers; pytest new/changed files — attributes 81 passed (2 skipped), inventory 167, battle 13, dungeon 7 (`--asyncio-mode=auto`, as CI), locations 384. Live: drink «Выпить» → plaque «Напиток», rate 5 → 6.3 %/ч; `is_drink` without `is_food` → 422; zero console errors. Test item and its satiety row removed afterwards.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-31 — Backend Dev: фича создана по решениям владельца от 31.12, разобран путь сытости и все источники добычи
[LOG] 2026-12-31 — Backend Dev: слот напитка в character-attributes-service (миграция 011_satiety_drink_slot), items.is_drink в inventory-service (миграция 041_item_is_drink)
[LOG] 2026-12-31 — Backend Dev: as_loot во внутренней выдаче; флаг ставят battle-service (лут мобов) и dungeon-service (общий инвентарь, кроме покупок у торговца)
[LOG] 2026-12-31 — Backend Dev: закрыты дыры опознания: стопки, обмен, продажа торговцу/скупщику, бросок на землю, экипировка по item_id
[LOG] 2026-12-31 — Frontend Dev: две плашки сытости, «Напиток» в редакторе, «Выпить», метка «Не опознан» на аукционе, фильтр обмена
[LOG] 2026-12-31 — QA: тесты написаны; attributes 1097, inventory 2798, battle 2517, dungeon 958, locations 7829 — все проходят
[LOG] 2026-12-31 — Backend Dev: обнаружен баг (обмен теряет заточку/камни/прочность), добавлен в ISSUES.md
[LOG] 2026-12-31 — Backend Dev: миграции применены на локальной БД, откат/накат 011 и 041 проверен; на прод ничего не писалось
[LOG] 2026-12-31 — Reviewer: ревью пройдено (PASS), проверки и живая проверка напитка на локалке; тестовый предмет удалён
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Напитки получили свой слот сытости (24 ч, бонусы складываются с едой), редактор предметов умеет помечать напиток.
- Снаряжение «редкая+» из добычи мобов и подземелий приходит неопознанным; закрыты способы обойти опознание.

### Что изменилось от первоначального плана
- Правило неопознанности ограничено снаряжением (см. вопросы в разделе 1).

### Оставшиеся риски / follow-up задачи
- Напитки на проде (сакэ, ячменный чай, сливовое вино Шинзо) нужно перепометить флагом «Напиток».
- Обмен по-прежнему теряет заточку/камни/прочность (передаёт предметы по item_id) — старое поведение, не трогалось.
