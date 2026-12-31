# FEAT-275: Версии одного расходника не стакаются в бою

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
Повторное применение того же предмета в бою обновляет его эффект. Но обычный «Тоник силы» и
«Тоник силы мастерской работы» — разные предметы, и их баффы складывались. На проде есть
скрафченные версии редкого/эпического/легендарного качества (id с 1361, «тонкой работы»,
«мастерской работы», «безупречной работы»). Баффы и дебаффы одного вида от версий одного
расходника не должны стакаться.

Попутно: `_normalize_item_effect_row` терял второе значение эффекта — «−2% уклонения» у склянки
огненного масла не применялось.

### Бизнес-правила
- Эффект предмета того же вида (имя эффекта + атрибут) от ЛЮБОГО предмета заменяет предыдущий
  предметный эффект этого вида от того же владельца.
- Правило — «новейший заменяет»: новые сила, длительность, источник.
- Тот же предмет повторно — как раньше (длительность = максимум, сила = новая).
- Эффекты навыков и пассивок не затрагиваются; предметный + навыковый бафф одного стата — оба.

### Edge Cases
- Записи эффектов из Redis до деплоя (`source = "item:<id>"`) попадают в ту же семью.
- Эффекты от разных владельцев (союзник бросил тоник, я выпил свой) — отдельные записи.

---

## 2–3. Analysis / Architecture (Backend Developer — in English)

- Item effects were keyed in `buffs._effect_identity` by `(source "item:<id>", name, attribute, owner)`.
  Different item ids ⇒ different keys ⇒ stacking.
- New key: the source FAMILY (`buffs._source_family`: `"item:<id>"` → `"item"`, any other source such
  as `"passive:bard"` unchanged) + name + normalized attribute + owner. No item-name parsing.
- `apply_new_effects`: if the matched record has a different `source`, it is replaced entirely
  (magnitude, secondary_magnitude — dropped if absent, duration = new, source = new, owner); `fresh`
  untouched, same as a refresh. Same source ⇒ old refresh (max duration).
- `main._normalize_item_effect_row` now carries `secondary_magnitude` when not None.
- No DB/API changes, no migrations. Only battle-service.

## 4. Tasks

| # | Description | Agent | Status | Files |
|---|-------------|-------|--------|-------|
| 1 | Family key + replace rule | Backend Developer | DONE | `app/buffs.py` |
| 2 | secondary_magnitude in item rows | Backend Developer | DONE | `app/main.py` |
| 3 | Tests | Backend Developer | DONE | `tests/test_buffs.py`, `tests/test_item_effects.py` |
| 4 | Docs | Backend Developer | DONE | `docs/services/battle-service.md`, `docs/ISSUES.md` |
| 5 | Review | Reviewer | TODO | all |

---

## 5. Review Log

**Review 1 — PASS (2026-12-31).** py_compile OK (4 files); test_buffs.py + test_item_effects.py 219 passed; full battle-service suite 2536 passed, 11 skipped (`--asyncio-mode=auto`). Family key: item sources collapse to `"item"`, passives keep the full source, skills (no source) never merge. Legacy Redis records (`"item:<id>"`) join the family without migration; sourceless legacy records stay inert. Refresh of the same item unchanged (max duration); replacement by another item takes the new duration/magnitude/secondary and drops a stale secondary. Secondary value reaches thrown flasks and weapon coating. No async changes. Live check skipped: local DB has no tonics (0 items). Note: replacement keeps the old `fresh` flag, so a replaced effect ticks at the end of the current owner turn, same as a refresh (pre-existing refresh semantics, not a regression).

---

## 6. Logging (in Russian)

```
[LOG] 2026-12-31 — Backend Dev: фича создана, изучил ключ эффектов предметов (buffs._effect_identity — по item_id)
[LOG] 2026-12-31 — Backend Dev: ключ переведён на семью источника «item» + имя + атрибут + владелец; другой предмет заменяет запись
[LOG] 2026-12-31 — Backend Dev: _normalize_item_effect_row теперь переносит secondary_magnitude; баг добавлен в ISSUES.md как исправленный
[LOG] 2026-12-31 — Backend Dev: тесты: 12 новых (+2 переписаны) в test_buffs.py, 7 в test_item_effects.py; весь набор battle-service 2536 passed (--asyncio-mode=auto, как в CI)
[LOG] 2026-12-31 — Backend Dev: документация battle-service.md обновлена; передаю на ревью
[LOG] 2026-12-31 — Reviewer: ревью PASS — компиляция OK, 219 + 2536 тестов зелёные; живая проверка пропущена: тоников в локальной БД нет
```

---

## 7. Completion Summary (in Russian)

### Что сделано
- Версии одного расходника (и вообще разные предметы с одинаковым эффектом) больше не стакаются:
  новейший заменяет прежний.
- Второе значение эффекта предмета (снижение уклонения у Возгорания) больше не теряется.

### Оставшиеся риски / follow-up задачи
- Правило шире, чем «версии»: два РАЗНЫХ расходника с одинаковым эффектом тоже не стакаются. Так и
  задумано (семья = эффект), но стоит помнить при дизайне новых зелий.
