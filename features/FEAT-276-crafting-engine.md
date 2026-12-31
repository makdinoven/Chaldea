# FEAT-276: Движок крафта под этап «ресурсы и рецепты»

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-31 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Правки движка, без которых нельзя залить черновики ресурсов и рецептов расходников
(спека: `chaldea_demo_quests/crafting/engine_changes.md`, контекст — `crafting/engine.md`).

### Бизнес-правила (решения владельца)
1. Ранг 4 «Грандмастер» у всех 6 профессий: порог 6000 опыта, шанс двойной переработки 25 %,
   остальные бонусы — по шаблону существующих рангов. Через миграцию inventory.
2. Узлы сбора с порогом: новая необязательная колонка — нужный ранг НАВЫКА СБОРА (не ранг профессии).
   Проверка при старте сбора (400 с русским сообщением), поле в админке узлов,
   игрок видит плашку «с навыка N» и заблокированную кнопку.
3. Пороги навыков сбора 0/10/25/50/100 → 0/25/75/150/300. Опыт персонажей сохраняется,
   пересчитываются только ранги.
4. Баг ISSUES.md: базовый рецепт нельзя вернуть в «по предмету» — исправить, тест, убрать из ISSUES.
5. Цена предмета-рецепта: необязательные поля при создании рецепта.
6. Документация: ранг 4, узлы с порогом, плащи — у Мистика.

### Edge Cases
- inventory-service недоступен, а у узла есть порог → отказ (fail-closed), узлы без порога как раньше.
- Персонажи с опытом ≥ нового порога сохраняют ранг; с опытом ниже — ранг понижается.

---

## 2–3. Analysis / Architecture (Backend + Frontend Developer — in English)

**inventory-service**
- Migration `042_grandmaster_rank`: rank 4 «Грандмастер» (6000 XP, «Вершина мастерства профессии») for every profession, idempotent; rank 3 seed description «Высший ранг профессии» → «Старший ранг профессии» (only if untouched); characters at rank 3 with ≥ 6000 XP promoted at once.
- Perks: `REFINE_DOUBLE_CHANCE_BY_RANK[4] = 0.25`; `GEM_PRESERVATION_CHANCES[4] = 90` (pattern 10/40/70 → 90) + `crud.gem_preservation_pct()` that uses the top row for ranks above the table (before, rank 4 silently fell back to 10 % via `.get(rank, 10)`).
- Migration `043_gather_rank_thresholds`: gathering_skill_ranks.required_experience 0/10/25/50/100 → 0/25/75/150/300; `character_gathering_skills.current_rank` recomputed from kept cumulative `experience` (XP untouched). Downgrade restores and recomputes.
- `update_recipe` fix: null applied for nullable fields (`RECIPE_NULLABLE_FIELDS`), ignored for NOT NULL ones; recipe item synced from the final `auto_learn_rank` state. `recipe_item_price` (optional, ≥ 0) in `RecipeCreate` / `RecipeUpdate`, returned in admin recipe responses.

**locations-service**
- Migration `097_gather_node_skill_rank`: `gathering_nodes.required_skill_rank INT NULL` (gathering-skill rank, not profession rank; NULL/1 = no gate).
- Schemas: create/update validate 1..5; admin + client read shapes expose it.
- `start_gathering` → `_ensure_gathering_skill_rank` after enabled/depleted checks: rank below → 400 «Нужен навык «X» не ниже ранга N (у вас ранг M)»; lookup failure → 503 (fail-closed, separate `_fetch_gathering_skill_rank`; the bonuses lookup still degrades to zeros). Ungated nodes skip the lookup.

**frontend**
- `SkillRankSelect.tsx` (new) in admin node create form and `NodeRow` (view + edit).
- `GatheringSection` loads gathering skills only when a gated node is present, reloads after a finished gather; `GatheringNodeCard` shows «с навыка N» plaque (red + lock when below rank), disables «Собрать» with the reason.
- `RecipesAdminPage`: «Цена предмета-рецепта» field (only when auto-learn is empty). Rank 4 needs no UI change (ranks are data-driven; recipe rank inputs have no max).

**Not changed (documented):** mob loot `PUT …/loot` and dungeon room `PUT` replace the whole table / `room_config` — GET first, then send everything (docs/services/character-service.md, dungeon-service.md).

---

## 4. Tasks

