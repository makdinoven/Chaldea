# FEAT-279: Меню рецептов во вкладке «Ремесло»

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2027-01-01 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
На проде у Алхимика и Повара сотни рецептов, а вкладка «Крафт» показывала их одной сеткой карточек с поиском.
Нужно нормальное меню: категории, строки по предметам, колонки по качеству, фильтры, избранное.

### Бизнес-правила (решения владельца, окончательные)
1. Категории — по типу/подтипу результата: Алхимик — зелья здоровья/маны/энергии/выносливости, смешанные, баффы,
   тоники, яды, склянки, пояса, эссенции; Повар — блюда/напитки/переработка (блюда дальше по стране → краю);
   Кузнец — виды оружия, веса брони, шлемы, точильные камни, ремкомплекты; остальные в том же духе.
   Сверху «Все» и «Избранное», неизвестное — в «Прочее». Десктоп — список слева, мобильный — полоса чипов.
2. Одна строка = один базовый предмет, колонки слева направо: обычное → тонкой → мастерской → безупречной.
   Неизученное качество — пустая ячейка, колонки не сдвигаются. Порядок строк — по силе (малое → … → великое или уровень).
   Переключателя качества внутри карточки НЕТ: каждая ячейка — своя карточка в цвете редкости.
3. Мобильный (360px+): компактные квадраты (иконка, рамка редкости, «×N»), по тапу — полная карточка с «Создать».
4. Фильтры: «Можно создать сейчас» (хватает материалов), «×N» на каждой карточке; фильтр качества;
   сортировка по силе / названию / качеству; поиск и по материалам.
5. Избранное — звезда на карточке; в localStorage на персонажа, без бэкенда.
6. Неизученные рецепты не показываются вообще.
7. Страна → край для Повара: если в данных связи нет — доложить вариант, а не хардкодить сотни id.

### Edge Cases
- Две записи с одинаковым базовым именем и качеством не затирают друг друга — вторая уходит в свою строку.
- Легендарные блюда с уникальным именем не связываются с базой — своя строка.
- Рецепт изучен, но ранг профессии ниже нужного — ×0 и подпись «Нужен ранг профессии N».

---

## 2–3. Analysis / Architecture (Frontend Developer — in English)

**Data.** `GET /inventory/crafting/{cid}/recipes` returns learned recipes only (the join on `character_recipes`),
so rule 6 holds by construction. `result_item` carries only `id, name, image, item_type, item_rarity`; the endpoint
has no `response_model` (dicts from `crud._build_recipe_out`). Prod data studied read-only: public
`/inventory/items` (693 consumables, 1347 other items) and the stage-A plan
`chaldea_demo_quests/crafting/apply/plan.json` (the 691 prod recipes: Алхимик 210, Повар 481).

**Grouping heuristic (`CraftTab/recipeMenu.ts`).** Quality = result rarity (common → 0, rare → 1, epic → 2,
legendary/mythical/divine/demonic → 3). Base key = result name minus `тонкой|мастерской|безупречной работы`
(anywhere, they sit before the size: «Зелье здоровья тонкой работы (малое)») and minus a trailing
`(особ…)` / `(праздничн…)`, normalised (lower case, ё → е), prefixed with the category. A second recipe for an
occupied (key, quality) opens a new row. Legendary food (23 dishes) and the new rare/epic dishes are separate
dishes in the content plan (no shared base, no data link), so they get their own rows by design.
Checked on the 691 prod recipes: 381 rows, 206 with ≥ 2 qualities, no false merges; the 129 single-cell rows with no
common are the rare-only mixed potions (equilibrium / vigour / clarity) and the standalone dishes.
Row order «по силе»: lowest `item_level` in the row (when sent), then the size word of the base
(мал/прост 1, сред 2, крепк 3, силь 4, больш 5, велик/отборн 6), then the name.

**Categories.** From the result item: consumable → food / drink / poison (`weapon_coating`) / cleanse /
potion by the restored resource (≥ 2 = mixed) / «Тоник…» / «Склянка…» / else buffs; weapon → the 8 weapon
categories of `WEAPON_SUBCLASS_GROUPS`; body → by armour weight; head → helmets; cloak/belt/ring/necklace/bracelet;
resource → whetstones / repair kits / essences / «Переработка»; gem, rune, scroll, gathering_tool, furniture;
anything else → «Прочее». Only non-empty categories are listed.

