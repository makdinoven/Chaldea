# FEAT-273: Показ типа урона — оружие и карточки навыков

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
**Часть 1 — оружие.** У оружия есть тип урона (`items.primary_damage_type`), но игрок его нигде не видит:
ни в превью товара у торговца, ни в карточке предмета инвентаря, ни в подсказке ячейки, ни на аукционе,
ни в обмене. Нужно показывать «Тип урона: <название>» у оружия везде, где игрок его рассматривает.

**Часть 2 — карточки навыков.** Урон навыка должен читаться как «<сколько> <какого типа>», например
«34 режущего». Если у строки урона общий тип (`all`), тип и число берутся от оружия в слоте этой строки
(как считает бой); если тип свой (огонь, дробящий…) — показывается он и итоговое число. Без персонажа
(навык смотрят «со стороны») — как раньше: число из навыка и тип, `all` = «как у оружия».

### Бизнес-правила
- Одна карта русских названий типов урона на весь фронтенд.
- Названия: Физический, Режущий, Дробящий, Колющий, Магический, Огонь, Лёд, Вода, Электричество, Ветер,
  Святой, Проклятый. После числа — родительный: «34 режущего», «12 огненного».
- Итоговое число = база слота (атрибут класса + урон + оружие слота) + число навыка, как в
  `battle_engine.compute_damage_with_rolls`; баффы, криты и сопротивления цели не учитываются.
- В бою — атрибуты из снимка боя, оружие — из экипировки профиля (загружается один раз при открытии выбора).

### UX / Пользовательский сценарий
1. Игрок открывает топор у торговца / в инвентаре / на аукционе — под строкой типа видит «Тип урона: Режущий».
2. Наводит на ячейку оружия в инвентаре или в обмене — в подсказке «Тип урона: Режущий».
3. В кладовой дома у выбранного оружия — «тип урона: режущий».
4. Открывает навык «Удар» (тип `all`) с топором в руке — «34 режущего»; в бою на карте — то же.

### Edge Cases
- Оружие без типа — строка не показывается.
- Навык `all` с оружием без типа или без оружия — «физического», как в бою.
- Старые обозначения типов (slashing, dark…) читаются через алиасы.

### Вопросы к пользователю (если есть)
- [ ] Бой раньше называл типы по админскому списку («Колюще-пронзающий», «Лед», «Проклятие»), карточки
  навыков — «Магия», «Тёмный». Теперь везде единые названия из брифа. Оставить так?

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| inventory-service | auction + house storage payloads | `app/crud.py`, `app/schemas.py`, `app/house_storage.py` |
| locations-service | shop list payload | `app/crud.py`, `app/schemas.py`, `app/main.py` |
| frontend | item surfaces + skill cards | see section 3 |

### Which responses carried the field
| Surface | Endpoint | Before |
|---------|----------|--------|
| Shop preview | `GET /locations/npcs/{id}/shop/{row}/item` (`NpcShopItemPreview`) | yes |
| Shop list | `GET /locations/npcs/{id}/shop` (`NpcShopItemPublicRead`) | **no** — added |
| Inventory detail / cell / trade selector | `GET /inventory/{cid}/items` (`item.primary_damage_type`) | yes |
| Auction listing / storage | `AuctionItemInfo` | **no** — added |
| House storage | `GET /inventory/houses/{id}/storage` | **no** — added |

### Existing label maps
- `constants/items.ts::DAMAGE_TYPE_LABELS` (admin item form only).
- `SkillTreeView/skillLabels.ts::DAMAGE_TYPE_RU` (skill cards: «Магия», «Тёмный»).
- `AdminSkillsPage/skillConstants.ts::DAMAGE_TYPES` (admin select; battle effect lines via `battleEffects.damageLabel`).
- Battle log uses emoji icons only.

### Skill damage surfaces
- Profile skills tab — `ResolvedSkillCard` (FEAT-270 context already passed).
- Skill tree book — `useSkillPage` (FEAT-270 context, «…» without it).
- Skill tree upgrade modal — `SkillUpgradeModal` (raw «Урон N тип»).
- Battle 2D — `SkillPicker` → `SkillCardModal` → `ResolvedSkillCard` (no context).
- Battle 3D — `SkillHand` card faces (raw «+N тип урон») + `SkillCardModal`.
- `useBattleBar` / `ArenaHud` show the battle LOG (real dealt damage) — not skill cards, untouched.
- Battle state has the participant snapshot `attributes`, but no weapon effective damage / type.