- [x] inventory: ranks, perks, thresholds, update_recipe fix, recipe item price + tests
- [x] locations: gated nodes + tests
- [x] frontend: admin field, player plaque/lock, recipe price field
- [x] docs: guides (professions-and-crafting, gathering), services (inventory, locations, character, dungeon), ISSUES.md

---

## 5. Review Log

**Review 2026-12-31 (Reviewer) — PASS after in-review fixes**
- BLOCKER fixed: `_fetch_gathering_skill_rank` called the public `GET /inventory/characters/{id}/gathering-skills`, which requires a player JWT → 401 from locations-service → every gated node answered 503. Unit tests mocked httpx and hid it. Added internal twin `GET /inventory/internal/characters/{id}/gathering-skills` (`verify_internal_token`); both locations lookups (`_fetch_gathering_skill_rank`, `_fetch_rank_bonuses_for_category`) now call it with `X-Internal-Token`. Side effect: gathering rank bonuses (speed/stamina/double), silently zero since the public route got auth, now apply.
- Fixed: 10 locations tests still pinned alembic head `096_quest_ending_wanted` → `097_gather_node_skill_rank`.
- Tests added: inventory `TestGatheringSkillsReadInternal` (200 with token, 401 without / wrong); locations `test_calls_internal_route_with_token`, `test_unauthorized_is_none`.

---

## 6. Logging (in Russian)

[LOG] 2026-12-31 12:00 — Backend Dev: фича заведена, изучена спека engine_changes.md и код inventory/locations.
[LOG] 2026-12-31 13:00 — Backend Dev: inventory — миграции 042 (ранг 4 «Грандмастер», 6000) и 043 (пороги сбора 0/25/75/150/300), перки ранга 4 (дубль 25 %, сохранение камня 90 %), исправлен update_recipe, добавлена цена предмета-рецепта.
[LOG] 2026-12-31 13:30 — Backend Dev: locations — миграция 097, порог ранга навыка сбора на узле, проверка при старте (400 / 503 fail-closed).
[LOG] 2026-12-31 14:00 — Frontend Dev: поле порога в админке узлов, плашка «с навыка N» и блокировка кнопки у игрока, поле цены в админке рецептов; tsc и build прошли.
[LOG] 2026-12-31 14:10 — Backend Dev: баг ISSUES.md (базовый рецепт нельзя вернуть в «по предмету») исправлен и удалён из ISSUES.md; обнаружен обратный баг (рецепт нельзя сделать базовым, пока его предмет у игроков — 500), добавлен в ISSUES.md.
[LOG] 2026-12-31 14:30 — Backend Dev: живая проверка на локалке — профессии отдают ранг 4, навыки сбора — новый порог 25, рецепт переведён из базового в «по предмету» с ценой 150, узел с порогом 4 показан игроку красной плашкой с замком и неактивной кнопкой; тестовые данные убраны.
[LOG] 2026-12-31 16:00 — Reviewer: найден блокер — проверка ранга ходила в публичный эндпоинт с JWT и получала 401 (узлы с порогом всегда 503, бонусы ранга сбора молча были нулями); добавлен внутренний эндпоинт, вызовы переведены, тесты добавлены; поправлены 10 тестов с закреплённой головой миграций. Живая проверка пройдена, тестовые данные убраны.

---

## 7. Completion Summary (in Russian)

**Заметное игрокам:**
- Пороги навыков сбора выросли: 0/25/75/150/300. Опыт сохранён, но ранги пересчитаны — у кого опыта меньше нового порога, ранг понизился (на локалке: персонаж с 10 опыта горного дела упал со 2-го на 1-й, с 35 опыта — с 3-го на 2-й, с 20 опыта травничества — со 2-го на 1-й). Бонусы дубля/скорости/экономии ниже до следующего повышения. На проде затронет всех, кто уже собирал.
- У профессий появился 4-й ранг «Грандмастер» (6000 опыта); описание 3-го ранга сменилось на «Старший ранг профессии».
- Узлы с порогом показывают плашку «с навыка N»; ниже ранга — красная плашка с замком и неактивная кнопка.

**Цена предмета-рецепта:** сделана кодом — необязательное поле `recipe_item_price` при создании и правке рецепта (и в админке). Редкость предмета-рецепта по-прежнему common (FEAT-164) — при необходимости `PUT /inventory/items/{id}`.
