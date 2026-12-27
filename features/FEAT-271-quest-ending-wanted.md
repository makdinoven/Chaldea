# FEAT-271: Розыск за концовку

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-27 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Доработка движка заданий: концовка задания может объявить сдавшего персонажа в розыск — тот же розыск закона, что
сейчас даёт убийство жителя (FEAT-198/202/203/204: уровни, спад, стража, тюрьма). Нужно для Дагодена: линия Р,
концовка «Побег стоком» (побег с пленниками) и линия Т «Доля Амацуми» — персонажа разыскивает стража Шинзо.

### Бизнес-правила
- Настройка у каждой концовки отдельно: «Без розыска / В крае / По всей стране» + очки розыска.
- Очки — та же шкала, что у убийства жителя (Подозреваемый от 1, Нарушитель от 100, Преступник от 300, Злодей от 600,
  Враг края от 900); спадают со временем по общим настройкам закона.
- «По всей стране» = розыск в каждом крае страны.
- Повторная обработка одной и той же сдачи розыск не удваивает; новое прохождение (повторяемое задание) — добавляет.
- Тень (infamy) розыск концовки не добавляет — для этого у концовки своё поле «Тень за концовку».
- Групповое задание — розыск получает каждый участник.

### UX / Пользовательский сценарий
1. Админ в редакторе задания у этапа-концовки выбирает «По всей стране → Шинзо, 300 очков» и сохраняет.
2. Игрок доходит до концовки — в журнале в «Награде» видна плашка «Розыск: страна «Шинзо»».
3. Игрок сдаёт — в тосте «Вас объявили в розыск: страна «Шинзо»», приходят уведомления «Вас разыскивают в крае …».
4. В истории «Выполненные» плашка розыска сохраняется.

### Edge Cases
- Край / страна удалены после сохранения — сдача не падает, вызов логируется; имя в журнале пустое.
- character-service недоступен — 2 попытки, сдача не падает.
- НПС — пропускается.

### Вопросы к пользователю (если есть)
- нет

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | model + migration + schemas + crud + turn-in | `app/models.py`, `app/alembic/versions/096_quest_ending_wanted.py`, `app/schemas.py`, `app/crud.py`, `app/quest_stages.py`, `app/main.py` |
| character-service | internal endpoint + crud | `app/law_core.py`, `app/law_crud.py`, `app/law_api.py`, `app/schemas.py` |
| frontend | admin editor + journal/history/toast | `AdminNpcsPage/EndingWantedEditor.tsx` (new), `AdminNpcsPage/QuestStagesEditor.tsx`, `CommonComponents/QuestRewardChips.tsx`, `ProfilePage/QuestsTab/{QuestDetail.tsx,QuestHistoryList.tsx,questModel.ts,turnIn.ts}`, `types/quests.ts` |

### Existing Patterns
- Wanted lives in character-service (`character_wanted` per region, `law_crud.register_crime` = record crime + apply
  wanted, idempotent per `event_key`). A witnessed NPC kill uses exactly this path (`shadow_crud`).
- Ending consequences are applied by locations-service AFTER the completion commit (`_after_quest_completion`) through
  internal HTTP calls with idempotency keys per character quest (shadow FEAT-228, titles FEAT-233).

### Cross-Service Dependencies
```
locations-service ──HTTP──> character-service (POST /characters/internal/law/quest-crime, X-Internal-Token)
```

### DB Changes
- `quest_stages` + `wanted_region_id`, `wanted_country_id`, `wanted_points` (INT NULL). Alembic (locations).

### Risks
- Country scope writes one crime per region (6 for Шинзо) — intended; no infamy so the shadow is not multiplied.

---

## 3. Architecture Decision (filled by Architect — in English)

### API Contracts

#### `POST /characters/internal/law/quest-crime` (internal)
**Request:** `{ "character_id": 1, "region_id": 14 | null, "country_id": 7 | null, "points": 300, "event_key": "crime:quest:cq:123" }`
(exactly one of region / country; points 1..10000; event_key <= 150)
**Response:** `{ "applied_region_ids": [14, 15], "duplicate": false, "skipped": false }`
404 unknown character / region / country without regions; 422 scope; 401 bad token.

#### Admin `QuestStageWrite` / `QuestStageRead`
`wanted_region_id`, `wanted_country_id`, `wanted_points` — ending only, points 1..1000 + exactly one scope; existence
checked on save (422).

