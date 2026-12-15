# FEAT-233: Титулы в наградах заданий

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
Задания должны уметь выдавать **титул** как награду. Титулы уже есть в character-service (справочник титулов,
админка `/characters/admin/titles`, выдача админом, автовыдача по условиям, титулы за звания фракций). Задания живут
в locations-service (награды задания, награды концовок многоэтапных / мировых заданий, групповые задания).

### Бизнес-правила
- У задания есть необязательное поле «Титул за задание».
- У каждой концовки многоэтапного задания есть необязательное поле «Титул за концовку».
- Титул выдаётся при сдаче задания (после сохранения сдачи), в групповом задании — каждому участнику.
- Выдача идемпотентна: повторная сдача / повтор запроса / титул, который у персонажа уже есть, — не ошибка и не дубль.
- Сбой выдачи титула не отменяет сдачу и не мешает остальным наградам.
- В админке титул выбирается из списка; несуществующий титул при сохранении — 422 с русским сообщением.
- Игрок видит «Титул: <название>» в карточке задания, в журнале, в предложении сдачи (диалог / доска), в сообщении о
  сдаче и в истории выполненных.
- Новый титул приходит игроку тем же уведомлением, что и автовыдача («Вы получили новый титул: …!»).
- «Требует внимания» (FEAT-231) показывает задание, у которого титул-награда удалён.

### UX / Пользовательский сценарий
1. Админ в редакторе задания выбирает «Титул за задание» и/или «Титул за концовку» у нужной концовки.
2. Игрок видит в карточке «Титул: Спаситель Хопфенау» (титул концовки до её достижения не раскрывается).
3. Игрок сдаёт задание — сообщение «… Титул: «Спаситель Хопфенау».», уведомление о новом титуле, титул в профиле.
4. В истории выполненных у записи видно «Титул: …».

### Edge Cases
- Титул удалён после сохранения задания → при сдаче не выдаётся (остальные награды — как обычно), в «Требует
  внимания» появляется пункт «титула-награды #N больше нет»; задание можно пересохранить без 422, пока ссылку не меняли.
- character-service недоступен → сдача не падает, вызов повторяется один раз, провал логируется.
- Один и тот же титул у задания и у концовки → выдаётся один раз.

### Вопросы к пользователю (если есть)
- [x] Титул концовки заменяет титул задания или добавляется к нему? → Решение по умолчанию: **добавляется** (титулы —
  отдельные награды, как предметы концовки; чтобы «злая» концовка не давала «героический» титул, его ставят на
  концовку, а не на задание). Подтвердить у владельца.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Facts
- Titles: character-service `titles` (`id_title`, `name` UNIQUE, rarity, conditions, XP rewards) and
  `character_titles` (PK (character_id, title_id), `is_custom`). `crud.grant_title(db, char, title, xp_multiplier)`
  is idempotent (`already_has`, IntegrityError race handled), grants the title XP (book multiplier on passive XP),
  writes the character log. Notification helper `producer.send_title_unlocked_notification(user_id, name)` is already
  used by the auto-grant paths. No internal grant endpoint existed (faction ranks grant in-process).
- Quest rewards (locations-service): quest-level columns on `quests`, ending-level columns on `quest_stages`
  (FEAT-227/228 pattern: `ending_ref`, `stage_details`, `_stages_as_payload`, `sync_quest_stages`,
  `quest_stages_view`), payout in `main.complete_quest` / `_finish_party_turn_in`, after-commit side effects in
  `_after_quest_completion` (fame / shadow: 2 attempts, logged, never fail the completion), reward snapshot for the
  history (`build_reward_snapshot`).
- Player views: quest cards (`_quest_cards`), journal (`get_active_quests`), turn-in offers (`_turn_in_offers`),
  turn-in response, history (`get_completed_quests`).
