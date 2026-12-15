# FEAT-235: Отображение стай мобов на странице локации

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-15 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
На странице локации мобы, размещённые «стаями», показываются отдельной карточкой стаи. Владелец хочет две правки отображения:
1. Стая из одного моба должна выглядеть как обычный одиночный моб.
2. Если у стаи нет своей картинки — вместо пустой заглушки показывать коллаж из аватарок её участников.

### Бизнес-правила
- Стая, в которой всего один моб (сумма `count` = 1), рисуется как обычная карточка моба: имя, тир, уровень, аватар, HP. Без слова «Стая» и без состава.
- Нападение на такую «одиночку» по-прежнему идёт через путь нападения на стаю (бои и респавн стаи не ломаются), поведение кнопок (в бою, группой/соло, боевой пост) — как сейчас у стаи.
- Стая без своей картинки: коллаж — одна большая картинка слева, до двух маленьких справа друг над другом.
- Порядок в коллаже: сначала разные шаблоны, от сильного к слабому (босс > элита > обычный, потом по уровню по убыванию), затем повторы шаблонов с количеством > 1, если разных меньше трёх.
- Участники без аватарки пропускаются; если аватарок нет ни у кого — остаётся прежняя заглушка.
- Если у стаи есть своя картинка — показываем её, как раньше.
- Коллаж занимает ровно тот же блок, что и картинка стаи; адаптивно с 360px.

### UX / Пользовательский сценарий
1. Игрок открывает страницу локации.
2. В блоке «Противники» стая из одного моба выглядит как обычный моб; стаи без картинки показывают коллаж из своих мобов.
3. Нападение работает как прежде.

### Edge Cases
- Один шаблон ×3 с аватаркой → большая + две маленькие одной и той же картинки.
- Два шаблона по одному → большая + одна маленькая на всю высоту.
- Один шаблон ×1 в стае из нескольких (не бывает — это «одиночка»).
- Ни у кого нет аватарки → заглушка ⚔.

### Вопросы к пользователю (если есть)
- нет

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| frontend | component | `src/components/pages/LocationPage/EnemiesSection.tsx` |

### Existing Patterns
- Packs come from `GET /characters/mob-packs/by_location` (`crud.get_packs_at_location`); members are aggregated per template and already carry `avatar` (character avatar, fallback template avatar), `tier`, `level`, `count`, summed HP.
- `EnemiesSection.tsx` is the only player-facing place that renders a pack image (`LocationPage.tsx` only uses packs for combat-gate targets; the rest is admin `AdminMobPacks`). No pack details modal exists.

### Cross-Service Dependencies
None changed. No backend changes.

### DB Changes
None.

### Risks
- Pack of one must keep using `createPackBattle` / `createPartyPackBattle` and the `lead_character_id` gate key — kept.

---

## 3. Architecture Decision (filled by Architect — in English)

Frontend-only (small task, designed by the Frontend Dev directly).

### Frontend Components
- `EnemiesSection.tsx`:
  - `renderSingleCard(...)` — the former inline mob card extracted into a renderer that takes data + an `onAttack` handler; used by standalone mobs and by packs whose total `count` is 1 (handler = `handleAttackPack`, gate = `pack.lead_character_id`, in-battle = `pack.status`). Name/tier/level/HP come from the single member; avatar = member avatar, falling back to the pack's own avatar.
  - `packCollageAvatars(pack)` — distinct templates with avatars sorted by tier rank (boss 3 > elite 2 > normal 1) then level desc, up to 3; then repeats (count − 1 per template) fill the free slots.
  - `PackCollage` — inside the existing `h-[72px] w-full` box: `flex gap-0.5`, big tile `flex-[2]`, right column `flex-1 flex-col gap-0.5` with 1–2 tiles; all `object-cover`. The parent box (`rounded-[10px] overflow-hidden bg-black/40`) clips the corners, so the layout and size are unchanged. A single image fills the whole box.
  - Toast for an in-battle pack of one reads «Этот монстр уже в бою».

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Pack of one as a single mob card; collage for packs without own avatar | Frontend Developer | DONE | `EnemiesSection.tsx` | — | tsc + build pass; live check at desktop and 360px |
| 2 | Review | Reviewer | DONE | all | #1 | Checklist passed |

No QA task: no backend code changed.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-15 — **PASS**

**Scope:** `services/frontend/app-chaldea/src/components/pages/LocationPage/EnemiesSection.tsx` (frontend only, no backend/API change; no QA task required).

**Code review**
- Pack of one: rendered by `renderSingleCard` only when `sum(count) === 1` (and one member row); attack handler is `handleAttackPack(pack, group)` -> `createPackBattle` / `createPartyPackBattle` with `active_pack_id`; gate key `pack.lead_character_id`; in-battle from `pack.status`. Name/tier/level/HP from the single member, avatar = member avatar, else pack avatar. Toast wording «Этот монстр уже в бою» for a pack of one. Matches requirement 1.
- Collage: `packCollageAvatars` sorts by tier rank (boss 3 > elite 2 > normal 1) then level desc, skips members without avatar, takes up to 3 distinct templates, then fills free slots with repeats (count − 1 per template, strongest first). No avatars -> old ⚔ placeholder; own pack avatar wins. Matches requirement 2.
- Standalone mob card: markup moved into `renderSingleCard` unchanged (same classes, same HP null handling via `hasHp`). Multi-mob pack card unchanged except the collage branch.
- Edge cases: `hp` null -> no bar (`packHp` returns null when no member has both values); empty members cannot reach the client (backend skips packs without living members); `pack.members.length === 1` guard is redundant but harmless. Note: `count` is the number of LIVING members, so a multi-mob pack reduced to one survivor would also render as a single mob — consistent with the brief ("всего один моб").
- CLAUDE.md: Tailwind only, no SCSS touched, TSX, no `React.FC`, design tokens (`rounded-card`, `site-red`, `stat-bar`) reused, no `any`, errors shown via toast in Russian.