**Hint fields (backend, done after FEAT-277 finished).** `crud.RECIPE_RESULT_MENU_FIELDS` — `item_level, is_food,
is_drink, consumable_action, weapon_subclass, armor_subclass, resource_subcategory, health/mana/energy/stamina_recovery,
origin_region_id` — are added to `result_item` in `crud._build_recipe_out` (all null in the «???» fallback). The endpoint
has no response_model, so no schema change. On the frontend they are typed optional: the classifier uses them and falls
back to name rules only for an older response (fallback vs real flags on the 691 prod recipes: 0 mismatches).

**«Край происхождения» (owner-approved).** Migration `045_item_origin_region`: `items.origin_region_id INT NULL`, no FK
(`Regions` belongs to locations-service and is absent from the inventory test schema; a dangling id shows as «Общие»).
`ItemBase.origin_region_id` + validator in `ItemCreate` (> 0; partial PUT keeps it, explicit null clears it). The head
assertions in `test_feat276_crafting_engine.py`, `test_item_read_text.py`, `test_migrations_024_025.py` moved to 045.
locations-service: `GET /locations/regions/lookup` now also returns `country_id` (additive, `RegionLookup.country_id`
optional). Admin item editor: `OriginRegionSelect` («Край происхождения», regions grouped by country in `<optgroup>`s,
next to «Тираж»; `buildItemPayload` normalises it to a positive id or null). Recipe menu: `food` / `drink` sections are
grouped country → region (country from the region lookup), regional groups by country then region, «Общие» (no region /
unknown id) last; the chosen sort applies inside each region. The lookups load once (`hooks/useRegionDirectory.ts`) and
only when some result has a region; a failed load shows a red note and the dishes stay ungrouped.

**Prod fill (prepared, NOT applied):** `chaldea_demo_quests/crafting/apply/origin_region_plan.json` — 535 items:
479 food/drinks (every food/drink in 1225–1909 covered) + 56 regional local products (resources_draft §2).
Sources: cook recipes' `region` in `crafting/apply/plan.json`, cross-checked against the «(край)» names in
`consumables/apply/idmap.md` (0 disagreements), `resources_draft.md` §2 by id / exact prod name; 1346 «Кружка воды из
цистерны» → Витэланд (catalogue_draft §2.5, the warden's ration), 1360 «Сырец» → Чонрок (same as the other aquavitas
1358/1359 in the plan). Region ids from prod `GET /locations/regions/lookup` (the drafts' «Сенкчури» is «Сэнкчури» on
prod — aliased). Country-wide items stay null and show under «Общие»: the shared dishes 44–47 and the basic kitchen
products of resources_draft §1 (sold per country, not per region). Alchemy is not regional. The file also lists per
region the country and the item count, the source of each id, and an (empty) problems list.
Apply after 045 is live: per item GET → PUT with only `origin_region_id` changed, or one `UPDATE items SET
origin_region_id = R WHERE id IN (…)` per region.

**Frontend.**
- `RecipeList.tsx` (rewritten): categories sidebar (`lg+`) / `FilterChips` strip, toolbar (search incl. ingredient
  names, «Можно создать сейчас», sort chips, quality chips), sections per category in «Все»/«Избранное», column header,
  rows of 4 fixed cells, «Показать ещё» by 40 rows. Full cards vs squares is decided by the measured list width
  (`ResizeObserver`, ≥ 600px → full cards), not the viewport: the panel sits next to the 392px workshop column.
- `RecipeCard.tsx` (reworked): rarity-coloured frame/border/name, quality label, star, `Создать ×N`, «Нужен ранг профессии N».
- New: `RecipeSquare.tsx` (compact cell), `RecipeDetailModal.tsx` (ModalShell with the full card),
  `RarityIconFrame.tsx`, `useRecipeFavorites.ts` (localStorage `chaldea:craft-favorites:{characterId}`), `recipeMenu.ts`.
- `CraftTab.tsx`: passes `characterId` and `current_rank`. `types/professions.ts`: optional hint fields.

---

## 4. Tasks

