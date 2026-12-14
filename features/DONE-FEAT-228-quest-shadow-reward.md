# FEAT-228: Тень за задания и концовки

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Задания и их концовки должны уметь давать не только репутацию и славу, но и **тень** — скрытую дурную славу
персонажа из FEAT-199 («Слухи в подполье»). Мотивация — Хопфенау: преступная концовка задания Ж2 «Новая хозяйка»
(игрок встаёт на сторону контрабандистки Лотты) и продолжение Ж4а должны делать персонажа известнее в подполье,
а не давать обычную славу.

### Бизнес-правила
- У задания есть поле «Тень за задание» (0…1000; пусто или 0 — тени нет). Значения по умолчанию нет (в отличие от
  славы, где пусто = 5).
- У каждой концовки многоэтапного задания есть «Тень за концовку»: заполненное значение **заменяет** тень задания
  для этой концовки (как репутация и слава концовки из FEAT-227); 0 — у этой концовки тени нет; пусто — как у задания.
- Тень только прибавляется: задание не может уменьшить дурную славу (она не убывает и не «отмывается»).
- Тень одна на персонажа (не по краю), поэтому край квестодателя не важен.
- Начисляется один раз на выполнение (повтор сдачи / повтор запроса ничего не добавляет); при групповом задании —
  каждому участнику, как слава.
- Игрок видит «Тень +N» в нейтральном тёмном стиле: в карточке задания (только тень самого задания — своя тень
  концовки заранее не раскрывается), в журнале (значение достигнутой концовки), в сообщении о сдаче и в истории.
  Общая шкала дурной славы по-прежнему без чисел (только ступень в «Слухах в подполье»).

### UX / Пользовательский сценарий
1. Админ в редакторе задания ставит «Тень за задание» и/или «Тень за концовку» у преступной концовки.
2. Игрок проходит задание до этой концовки; в журнале видит «Тень +N».
3. При сдаче: сообщение «… Тень +N.», дурная слава персонажа растёт (молча, без уведомления — как у преступлений).
4. В истории выполненных заданий у записи видно «Тень +N».

### Edge Cases
- Концовка с 0 при тени задания 25 → тени нет.
- character-service недоступен → сдача не падает, вызов повторяется один раз тем же ключом, провал логируется.
- NPC — тень не начисляется.

### Вопросы к пользователю (если есть)
- [x] Можно ли уменьшать тень заданием? → Решение по умолчанию: нет, только прибавка (см. §3).

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Shadow scale facts (FEAT-199)
- «Тень» = `character_renown.infamy` (character-service), **one value per character** (not per region / country),
  `INT >= 0`, unbounded above, **never decays** (FEAT-199 Q1), clamped at 0 by `renown_crud.add_renown`.
- Ladder (`renown_tiers`, scale `infamy`, editable): none 0 «О вас не говорят» / whispers 100 «Шёпот в тавернах» /
  rumored 400 «О вас ходят слухи» / notorious 1000 «Дурная слава» / dreaded 2500 «Имя, которое произносят шёпотом».
- Changed today by: every crime row (`law_crud.record_crime` → `add_infamy`, `max(infamy_min_gain=10,
  floor(wanted_points × infamy_ratio=1.0))`, e.g. an NPC kill with −150 reputation → +150), staff adjust
  (`renown-adjust`, ±10 000). No quest source existed.
- Read by: owner's profile «Слухи в подполье» (tier name only), staff LawPanel (numbers), faction conditions
  (`faction_core` `infamy` min/max tier). Infamy changes are silent (no notifications).
- Journal: `renown_log` with UNIQUE `event_key` = idempotency.

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | columns, schemas, payout, player fields | `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_stages.py`, `app/alembic/versions/073_quest_shadow.py` |
| character-service | new internal endpoint | `app/shadow_api.py`, `app/schemas.py` |
| frontend | admin editor fields, player chips, toast | `AdminNpcsPage/QuestEditor.tsx`, `AdminNpcsPage/QuestStagesEditor.tsx`, `CommonComponents/QuestRewardChips.tsx`, `pages/LocationPage/NpcQuestsModal.tsx`, `pages/LocationPage/QuestOfferCard.tsx`, `ProfilePage/QuestsTab/{QuestDetail,QuestHistoryList}.tsx`, `ProfilePage/QuestsTab/{turnIn,questModel}.ts`, `types/quests.ts`, `api/shadowAdmin.ts` |

### Existing Patterns (mirrored)
- FEAT-227 per-ending fame: `quest_stages.reward_fame` replaces `quests.fame_reward` (`crud.ending_fame`), ending-only
  schema rule, `ending_ref` key, folded into ONE after-commit call per character quest.