**Automated checks** (inside `frontend` container)
- `npx tsc --noEmit` — exit 0, no errors.
- `npm run build` — built OK (only the usual chunk-size warning).

**Live verification** (Chrome, http://localhost, location 197, character 763, local DB only)
- Created local test packs via admin API: «REVIEW235 одиночка» (Бакэзори ×1) and «REVIEW235 стая» (Иттан-момэн ×2); added local combat gates for their lead mobs.
- Pack of one renders as a plain mob card (name, LVL 1, «Обычный», avatar, HP bar), no «Стая», no roster. «Напасть» -> «Группой/Соло» (party) -> «Соло» -> `POST /battles/pack-attack` 201, battle 422 opened; gate consumed. Won via autobattle; afterwards `active_mob_packs.status = dead`, member dead, pack gone from the location list.
- Multi-mob pack regression: collage shown (one big + one small tile, repeat of the same template); attack -> battle 423, won; pack `dead`.
- In-battle state: a pack of one forced to `in_battle` in the local DB shows the «В БОЮ» badge and a disabled «Напасть» (with a gate).
- Standalone mob «Дикий Волк» and the no-avatar pack «[ТЕСТ] Логово» (⚔ placeholder) unchanged.
- 360px (iframe): image box 214×72 for all cards, no horizontal overflow.
- Console: zero errors after reload.
- Cleanup: test pack templates 7/8 and all their instances + mob characters deleted via admin API, test gates removed, admin's current character restored to 761.

**Pre-existing issue found (not a blocker, added to `docs/ISSUES.md`, LOW):** mobs/packs never get `status = in_battle` while a battle is running (battle-service only reports `dead`), so the «В бою» badge never appears live; double attacks are still refused server-side by the active-battle check.

**Fixes by reviewer:** none to the code.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-15 — Frontend Dev: фича создана, изучил EnemiesSection.tsx и get_packs_at_location — бэкенд менять не нужно
[LOG] 2026-12-15 — Frontend Dev: карточка одиночного моба вынесена в renderSingleCard; стая из одного моба рисуется ею, нападение идёт через путь стаи
[LOG] 2026-12-15 — Frontend Dev: добавлен коллаж аватарок для стай без своей картинки
[LOG] 2026-12-15 — Frontend Dev: tsc --noEmit и npm run build в контейнере frontend — OK
[LOG] 2026-12-15 — Frontend Dev: живая проверка на localhost (локация 197): тестовые стаи созданы через админ-API, проверены на десктопе и 360px, затем удалены
[LOG] 2026-12-15 — Frontend Dev: задача #1 завершена, статус REVIEW
[LOG] 2026-12-15 — Reviewer: tsc --noEmit и npm run build в контейнере frontend — OK
[LOG] 2026-12-15 — Reviewer: живая проверка на локации 197: стая из одного моба атакована (бой 422), выиграна, стая стала dead; стая из двух — коллаж и бой 423 тоже OK; 360px и консоль без ошибок; тестовые стаи и посты удалены
[LOG] 2026-12-15 — Reviewer: обнаружен баг (статус «в бою» у мобов и стай не выставляется), добавлен в ISSUES.md
[LOG] 2026-12-15 — Reviewer: ревью PASS, статус DONE
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- `EnemiesSection.tsx`: стая, в которой всего один моб, теперь выглядит как обычный моб (имя, тир, уровень, аватар, HP, без «Стая» и состава). Нападение, проверка боевого поста, «В бою», «Группой/Соло» — через путь стаи, как раньше.
- Стая без своей картинки показывает коллаж: большая аватарка слева и до двух маленьких справа. Порядок — босс > элита > обычный, затем по уровню; повторы, если разных шаблонов меньше трёх. Без аватарок — прежняя заглушка; своя картинка стаи — без изменений.
- Размер блока картинки не меняется (проверено: 140×72 на десктопе, 212×72 на 360px, горизонтальной прокрутки нет).
- Других мест для игроков, где показывается картинка стаи, нет (модалки деталей стаи нет; админку не трогали).

### Проверки
- `npx tsc --noEmit` — OK; `npm run build` — OK (в контейнере frontend).
- Живая проверка в Chrome на localhost, локация 197: одиночка (Ришадиум), смешанная (босс + элита + обычный ×2 → босс большой), двое (большая + одна маленькая), тройка одного шаблона (повторы), стая без аватарок (заглушка). Ошибок в консоли нет. Тестовые стаи после проверки удалены.

### Что изменилось от первоначального плана
- Ничего. Аватар одиночки берётся от моба, а если у моба его нет — от стаи.

### Оставшиеся риски / follow-up задачи
- Ревьюер нажал «Напасть» у одиночки вживую (с боевым постом): бой начался и после победы стая исчезла с локации.
- Метка «В бою» у мобов и стай вживую не появляется — старая проблема бэкенда, записана в ISSUES.md (LOW).
