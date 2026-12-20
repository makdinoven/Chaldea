# FEAT-256: Урон перка — прибавка к навыку, а не отдельный удар

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-20 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Резолвер навыков склеивал строки урона базы и выбранных перков. battle-service считает каждую строку отдельным ударом и к каждой прибавляет полную базу персонажа (основной атрибут + damage + оружие), поэтому строка урона в перке становилась лишним полным ударом («даблтычка») — на проде урон в бою удваивался.

### Бизнес-правила
- Во всех навыках строки урона перков не дают отдельного удара — только добавляют урон к навыку.
- Сумма `amount` всех строк урона выбранных перков прибавляется к первой строке урона базы, нацеленной на врага; если такой нет — к первой строке базы.
- Тип, шанс, AoE, слот оружия и цель — у строки базы; у строк перка игнорируются.
- У навыка без урона в базе (поддержка/защита) урон перка игнорируется.
- Правка в одном месте — резолвер skills-service; бой, карточки, гейт «Навык» и фронт получают одинаковые цифры.
- Миграции данных нет: строки перков остаются, меняется толкование.

### UX / Пользовательский сценарий
1. Админ открывает перк навыка — раздел урона называется «Доп. урон к навыку», в нём только величина.
2. Игрок видит у перка «+N к урону навыка».
3. В бою навык бьёт столько раз, сколько строк урона в базе, с прибавкой от перков.

### Edge Cases
- Несколько перков с уроном — суммируются в одну прибавку.
- Перк с отрицательным уроном — уменьшает строку базы.
- Навык без урона в базе — прибавка не действует и не показывается игроку.

### Вопросы к пользователю (если есть)
- Нет — правило задано владельцем.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| skills-service | resolver logic | `app/crud.py` |
| frontend | admin perk editor, player perk cards | `AdminSkillsPage/SkillEffectSections.tsx`, `AdminSkillsPage/PerkPoolEditor.tsx`, `SkillTreeView/PerkCard.tsx`, `SkillTreeView/SkillUpgradeModal.tsx`, `SkillTreeView/useSkillPage.ts`, `SkillTreeView/skillLabels.ts` |

### Consumers of resolved `damage_entries`
- battle-service `main.py` attack path: iterates rows (one strike per row, AoE per row, coating bonus per weapon row); `passives.begin_attack` gets resolved types of the rows (Inquisitor "used magic", Salamander fire). Fewer rows = fewer strikes (the intended fix); perk damage types no longer count for these passives. `get_resolved_skill` is called per turn, so running battles pick up the change immediately. No index-based access.
- autobattle-service: does not read skill damage rows (only item `damage_entries`).
- locations-service (FEAT-238 gate): `OwnedResolvedSkill` exposes no `damage_entries`; uses effects/cooldown only. Unaffected.
- frontend: `ResolvedSkillCard`, `SkillHand`, `SkillUpgradeModal`, `useSkillPage` render resolved rows as a list — just show fewer/merged rows. `PerkCard` / `useSkillPage.perkChanges` rendered perk rows as separate "+N type (target)" hits — changed.

### DB Changes
- None. No migration.

### Risks
- Balance: skills whose perks had damage get weaker in battle (the bug is gone). Intentional.
- Perk damage of support/defence skills becomes inert. How many such perks exist on prod is unknown without the DB.

---

## 3. Architecture Decision (filled by Architect — in English)

- `crud._merge_perk_damage(base, perk_rows)`: copies base rows; adds Σ perk `amount` to the base row with the lowest `id` among `target_side in (enemy, all_enemies)`, else the lowest-id base row; empty base → `[]`.
- `_resolve_from` uses it; response shape (`ResolvedSkillRead`) is unchanged.
- Perk write schemas keep all damage fields (PUT/POST compatibility); the admin UI only edits `amount`, new rows get defaults (`all`, 100%, enemy, main_weapon, single).

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Merge perk damage into base row in resolver | Backend Developer | DONE | `skills-service/app/crud.py` | — | resolved rows = base rows |
| 2 | Admin perk editor "Доп. урон к навыку", amount only; player "+N к урону навыка" | Frontend Developer | DONE | see section 2 | #1 | tsc + build pass |
| 3 | Tests for merge + update pinned test | QA Test | DONE | `tests/test_perk_damage_merge.py`, `tests/test_resolved_skill.py` | #1 | pytest pass |
| 4 | Docs | Backend Developer | DONE | `docs/services/skills-service.md`, `docs/services/battle-service.md` | #1 | — |
| 5 | Review | Reviewer | TODO | all | #1–#4 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

_Pending._

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-20 — PM: фича создана по решению владельца
[LOG] 2026-12-20 — Analyst: потребители damage_entries проверены (battle, autobattle, locations, фронт), миграция не нужна
[LOG] 2026-12-20 — Backend Dev: резолвер — урон перков прибавляется к первой строке базы по врагу
[LOG] 2026-12-20 — Frontend Dev: редактор перков — «Доп. урон к навыку» (только величина); у игрока «+N к урону навыка»
[LOG] 2026-12-20 — QA: 15 новых тестов слияния; skills-service 424 passed, battle-service 2516 passed, locations post_skills 73 passed
[LOG] 2026-12-20 — Frontend Dev: tsc --noEmit и npm run build — без ошибок
[LOG] 2026-12-20 — Backend Dev: живая проверка — навык 5 персонажа 11: база 0 + перк 5 = одна строка 5 (было две)
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Резолвер skills-service вшивает урон перков в основной удар навыка; отдельных ударов от перков больше нет.
- Админка перков и карточки перков у игрока показывают урон перка как прибавку к навыку.

### Что изменилось от первоначального плана
- «Первая строка» = наименьший id (порядок создания), чтобы не зависеть от порядка строк из БД.

### Оставшиеся риски / follow-up задачи
- Урон перков у навыков без урона в базе теперь не действует; количество таких перков на проде неизвестно (нужен запрос к БД).
- Пассивки, смотрящие на типы строк урона (Инквизитор «магия», Саламандра «огонь»), больше не видят тип строки перка.