#### Player
`QuestWantedRead {scope, region_id, country_id, name}` in `ActiveQuestRead.reward_wanted`,
`QuestCompleteResponse.reward_wanted`, `CompletedQuestRewards.wanted` (snapshot). Points are never shown.

### Security Considerations
- Internal endpoint behind `verify_internal_token` (nginx blocks `/characters/internal/` from outside).
- Admin fields go through the existing admin quest routes (same permissions); input validated by Pydantic + DB check.

### Data Flow Diagram
```
Admin → QuestEditor → PUT /locations/quests/admin/{id} → quest_stages.wanted_*
Player → turn-in → locations-service (commit) → character-service quest-crime → law_crimes + character_wanted
                                                                          → RabbitMQ «Вас разыскивают…»
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | character-service internal quest-crime endpoint | Backend Developer | DONE | law_* , schemas.py | — | tests pass |
| 2 | locations-service fields, migration 096, apply on turn-in, player views | Backend Developer | DONE | see §2 | #1 | tests pass |
| 3 | Admin editor + journal/history/toast | Frontend Developer | DONE | see §2 | #2 | tsc + build |
| 4 | Tests | QA Test | DONE | `test_law_quest_crime.py`, `test_quest_ending_wanted.py` | #1, #2 | pytest pass |
| 5 | Review | Reviewer | TODO | all | #1-#4 | Checklist passed |

---

## 5. Review Log (filled by Reviewer — in English)

**2026-12-28 — PASS.** Full suites in Docker (CI flags `--asyncio-mode=auto`): locations-service 7804 passed / 9 skipped, character-service 11849 passed / 2 skipped; `tsc --noEmit` clean, `npm run build` OK. Migration 096: id 23 chars, nullable INT, no FK/index, idempotent, applied in dev. Cross-service: no other service reads `quest_stages` (photo-service has no mirror); all raw reads use explicit column lists, the only positional index (`r[36]` = `q.show_stages` in `_journal_stage_fields`) matches `get_active_quests`. `/characters/internal/` returns 403 in both nginx configs (no regex location overrides it) + `X-Internal-Token`. Idempotent per `crime:quest:cq:{id}:r{region}`; character-service down = 2 attempts, logged, completion not failed (same as fame/shadow; no journal retry for wanted — accepted). Live: editor block renders and loads countries (6 options), journal `/quests/active` 200, no console errors. No defects fixed.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-27 — Агент: фича создана по просьбе владельца («Доработку движка надо»), анализ закона (FEAT-198..204) и концовок заданий
[LOG] 2026-12-27 — Агент: character-service — эндпоинт POST /characters/internal/law/quest-crime (преступление «quest», край или вся страна, идемпотентно по ключу, без тени)
[LOG] 2026-12-27 — Агент: locations-service — миграция 096_quest_ending_wanted, поля концовки, начисление после сдачи, розыск в журнале/ответе сдачи/истории
[LOG] 2026-12-27 — Агент: фронтенд — «Розыск за концовку» в редакторе этапов, плашка «Розыск: …» в журнале и истории, строка в тосте сдачи
[LOG] 2026-12-27 — Агент: тесты — character-service 16 новых, locations-service 22 новых; tsc и build чистые
[LOG] 2026-12-28 — Агент: полный прогон locations-service (7797 ок, 7 упали: журнал читал show_stages как последнюю колонку, история без ключа wanted) — исправлено, 270 тестов затронутых файлов зелёные; character-service: 3668 тестов закона/тени/таможни/морей/фракций/караванов зелёные
[LOG] 2026-12-27 — Агент: живая проверка на localhost — концовка «Побег стоком» с розыском по Шинзо (300), сдача → «Преступник» в 6 краях Шинзо, повтор вызова = no-op; тестовое задание и розыск удалены
[LOG] 2026-12-28 — Reviewer: ревью PASS — полные прогоны locations 7804 ок / character 11849 ок, tsc и build чистые, блок «Розыск за концовку» и журнал на localhost без ошибок; правок не потребовалось
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- У концовки задания появилась настройка «Розыск за концовку»: край или вся страна + очки розыска (шкала закона).
- При сдаче розыск ставится тем же путём, что за убийство жителя; уведомления «Вас разыскивают…» приходят.
- Игрок видит розыск в журнале (на концовке), в тосте сдачи и в истории.

### Что изменилось от первоначального плана
- Ничего.

### Оставшиеся риски / follow-up задачи
- Прописать розыск реальным концовкам Дагодена (линии Р «Побег стоком», Т «Доля Амацуми») — контентная задача на проде.