| # | Description | Agent | Status | Files |
|---|-------------|-------|--------|-------|
| 1 | Recipe menu UI + grouping/categories | Frontend Developer | DONE | `ProfilePage/CraftTab/*`, `types/professions.ts` |
| 2 | Hint fields + `origin_region_id` (migration 045, schema, recipe output) | Backend Developer | DONE | `inventory-service/app/{crud,schemas,models}.py`, `alembic/versions/045_item_origin_region.py` |
| 3 | `country_id` in the regions lookup | Backend Developer | DONE | `locations-service/app/{crud,schemas}.py` |
| 4 | Tests | QA Test | DONE | `inventory-service/app/tests/test_feat279_recipe_menu.py` (+ head asserts), `locations-service/app/tests/test_feat279_regions_lookup.py` |
| 5 | Admin «Край происхождения» + cook groups in the menu | Frontend Developer | DONE | `ItemsAdminPage/{ItemForm.tsx,itemFormRules.ts,OriginRegionSelect.tsx}`, `api/adminGeo.ts`, `hooks/useRegionDirectory.ts`, `CraftTab/*` |
| 6 | Prod fill plan (not applied) | Backend Developer | DONE | `chaldea_demo_quests/crafting/apply/origin_region_plan.json` |
| 7 | Apply the fill on prod after deploy | PM | TODO | — |
| 8 | Review | Reviewer | TODO | all |

---

## 5. Review Log

Independent review (Reviewer, 2027-01-01) — **PASS**, no fixes needed.
- Rows / categories (`recipeMenu.ts`): quality = rarity tier (legendary+ one column), base key strips the quality words
  and `(особ…)/(праздничн…)`, a second recipe for an occupied cell opens a new row (no overwrite), row order level →
  size word → name; categories from the hint fields with a name fallback; «Прочее» for the unknown.
- `origin_region_id`: validator > 0 (live: 0 → 422), partial PUT without the key keeps it, explicit null clears it
  (checked live); no FK by design (documented); migration 045 idempotent and reversible.
- `GET /locations/regions/lookup` + `country_id` is additive (optional field); the other consumer (dungeon editor
  `pickers.tsx`) reads only id/name — unaffected. The endpoint is public, so the player menu can use it.
- Favourites: `localStorage` key `chaldea:craft-favorites:{characterId}`, re-read on character change, write failure →
  red toast (checked live: star → `[5]`, removed again).
- Mobile: 360px (iframe on the dev page) — chip strip, 4 compact squares with «×N», tap opens the full card; page width
  341px, no horizontal overflow. Desktop — sidebar + 4 quality columns.
- Admin «Край происхождения»: regions grouped by country in `<optgroup>`s (6 countries, 27 regions on dev), error note
  on a failed load.
- Frontend rules: TS only, Tailwind only, no `React.FC`, design-system classes, every request has a Russian error.
- `npx tsc --noEmit` clean, `npm run build` ✓. No console errors.

---

## 6. Logging

```
[LOG] 2027-01-01 — Frontend Dev: изучены данные прода (публичные предметы, план этапа A на 691 рецепт), эвристика группировки проверена на всех 691
[LOG] 2027-01-01 — Frontend Dev: меню рецептов сделано (категории, строки по качествам, фильтры, избранное, квадраты на мобильном)
[LOG] 2027-01-01 — Frontend Dev: бэкенд-поля не добавлены — crud.py/main.py/schemas.py inventory-service сейчас правит FEAT-277; план в разделе 2–3
[LOG] 2027-01-01 — Frontend Dev: tsc и build проходят; живая проверка на localhost 1568px, 820px и 360px на временном сиде (286 рецептов), сид удалён, профессия персонажа 763 возвращена
[LOG] 2027-01-01 — Backend Dev: FEAT-277 закончен — поля меню в выдаче рецептов, items.origin_region_id (миграция 045), country_id в /regions/lookup
[LOG] 2027-01-01 — QA: test_feat279_recipe_menu.py (10) и test_feat279_regions_lookup.py (2); весь inventory 2905 passed / 1 skipped
[LOG] 2027-01-01 — Frontend Dev: «Край происхождения» в админке предметов, блюда Повара по стране → краю; живая проверка (меню, сохранение края в админке)
[LOG] 2027-01-01 — Backend Dev: план заливки origin_region_plan.json — 535 предметов, 0 проблем; на прод не применялся
[LOG] 2027-01-01 — Reviewer: проверены группировка, край происхождения, lookup, избранное, 360px; tsc и build чистые; вердикт PASS
```

---

## 7. Completion Summary

_(filled by PM on close)_