- FEAT-231 attention: `quest_attention.rule_blocked` already reports missing reward items via a read of `items`.

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| character-service | new internal endpoint + schemas | `app/main.py`, `app/schemas.py` |
| locations-service | columns, migration 078, validation, payout, player fields, attention rule | `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_stages.py`, `app/region_quests.py`, `app/quest_attention.py`, `app/alembic/versions/078_quest_title_reward.py` |
| frontend | admin pickers, player chips, toast | `Admin/FactionsPage/adminShared.tsx` (TitleSelect), `AdminNpcsPage/QuestEditor.tsx`, `AdminNpcsPage/QuestStagesEditor.tsx`, `CommonComponents/QuestRewardChips.tsx`, `ProfilePage/QuestsTab/{QuestDetail,QuestHistoryList}.tsx`, `ProfilePage/QuestsTab/{questModel,turnIn}.ts`, `pages/LocationPage/{NpcQuestsModal,NpcDialogueModal,QuestOfferCard}.tsx`, `pages/LocationPage/QuestBoardModal/QuestBoardModal.tsx`, `types/quests.ts` |

### Cross-Service Dependencies
```
locations-service ──HTTP──> character-service POST /characters/internal/titles/grant (X-Internal-Token)
locations-service ──SQL (shared DB, read-only)──> titles (names for previews / snapshot, existence on save, attention)
```
nginx already answers 403 on `/characters/internal/` from outside (no config change).

### Risks
- A deleted title keeps dangling ids (no FK across services) → skipped on delivery + attention item.

---

## 3. Architecture Decision (filled by Architect — in English)

- **Additive ending title.** `ending_title_ids(quest, stage) = [quest.reward_title_id, stage.reward_title_id]`
  (ending only, de-duplicated, order kept). Titles are distinct rewards, so the FEAT-227 «replace» rule of
  reputation / fame / shadow does not fit; an admin who wants a title only for one branch sets it on that ending.
- **Delivery** after the completion commit, one call per title per completed row (party: every participant),
  2 attempts on network errors / 5xx (`QUEST_TITLE_ATTEMPTS`), 4xx not retried; never fails the completion and runs
  before shadow / faction / stats so a failure blocks nothing. Idempotency is natural: `character_titles` PK +
  `grant_title` `already_has`; a replayed turn-in is refused by the completion claim anyway.
- **Names** come from a read of `titles` in the shared DB (snapshot keeps the name as of the completion).
  A title missing at turn-in is dropped (nothing to grant); if the read itself fails every id is kept and
  character-service decides.
- **Validation:** 422 «Титул за задание не найден» / «Титул концовки не найден: id N» for NEW references; an unchanged
  reference to a since-deleted title is tolerated (the quest stays editable, attention reports it).
- **Notification** reused: character-service sends `send_title_unlocked_notification` when the grant is new.

### API Contracts

#### `POST /characters/internal/titles/grant` (character-service, internal)
Request: `{ "character_id": int>=1, "title_id": int>=1 }`
Response 200: `{ "granted": bool, "already_had": bool, "title_name": str|null }`; 404 «Титул не найден» /
«Персонаж не найден»; 422 validation; 401/403 bad token.

#### locations-service (changed)
- Admin `POST/PUT /locations/admin/quests…`: + `reward_title_id: int>=1 | null`; stages[] + `reward_title_id`
  (ending only, else 422 «Награда концовки задаётся только у этапа-концовки»). `QuestRead` / `QuestStageRead` echo them.
- Player: `reward_titles: [{id, name}]` on `QuestAvailableRead` (quest-level only), `ActiveQuestRead` (quest + reached
  ending), `TurnInOffer` (quest + current ending), `QuestCompleteResponse` (granted); `CompletedQuestRewards.titles`.

### Security Considerations
- Internal token + nginx 403 on `/characters/internal/`; Pydantic bounds both sides; parameterised SQL only.
- No new permissions: quest editing keeps its existing admin permission; the title list uses `titles:read`.

### DB Changes
```sql
-- locations 078_quest_title_reward (revises 077_region_quest_admin)
ALTER TABLE quests ADD COLUMN reward_title_id INT NULL;
ALTER TABLE quest_stages ADD COLUMN reward_title_id INT NULL;
```
No FK / index / ENUM. Rollback: drop both columns (idempotent up/down). character-service: no migration.