- FEAT-199 quest fame: `main._apply_quest_fame` → `POST /characters/internal/fame/apply`, key
  `fame:quest:cq:{id}`, 2 attempts (network / 5xx), never fails the completion.

### Cross-Service Dependencies
```
locations-service ──HTTP──> character-service POST /characters/internal/infamy/apply (X-Internal-Token)
```
nginx already blocks `/characters/internal/` from outside (no config change).

### Risks
- Player cards had no fame/reputation display at all — the shadow chip is the first «renown» line on quest cards
  (owner-only data, shows the reward amount, never the total).

---

## 3. Architecture Decision (filled by Architect — in English)

- **Positive only.** Shadow mirrors fame (its sibling renown scale, 0..1000 per quest), not reputation: it never decays,
  and a negative quest grant would let players launder infamy around faction `max_tier` conditions. Not trivial in
  meaning, so only positive.
- **Bound 0..1000** (`SHADOW_REWARD_LIMIT`, `INFAMY_QUEST_POINTS_MAX`) — same as quest fame; 1000 = tier 4.
- **No default:** NULL and 0 both = none (a quest must opt in).
- **Override:** `ending_shadow = stage.reward_shadow if ending and not NULL else quests.shadow_reward or 0`.
- **New endpoint** instead of overloading `fame/apply` (whose `points: null` means «default fame»).

### API Contracts

#### `POST /characters/internal/infamy/apply` (character-service, internal)
Request: `{ "character_id": int>=1, "points": int 1..1000, "idempotency_key": str 1..191, "ref_id": int|null }`
Response: `{ "applied": bool, "duplicate": bool, "tier_changed": bool }`; 404 unknown character, 422 validation,
401 bad token. Key used by locations: `infamy:quest:cq:{character_quest_id}`; `renown_log.source = "quest"`.

#### locations-service (changed)
- Admin `POST/PUT /locations/admin/quests…`: + `shadow_reward: int 0..1000 | null`; stages[] + `reward_shadow`
  (ending only, else 422 «Репутация/слава/тень концовки задаётся только у концовки»). `QuestRead` / `QuestStageRead` echo them.
- Player: `QuestAvailableRead.reward_shadow` (quest-level), `ActiveQuestRead.reward_shadow` (effective now),
  `QuestCompleteResponse.reward_shadow`, `QuestEndingRead.shadow`, `CompletedQuestRewards.shadow`.

### Security Considerations
- Internal token + nginx 403 on `/characters/internal/`; Pydantic bounds on both sides; parameterised SQL only.
- Players see only the grant of a quest they hold/see; infamy totals stay hidden.

### DB Changes
```sql
-- locations 073_quest_shadow (revises 072_world_quests)
ALTER TABLE quests ADD COLUMN shadow_reward INT NULL;
ALTER TABLE quest_stages ADD COLUMN reward_shadow INT NULL;
```
No FK / index / ENUM. Rollback: drop both columns. character-service: no migration.