---

## 3. Architecture Decision (filled by Architect — in English)

### Shared naming
`constants/items.ts::DAMAGE_TYPE_NAMES` — `{label, of}` per canonical type. `DAMAGE_TYPE_LABELS` derives from it
(admin item form unchanged), `skillLabels.DAMAGE_TYPE_RU` spreads it (aliases point to it),
`battleEffects.damageLabel` reads it first (admin list only for `all`). `weaponDamageTypeLabel(item)`.

### Skill hit text (`utils/skillDamage.ts`)
- `damageAmountText(amount, type)` → «34 режущего» / «34 как у оружия».
- `skillHitText(entry, ctx)` → with ctx: `entryDamageNow` (FEAT-270, mirrors the engine) + text;
  without: «+5 режущего», «+5 как у оружия», or «режущий урон» for a zero bonus.

### Battle context
`useCharacterDamage(characterId, classId, load, attributesOverride?)`: with the battle snapshot's attributes it
fetches only the equipment (once per mount of the chooser), merges the snapshot over the profile attributes.
`SkillPickerProps.attributes` is filled from `myData.attributes` in `useBattleBar.pickerProps`.
`useViewerClassId()` — equipment rules' class, else the account character's.

### API
Additive optional fields only (`primary_damage_type: Optional[str] = None`): shop list rows, `AuctionItemInfo`,
house storage items. No migration. No auth change (public shop window already public).

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Damage type in shop list, auction, house storage payloads | Backend Developer | DONE | locations crud/schemas/main; inventory crud/schemas/house_storage | — | fields present |
| 2 | Shared label map + «Тип урона» on item surfaces | Frontend Developer | DONE | constants/items.ts, ItemTypeLine, ItemCell, TradeItemSelector, HouseStorage, NpcShopModal, types | #1 | visible for weapons |
| 3 | Skill cards «34 режущего» everywhere | Frontend Developer | DONE | utils/skillDamage.ts, skillLabels, battleEffects, ResolvedSkillCard, useSkillPage, SkillUpgradeModal, SkillPicker, SkillHand, useBattleBar, useCharacterDamage | — | tsc + build pass |
| 4 | Tests | QA Test | DONE | test_shop_item_preview.py, test_econ_locations_flows.py, test_npc_merchants.py, test_item_full_image.py, test_house_storage.py | #1 | pytest pass |
| 5 | Review | Reviewer | DONE | all | #1–#4 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

**2026-12-31 — PASS.** Additive optional `primary_damage_type` on shop list, auction item info, house storage. `entryDamageNow` matches `battle_engine.compute_damage_with_rolls` (eff(main attr) + damage + slot weapon + entry.amount; `all` → weapon type, else physical; buffs/crits/resists out). Winter fix: `.gold-text` with a `bg-black/` class keeps its text gradient under html.theme-winter, a plain `bg-black/` element still gets the frost. Checks: tsc + build pass; pytest shop/house/auction tests pass. Live: inventory detail «Тип урона: Магический», cell tooltip, shop list and preview «Тип урона: Физический», profile skill card «34 физического» (agility 20 + 0 + no weapon + 14), zero console errors.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-31 — Backend Dev: фича создана; проверены ответы API — тип урона не отдавали список товаров, аукцион и кладовая дома
[LOG] 2026-12-31 — Backend Dev: поле добавлено в список товаров (locations), лоты и склад аукциона, кладовую дома (inventory); общие копии econ_contract_cases синхронизированы (колонка primary_damage_type)
[LOG] 2026-12-31 — Frontend Dev: единая карта названий типов урона, «Тип урона» у оружия в превью, карточке, подсказке, аукционе, обмене, кладовой и в списке торговца
[LOG] 2026-12-31 — Frontend Dev: карточки навыков в профиле, книге, окне улучшения и в бою (2D и 3D) показывают «34 режущего» через entryDamageNow
[LOG] 2026-12-31 — QA: тесты на новые поля; tsc и сборка проходят
[LOG] 2026-12-31 — Reviewer: ревью пройдено (PASS), живая проверка типа урона и карточки навыка на локалке
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

_Pending review._