### Data Flow Diagram
```
Player → POST /locations/quests/{id}/complete → locations-service (commit: completion + gold + XP + snapshot.titles)
   └─ after commit → character-service /characters/internal/titles/grant → character_titles (+ title XP, log,
      «Вы получили новый титул» notification)
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | character-service internal title grant | Backend Developer | DONE | `main.py`, `schemas.py` | — | idempotent, notifies new grants, 404s |
| 2 | locations-service columns, migration 078, validation, payout, player fields, attention rule | Backend Developer | DONE | see §2 | 1 | additive ending title; party; 422 |
| 3 | Admin title pickers + player «Титул: …» chips + toast | Frontend Developer | DONE | see §2 | 2 | tsc + build pass, 360px |
| 4 | Tests | QA Test | DONE | `locations-service/app/tests/test_quest_title_reward.py`, `character-service/app/tests/test_quest_title_grant.py` | 1, 2 | pass in container |
| 5 | Review + live check | Reviewer | DONE | all | 1–4 | live: quest with title grants it |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-15 (self-review by the implementing agent; PM may want an independent Reviewer pass)
**Result:** PASS (pending owner confirmation of the additive ending-title rule)

Automated checks:
- [x] `py_compile` — all modified Python files
- [x] frontend container: `npx tsc --noEmit` (0 errors), `vite build` (built)
- [x] locations-service full suite: 5415 passed / 4 failed — the 4 were golden dicts missing the new additive keys (`titles`, `reward_titles`); goldens updated, the 4 files + new tests re-run: 341 passed
- [x] character-service full suite: 11594 passed, 1 skipped; `test_quest_title_grant.py` + `test_titles.py` re-run: 45 passed
- [x] live (localhost): see logging

### Review #2 — 2026-12-15 (independent Reviewer)
**Result:** PASS (owner confirmation of the additive ending-title rule still pending — business decision, not a defect)

Checked against the actual diff (not the summary):
- Delivery: `_apply_quest_title` after the completion commit, one call per title, 2 attempts on network / 5xx, 4xx not
  retried, unexpected exceptions swallowed; runs after reputation/fame/shadow and before faction/stats, so a failure
  blocks nothing. Party: `_finish_party_turn_in` passes the same `titles` to every participant's
  `_after_quest_completion` and snapshot. Ending title is additive and de-duplicated (`ending_title_ids`). A title
  deleted since the save is dropped from delivery; unreadable `titles` keeps every id (character-service decides).
- Idempotency: character-service endpoint checks `character_titles` first, `grant_title` handles the IntegrityError
  race; notification only on a new grant, its failure does not fail the grant. Replayed turn-in refused by the claim.
- Auth: `Depends(verify_internal_token)`; live via nginx `POST /characters/internal/titles/grant` -> 403.
- Migration 078: revision id 22 chars, `down_revision = 077_region_quest_admin` (matches 077's revision), two nullable
  INT columns, no FK / index / ENUM, idempotent up/down. Applied locally (`alembic_version_locations` = 078).
- Validation: `QuestStageWrite` root validator refuses a title on a non-ending; crud 422 «Титул за задание не найден» /
  «Титул концовки не найден: id N»; unchanged references to deleted titles tolerated; `QuestUpdate` is applied via
  `exclude_unset`, so an absent field does not clear the title.
- Raw SQL: all parameterised (`_in_params`); `get_active_quests` column indices 33/34 verified against the SELECT.
- Attention: `rule_blocked` gets `existing_titles` (quest + ending titles), skipped when `titles` is unreadable.
- Frontend: TS only, no `React.FC`, Tailwind + design-system tokens/classes (`gold-text`, `input-underline`),
  `TitleSelect` shows load errors in red, reads all pages of 100; chips wrap (`break-words`, `max-w-full`).
- Docs: locations-service.md, character-service.md, ISSUES.md (new LOW bug found during the feature) updated.

Automated checks (re-run by the Reviewer):
- [x] `py_compile` — all changed / new Python files: OK
- [x] locations-service (container, `--asyncio-mode=auto`): new tests + all 9 touched golden files +
      `test_dialogue_single_active_tree.py` — 698 passed
- [x] character-service (container): `test_quest_title_grant.py` + `test_titles.py` — 45 passed
- [x] frontend container: `npx tsc --noEmit` — 0 errors; `npx vite build` — built
- [x] live (localhost, admin UI): quest 990026 — chose «Титул за задание» and «Титул за концовку» in the editor, saved,
      API shows `reward_title_id` on the quest and on ending stage 22; re-opened editor shows both selections; cleared both
      and saved -> null again (data restored). API: PUT with a non-existent title -> 422 «Титул за задание не найден».

Remaining risks (no blocker):
- A title whose two delivery attempts both fail is only logged (it is not in the «retry rewards» journal list).
- Grants are recorded as `is_custom=True` (same as an admin grant).

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-15 — PM: фича создана по запросу владельца (титулы как награда за задания и концовки)
[LOG] 2026-12-15 — Analyst: титулы — character-service (titles / character_titles, grant_title идемпотентен, уведомление send_title_unlocked_notification); internal-эндпоинта выдачи не было; награды заданий — по образцу тени (FEAT-228)
[LOG] 2026-12-15 — Architect: титул концовки ДОБАВЛЯЕТСЯ к титулу задания (не заменяет), один и тот же — один раз; доставка после коммита, 2 попытки; имена из общей таблицы titles; 422 на новые несуществующие ссылки
[LOG] 2026-12-15 — Backend Dev: character-service — POST /characters/internal/titles/grant; locations — миграция 078_quest_title_reward, проверка титулов при сохранении, выдача после сдачи (и в групповом задании), поля reward_titles игроку, пункт «Требует внимания» для удалённого титула
[LOG] 2026-12-15 — Frontend Dev: выбор титула в редакторе задания и у каждой концовки (TitleSelect теперь грузит все страницы титулов), фишка «Титул: …» в карточке, журнале, сдаче у НПС / доски, истории, сообщение о сдаче
[LOG] 2026-12-15 — QA: тесты test_quest_title_reward.py (locations) и test_quest_title_grant.py (character) написаны
[LOG] 2026-12-15 — QA: полный прогон locations — 4 «золотых» теста ждали словари без новых ключей titles / reward_titles; эталоны дополнены, перепрогон зелёный; character — 11594 passed
[LOG] 2026-12-15 — Reviewer: живая проверка на localhost — миграция 078 применилась; 422 на несуществующий титул задания и концовки; карточка у НПС показывает только титул задания; сдача через UI (персонаж 761) и через API (764) выдала оба титула, повторная сдача — 404, история и снимок содержат titles, уведомления «Вы получили новый титул: …» пришли; internal-эндпоинт идемпотентен, снаружи через nginx — 403; редактор показывает выбранные титулы и сохраняет снятие титула; журнал на 390px без горизонтальной прокрутки
[LOG] 2026-12-15 — Reviewer: обнаружен баг (fetchTitle с per_page=1000 при лимите 100), добавлен в ISSUES.md
[LOG] 2026-12-15 — Reviewer (независимое ревью): дифф проверен вручную — выдача после коммита, 2 попытки, идемпотентность, групповые задания, титул концовки добавляется, 422, «Требует внимания», миграция 078 (цепочка, длина id), internal-эндпоинт закрыт nginx (403). py_compile OK, pytest locations 698 passed, character 45 passed, tsc 0 ошибок, сборка OK; вживую выбор титулов в редакторе сохраняется и подгружается. Результат: PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Задания и концовки могут выдавать титул. Админ выбирает его в редакторе задания («Титул за задание») и у каждой концовки («Титул за концовку»); несуществующий титул — 422 с русским сообщением. Титул выдаётся после сдачи через новый внутренний эндпоинт character-service (идемпотентно, 2 попытки, сбой не теряет остальные награды), в групповом задании — каждому участнику; игрок получает обычное уведомление о титуле. Игрок видит «Титул: …» в карточке, журнале, сдаче и истории. Удалённый титул попадает в «Требует внимания».

Требует подтверждения владельца: титул концовки **добавляется** к титулу задания (а не заменяет его, как репутация/слава/тень). Варианты выбора награды (options) титулов не несут.