### Data Flow Diagram
```
Player → POST /locations/quests/{id}/complete → locations-service (commit: completion + gold + XP + snapshot.shadow)
   └─ after commit → character-service /characters/internal/infamy/apply → character_renown.infamy += N, renown_log
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | character-service internal infamy apply | Backend Developer | DONE | `shadow_api.py`, `schemas.py` | — | idempotent, silent, 1..1000 |
| 2 | locations-service columns, migration 073, payout, player fields | Backend Developer | DONE | see §2 | 1 | ending overrides quest; key per cq |
| 3 | Admin fields + player «Тень +N» chips + toast | Frontend Developer | DONE | see §2 | 2 | tsc + build pass, 360px |
| 4 | Tests | QA Test | DONE | `locations-service/app/tests/test_quest_shadow.py`, `character-service/app/tests/test_quest_infamy.py` | 1, 2 | pass in container |
| 5 | Review + live check | Reviewer | DONE (live check) | all | 1–4 | live: quest with shadow ending raises infamy |

---

## 5. Review Log (filled by Reviewer — in English)

### Verification — 2026-12-14
- pytest (containers, `--asyncio-mode=auto`): locations `test_quest_shadow.py` 38 passed; character `test_quest_infamy.py` 16 passed;
  character full 11577 passed / 2 skipped; locations full 5199 passed / 9 skipped / 8 failed before the test updates
  (single-head = 072 ×4, goldens without `reward_shadow` / `shadow` ×4) — updated; re-run of those 8 files + `test_quest_shadow.py`: 622 passed, 0 failed.
- `npx tsc --noEmit` (frontend container): 0 errors. `vite build` (outDir /tmp): built.
- Live (localhost only): migration `073_quest_shadow` applied; quest 990053 completed by character 764 through the UI at 360 px;
  infamy 0 → 60, `renown_log` `infamy:quest:cq:990074` (+60), replay = duplicate; card 10 / journal 60 / toast / history chips; admin editor load + save.

---

[REVIEW] 2026-12-14 — Reviewer: PASS. Party-path test added; fixed stale head assert in test_quest_new_objectives.py and a time-bomb timestamp in test_quest_stage_engine.py (pre-existing). Full locations suite 5206 passed (2 fixed failures re-run green), character test_quest_infamy 16 passed, tsc 0, build OK, live API check of shadow fields on localhost; end-to-end live turn-in (infamy 0→60, renown_log key) verified earlier by the developer.

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-14 — PM: фича создана по запросу (тень за задания Ж2 «Лотта» и Ж4а в Хопфенау)
[LOG] 2026-12-14 — Analyst: тень = character_renown.infamy, одна на персонажа, ≥0, не убывает, лестница 0/100/400/1000/2500; источники сейчас — преступления и правка стаффом
[LOG] 2026-12-14 — Architect: решено: только прибавка 0…1000, без значения по умолчанию, концовка заменяет значение задания, новый internal-эндпоинт infamy/apply с ключом infamy:quest:cq:{id}
[LOG] 2026-12-14 — Backend Dev: character-service — POST /characters/internal/infamy/apply; locations — миграция 073_quest_shadow, ending_shadow, _apply_quest_shadow после коммита, поля игрока
[LOG] 2026-12-14 — Frontend Dev: поля «Тень за задание» / «Тень за концовку» в редакторе, фишка «Тень +N» в карточке, журнале, истории и в сообщении о сдаче
[LOG] 2026-12-14 — QA: тесты test_quest_shadow.py (locations) и test_quest_infamy.py (character) написаны; py_compile проходит
[LOG] 2026-12-14 — QA: прогон pytest, сборка фронта в контейнере и живая проверка НЕ выполнены — Docker Desktop завис (docker ps/info не отвечают ~40 мин); tsc на хосте — ошибок в изменённых файлах нет (только старая нехватка react-icons в node_modules хоста)
[LOG] 2026-12-14 — PM: Docker перезапущен, стек поднят — продолжаю проверку
[LOG] 2026-12-14 — QA: новые тесты в контейнерах: test_quest_shadow.py 38 passed, test_quest_infamy.py 16 passed (поправлен импорт фикстуры rep_world)
[LOG] 2026-12-14 — QA: полный набор character-service — 11577 passed, 2 skipped; полный набор locations-service — 5199 passed, 9 skipped, 8 failed: 4 старых проверки «единственная голова = 072» и 4 эталона (карточка задания / награды истории) без новых ключей reward_shadow / shadow — обновлены (голова 073, ключи добавлены как аддитивные); повторный прогон этих 8 файлов + test_quest_shadow.py — 622 passed
[LOG] 2026-12-14 — Frontend: tsc --noEmit в контейнере — 0 ошибок; vite build (outDir /tmp) — собран
[LOG] 2026-12-14 — Reviewer: живая проверка на localhost: миграция 073 применена; задание 990053 (тень 10, концовка «Лотта» тень 60, слава 0) у НПС Петя; карточка показывает 10 (тень концовки скрыта), журнал — 60; сдача через кнопку в интерфейсе на 360 px — сообщение «… Концовка: «Лотта». Тень +60.»; персонаж 764: infamy 0 → 60, слава без изменений (15); renown_log: infamy:quest:cq:990074 / infamy / quest / +60; снимок награды shadow 60; повтор вызова с тем же ключом — дубликат, infamy осталась 60, одна строка журнала; история показывает «Тень +60»; редактор админки загружает и сохраняет поля (10 → 15); ошибок в консоли нет
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Тень за задание и за концовку (концовка заменяет значение задания), начисление в дурную славу персонажа после сдачи,
  отображение «Тень +N» игроку.

### Рекомендуемые значения для Хопфенау
- Ж2 «Новая хозяйка», концовка «Лотта»: слава 0 (вместо +20), тень +60.
- Ж4а: слава 0 (вместо +10), тень +40. Вместе 100 = ровно ступень «Шёпот в тавернах».

### Оставшиеся риски / follow-up задачи
- Слава и репутация за задание игроку на карточках по-прежнему не показываются (только тень) — можно добавить отдельно.
