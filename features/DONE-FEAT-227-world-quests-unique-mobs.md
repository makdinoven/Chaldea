# FEAT-227: Мировые квесты, уникальные мобы и репутация по концовкам

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-227-slug.md` → `DONE-FEAT-227-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Сюжетные квесты должны быть событиями мира, а не личными заданиями каждого игрока: «кто успел — тот и прошёл», и у этого есть последствия. Боссы и именные мобы (главарь банды, Тролль-матриарх) тоже единичны: убили — больше не появляются. Плюс два хвоста из наполнения Хопфенау: репутация, разная для разных концовок квеста, и фракция-заглушка «Красный Серп» (данные, не код).

Контекст: идёт наполнение страны Орос, пилотный край Хопфенау (FEAT-222..226 на проде). Набросок квестов: `D:\zdesyalyajitdudka\chaldea_demo_quests\hopfenau_quests_proposal.md` (вне репозитория). Расстановка мобов: `D:\zdesyalyajitdudka\chaldea_demo_quests\hopfenau_apply\`.

### Бизнес-правила (решения пользователя)
1. **Мировой квест** — флаг квеста «единственный в мире». Модель — **гонка**: взять могут многие (и одиночки, и отряды), побеждает первый, кто СДАЛ. После сдачи квест исчезает у всех (у жителей, на досках, в находках, в записках, предложения Летописца), а у тех, кто держал его активным, он проваливается с понятной причиной («Вас опередили: дело уже сделано»), без отката и без штрафа.
2. **Сюжетные квесты — мировые.** Ежедневные/повторяемые поручения досок — обычные (персональные). Флаг ставит автор квеста в админке.
3. **Провал мирового квеста** (время вышло, условие провала, отказ) у одного игрока — квест **остаётся/возвращается доступным другим**. Закрывается для мира только успешной сдачей.
4. **Последствия.** Мир помнит: какой мировой квест закрыт, кем (персонаж/отряд), когда и какой концовкой. Это доступно как условие для: реплик диалогов НПС, требований к взятию других квестов (открытие следующих звеньев мира), досок, находок. Пример: главаря убили по ветке Лотты → Лотта держит клуб, у неё новые реплики и квесты; по ветке стражи — клуб закрыт.
5. **Летопись мира.** Каждое закрытие мирового квеста и гибель уникального моба записываются (кто, когда, концовка) — для будущей газеты (см. память «Газета — позже»: историю хранить, отдельную ленту не делать).
6. **Уникальные мобы.** Все мобы ранга «босс» — уникальные по умолчанию; именные мобы (например, Главарь «БезКонечности») — уникальные по флагу в админке. Убитый уникальный моб больше никогда не появляется (ни респавном группы, ни шанс-спавном, ни ручным размещением без явного действия админа «воскресить/сбросить»). Гибель уникального моба — событие мира (летопись + условие для последствий).
7. **Квест на уникального моба**, если моба убил кто-то другой (без этого квеста или с ним, но не сдав), — квест не может быть выполнен; такие квесты должны закрываться для мира как «дело сделано другим» (или переходить в состояние, которое автор задаёт). Конкретику — предложить Архитектору.
8. **Репутация по концовкам.** У каждой концовки многоэтапного квеста можно задать свою прибавку/убавку репутации (и, если дёшево, славы) — сейчас концовка умеет только марки/опыт/предметы.
9. **«Красный Серп»** — фракция-заглушка, чтобы рейтинг уже работал. Это данные на проде через админку, кода не требует (если требует — сказать).

### UX / Пользовательский сценарий
1. Игрок видит у квеста пометку «Мировое событие» (или аналог) и понимает, что дело может сделать кто-то другой.
2. Два игрока взяли один мировой квест; первый сдал — второй получает уведомление «Вас опередили…», квест переезжает в «Проваленные» с этой причиной; у жителей/на досках квест больше не виден.
3. Игрок провалил мировой квест по времени — квест снова доступен другим (и ему самому — по обычным правилам отката).
4. Игроки убили Тролля-матриарха — логово больше не возрождается; на доске плакат снят; Эгения говорит о победе.
5. Админ видит в админке мировые квесты и уникальных мобов со статусом (открыт/закрыт кем и когда; жив/убит кем и когда) и может сбросить (для тестов/ивентов).

### Edge Cases
- Две сдачи мирового квеста одновременно — побеждает ровно одна (атомарно), вторая получает «Вас опередили».
- Отряд сдаёт мировой групповой квест — победитель весь отряд.
- Уникального моба убили, пока кто-то держит квест «убить его» — квест закрывается/проваливается по правилу п.7.
- Мировой квест в цепочке: следующее звено открывается всем (мировое) или только победителю — Архитектору предложить, вероятно настраиваемо.
- Уникальный моб в группе (логово): группа после гибели босса больше не возрождается целиком или возрождается без босса — предложить.
- Ежедневные/повторяемые квесты не могут быть мировыми (валидация).

### Вопросы к пользователю (если есть)
- [x] Гонка или бронь? → Ответ: гонка.
- [x] Какие квесты мировые? → Ответ: сюжетные.
- [x] Провал мирового квеста? → Ответ: возвращается другим.
- [x] Боссы? → Ответ: все боссы единичны; убитый главарь банды больше не появляется.
- [x] Кто ещё уникален, кроме боссов? → Ответ: Главарь «БезКонечности» (шаблон 252), Мелюзина (140), Элитная флибустьерша (240) — флаг «уникальный». Вильдерманн (198), Дюллахан (145), Вервольф-охотница (155) — остаются видами с респавном. Плакаты «Разыскивается» на уникальных мобов = мировые квесты; на виды — повторяемые/ежедневные/еженедельные.
- [x] Уникальный моб — только одна живая копия одновременно (шанс-спавн, ручной спавн, вызов из диалога отказываются, пока он жив где-то)? → Ответ: да.
- [x] Цель мирового квеста (первый этап) убили посторонние? → Ответ: квест закрывается для мира как «дело сделано другими» (без награды победителю, в летописи — убийцы). Если цель только на позднем этапе — квест остаётся открытым, держатели на этом этапе проваливаются «Цель уничтожена другими».
- [x] Репутация/слава концовки — заменяет или добавляется? → Ответ: заменяет значения задания (пусто = как у задания).
- [x] Объявлять победу в мировом квесте всем? → Ответ: нет — только проигравшим «Вас опередили» + запись в летописи (будущая газета).
- [x] Новый тип квеста? → Ответ: добавить **еженедельный** тип рядом с ежедневным/повторяемым — сброс раз в неделю, граница понедельник 03:00 МСК (= понедельник 00:00 UTC, как у ежедневных 03:00 МСК). Еженедельный не может быть мировым. Охватить: модель/валидация, логика взятия/повтора, фильтр и подписи в журнале («Еженедельное», «Можно взять снова: …»), вариант в админ-редакторе, тесты.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### 2.1 Affected services

| Service | Why | Key files |
|---|---|---|
| locations-service (owner of the quest system) | world flag, closure race, fail reasons, visibility filters, requirement kinds, chronicle, ending rep/fame, weekly type, admin world endpoints | `models.py` (Quest 552, QuestStage 630, CharacterQuest 714, QuestPartyRun 863, QuestAssignment 772), `crud.py` (`_take_block` 9274, `accept_preflight`/`accept_quest` 9389/9412, `_quest_cards` 8930, `active_board_quests` 9099, `_completed_blocks` 8888, `quest_day_start` 6327, `complete_quest_record` 10044, `process_quest_event_batch` 10403), `main.py` (`complete_quest` 5063, `_after_quest_completion`, `_finish_party_turn_in`, `_apply_quest_reputation` 4825, `_apply_quest_fame` 4872), `quest_failure.py`, `quest_requirements.py`, `quest_sources.py`, `quest_assign.py`, `quest_notify.py`, `schemas.py` (DIALOGUE_CONDITION_KINDS 1045, FAIL_CONDITION_KINDS 1059) |
| character-service (owner of mobs) | unique flag, death record, respawn/spawn guards, admin list/reset, nudge to locations | `models.py` (MobTemplate 238, ActiveMob 320, MobPack/ActiveMobPack 363–405), `crud.py` (`try_spawn_at_location` 1981, `get_mobs_at_location` 2098, `place_pack_on_location` 2287, `_respawn_pack` 2352, `get_packs_at_location` 2378, `update_active_mob_status` 2750, `_rollup_pack_status` 2781), `main.py` (`/internal/mobs/spawn` 3946, `/admin/active-mobs/spawn` 3976, `/internal/active-mob-status/{id}` 4351, dungeon spawn 4490) |
| battle-service | pass `battle_id` + killers with the mob death report | `main.py` `_distribute_pve_rewards` 481 (PUT `active-mob-status` at ~541) |
| frontend | admin: quest editor, stage/ending editor, condition editors, mob template form, new «Мир» admin page; player: world badge, new fail reasons, weekly labels | `AdminNpcsPage/QuestEditor.tsx`, `QuestStagesEditor.tsx`, `QuestConditionListEditor.tsx`, `DialogueOptionLogicEditor.tsx`, `Admin/MobsPage/AdminMobTemplateForm.tsx`, `MobRow.tsx`, `ProfilePage/QuestsTab/*`, `pages/LocationPage/QuestOfferCard.tsx`, `NpcQuestsModal.tsx`, `types/quests.ts`, `api/mobs.ts` |
| user-service | none — existing permissions `quests:progress` (migration 0036) and `mobs:manage` (0015) are reused | — |

### 2.2 Current state — quests

* `quests.quest_type` is a free `VARCHAR(50)`; values in use: `standard`, `daily`, `repeatable`. **There is no backend validation of the value** (schemas just `str`). Daily logic: `crud._completed_blocks` (repeatable never blocks, daily blocks only within the current UTC day, `quest_day_start` = 00:00 UTC = 03:00 MSK), `next_quest_day_start` feeds `available_again_at` in `_quest_cards` (8986), `MSG_DAILY_DONE_TODAY` in `_take_block` (9310). Frontend: `QUEST_TYPES` in QuestEditor.tsx:339, `TYPE_FILTERS` in QuestsTab.tsx:62, labels/colours in questModel.ts:190–204.
* **Turn-in** (`main.complete_quest`): refresh → `check_quest_completable` → place / reward choice → XP multiplier HTTP → party prep → timed reservation `reserve_turn_in` (commits) → collect-item take via inventory HTTP (committed marker `mark_collect_take_started`, BEFORE the completion) → conditional claim `complete_quest_record` (`UPDATE … WHERE status='active'`) + gold + grants + XP in ONE commit → `_after_quest_completion` (items, reputation, fame, faction points, stats, chain progress, unlock notifications). Party: `_finish_party_turn_in` claims the run row (`quest_party_runs` active→completed) then every active participant row, one commit.
  * Consequence for the world race: the claim must live in the completion commit, but the collect-item take happens before it (HTTP, committed). Without a reservation, two concurrent turn-ins could both lose their collected items while only one wins.
* **Failure engine** (`quest_failure.py`): `fail_rows(session, cq_ids, reason, text)` is the single claim (`active → failed`), closes empty party runs, returns dicts for `quest_notify.notify_failures`. Reasons are `VARCHAR(20)`; `PENALISING_REASONS` drive retake cooldown / `fail_is_final`; `party_left`/`party_disbanded` are non-penalising. `refresh_character` (lazy, every player path) and `sweep_once` (60 s background loop) evaluate expiry + fail conditions. Fail conditions = any-of records of `FAIL_CONDITION_KINDS` on the quest and the current stage.
* **Requirements** (`quest_requirements.py`): typed records evaluated via `RequirementContext` (lazy per-kind cache). Take requirements are built ONLY from quest columns + `quest_prerequisites` (`quest_requirements()` adapter): there is **no stored free-form take-condition list on a quest**. Dialogue options (`conditions`) and boards (`access_conditions`) store JSON records of `DIALOGUE_CONDITION_KINDS`. `npc_dead` already reads a character-service column (`characters.npc_status`) directly from the shared DB — precedent for reading `mob_templates` / a death table.
* **Visibility points** that filter `quests.is_active` (each must also hide a closed world quest): NPC list `get_available_quests_for_npc` (crud 8916), boards `active_board_quests` (9106), readable items `quest_sources.py` 80/90, place discoveries `quest_sources.py` 302, GM offers `quest_assign.py` 130/278/289/310, unlock notifications `quest_notify.py` 298, `accept_preflight`/`accept_quest` (9398/9437), board-take path main.py 1234.
* **Chains**: `quest_prerequisites` = per-character «quest_completed» (only the winner/winning party have a completed row of a world quest).
* **Ending rewards**: `quest_stages` has `reward_currency / reward_exp / reward_items` added to totals at turn-in (`crud.ending_ref`, `ending_bonus_items`). Reputation: `quests.reputation_reward` (NULL = +10 default) sent once after commit with idempotency key `quest_reward:cq:{cq}`; fame: `quests.fame_reward` with key `fame:quest:cq:{cq}`. Both keys are per character-quest, so a SECOND call for the ending would be dropped as a duplicate → ending values must be folded into the single call. character-service accepts reputation `delta` in ±2000, fame `points` 0..1000 (no negative fame).
* **GM offers** (`quest_assignments`): statuses offered/accepted/declined/revoked/failed_to_assign; `revoked_by_user_id` nullable.

### 2.3 Current state — mobs

* `mob_templates.tier` ENUM('normal','elite','boss') (existing — no ENUM change needed). Respawn: per template (`respawn_enabled/seconds`, standalone mobs only) and per pack (`mob_packs.respawn_*`, whole pack when all members dead; `_respawn_pack` deletes members and re-spawns every `MobPackMember` × quantity). Lazy respawn runs in `get_mobs_at_location` / `get_packs_at_location`. Chance spawns: `try_spawn_at_location` per `location_mob_spawns` rule (`max_active` per location).
* `active_mobs.spawn_type` ENUM('random','manual','dungeon'). **Every programmatic system spawns with `'dungeon'`**: dungeons (`/internal/dungeon-mobs/spawn`, generator picks bosses from the boss pool), caravan raids (`caravan_raid_crud.SPAWN_TYPE`), sea raids / sea monsters & storms (`sea_raid_crud`, `sea_boarding` — FEAT-214/215/217). `'manual'` = admin spawn, pack placement/respawn, NPC dialogue `start_battle` (`/internal/mobs/spawn`, FEAT-218 R14). `'random'` = chance spawns. Seasonal «Крампус»: **no code reference found** — it is data (a manually placed template); if it must recur, the admin switches its unique flag off.
* **Death path**: battle-service `_distribute_pve_rewards` → `PUT /characters/internal/active-mob-status/{mob_char_id}` `{"status":"dead"}` (no battle id / killers today; the NPC death route already receives `battle_id` + `killer_character_ids` — pattern to mirror) → `crud.update_active_mob_status` sets killed_at, respawn_at, pack rollup, commit. Quest kill progress travels separately: battle-service `_send_quest_events` → `POST /locations/quests/internal/auto-progress/batch` (`kill_mob`, `target_id = mob_template_id`, `meta.group_ref`), idempotent by `source_key = battle:{id}`. **No ordering guarantee** between the death PUT and the quest batch.
* Bestiary: `mob_kills` (unique per character+template) — not a death history.

### 2.4 Risks found

1. Collect-item take before the claim (see 2.2) → needs a world turn-in reservation.
2. Accept vs. closure race: an accept that read «open» can commit right after the closure's fail pass → needs a lazy safety net in `refresh_character` / sweep.
3. Death report vs. quest batch ordering → handlers must exclude the killers (read from the death record), never rely on progress rows.
4. Hard-coding template ids (252/140/240) in a migration is unsafe: local ids differ from prod.
5. `quest_type` has no validation today; adding `weekly` must not reject existing rows/values.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Questions for the owner (with recommended defaults — the design below uses the defaults)

1. **One living copy of a unique mob.** Should a unique mob exist only once at a time (chance spawn / admin spawn / NPC-dialogue «вызвать на бой» refused while it is alive somewhere)? **Default: yes** — a unique creature is one creature; dialogue bosses must not be placed in a lair at the same time.
2. **World quest whose target was killed by outsiders.** If a unique mob that a world quest asks to kill (on its first stage / stageless) is killed by people who do NOT hold the quest — **default: the world quest closes for the world as «дело сделано другими»** (no winner reward, chronicle entry names the killers). If the kill is only on a later stage/branch, the quest stays open (other branches may still be possible); holders standing on that stage fail with «Цель уничтожена другими».
3. **Ending reputation: override or add?** **Default: override** — a filled «репутация за концовку» replaces the quest-level reputation for that ending (can be negative); empty = the quest value. Same for fame (0..1000, fame can't go negative).
4. **Announce a world-quest win to everybody?** **Default: no** — only the losers get «Вас опередили»; the event goes to the chronicle (future newspaper).

### 3.1 Concepts

* **World quest** = `quests.is_world = 1`. Only `quest_type = 'standard'` (422 for daily / weekly / repeatable). Lifecycle in `world_quest_states`: `open → reserved → closed` (reserved = a turn-in is in flight, TTL 120 s). Closed by `turn_in` (winner = character or party run), `target_gone` (unique target killed by outsiders, §3.5) or `admin`. `quests.world_closed_at` is a denormalised marker that every listing filters on.
* **Gone quest** (hidden everywhere, take refused with 409): `world_closed_at IS NOT NULL`, OR its stageless/first-stage objectives contain a `kill_mob` whose `target_id` is a **dead unique template** (applies to world AND ordinary quests — a poster for a dead boss disappears).
* **Unique mob** = `mob_templates.is_unique = 1`. Uniqueness applies only to non-`dungeon` spawns: dungeons, caravan/sea raids, sea monsters spawn as `'dungeon'` and ignore the flag entirely (their deaths are not world events). So the default «all bosses unique» is safe for those systems — nothing to exclude.
* **World memory**: `world_quest_states` (current state per world quest) + character-service `unique_mob_deaths` (truth about deaths, with reset history) + locations-service `world_events` (append-only chronicle for the newspaper).
* **Chains**: two author tools, both supported: (a) `quest_prerequisites` / `quest_completed` → next link opens **only for the winner(s)**; (b) new `quests.take_conditions` with `world_quest_closed` / `world_quest_ending` / `unique_mob_dead` → next link opens **for everyone** after the world event. Recommended for the Хопфенау storyline: (b).

### 3.2 DB changes

**locations-service — migration `072_world_quests`** (revision id `072_world_quests`, down `071_riddle_attempts`):

```sql
ALTER TABLE quests
  ADD COLUMN is_world TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN world_closed_at DATETIME NULL,
  ADD COLUMN take_conditions JSON NULL;            -- all-of records {kind, ...params, not}, <= 10
ALTER TABLE quest_stages
  ADD COLUMN reward_reputation INT NULL,           -- ending only; NULL = quest value; -2000..2000
  ADD COLUMN reward_fame INT NULL;                 -- ending only; NULL = quest value; 0..1000

CREATE TABLE world_quest_states (
  quest_id BIGINT NOT NULL PRIMARY KEY,            -- PK doubles as the FK index
  status VARCHAR(10) NOT NULL DEFAULT 'open',      -- open | reserved | closed
  reserved_cq_id BIGINT NULL, reserved_at DATETIME NULL,
  closed_at DATETIME NULL,
  closed_by VARCHAR(12) NULL,                      -- turn_in | target_gone | admin
  winner_character_id INT NULL, winner_character_quest_id BIGINT NULL,
  winner_party_run_id BIGINT NULL,                 -- no FK (history)
  ending_stage_id BIGINT NULL, ending_title VARCHAR(100) NULL,  -- snapshot
  CONSTRAINT fk_wqs_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE CASCADE,
  INDEX ix_wqs_status (status)
);

CREATE TABLE world_events (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  event_type VARCHAR(30) NOT NULL,     -- world_quest_closed | world_quest_reset | unique_mob_killed | unique_mob_reset
  source_key VARCHAR(128) NOT NULL,    -- idempotency, e.g. wq_close:{quest}:{closed_at}, unique_mob_death:{death_id}
  quest_id BIGINT NULL, quest_title VARCHAR(255) NULL,         -- no FK: the chronicle outlives the quest
  mob_template_id INT NULL, mob_name VARCHAR(100) NULL,
  character_id INT NULL, character_name VARCHAR(255) NULL,    -- winner / first killer (snapshot)
  participant_ids JSON NULL,           -- party winners / all killers
  party_run_id BIGINT NULL, ending_stage_id BIGINT NULL, ending_title VARCHAR(100) NULL,
  location_id BIGINT NULL, closed_by VARCHAR(12) NULL, actor_user_id INT NULL,
  created_at DATETIME NOT NULL,
  UNIQUE KEY uq_world_events_source (source_key),
  INDEX ix_we_created (created_at), INDEX ix_we_type_created (event_type, created_at),
  INDEX ix_we_quest (quest_id), INDEX ix_we_mob (mob_template_id)
);
```
Rollback: drop the two tables and the five columns. No data backfill (no world quests exist yet). `weekly` needs no DDL (`quest_type` is VARCHAR).

**character-service — migration `058_unique_mobs`** (down `057_guild_marks_daily_cap`):

```sql
ALTER TABLE mob_templates ADD COLUMN is_unique TINYINT(1) NOT NULL DEFAULT 0;
UPDATE mob_templates SET is_unique = 1 WHERE tier = 'boss';

CREATE TABLE unique_mob_deaths (
  id INT AUTO_INCREMENT PRIMARY KEY,
  mob_template_id INT NOT NULL,
  active_mob_id INT NULL, mob_character_id INT NULL,     -- no FK (rows are deleted on despawn)
  location_id BIGINT NULL, battle_id INT NULL,
  killer_character_ids JSON NULL,                        -- players of the winning side
  killed_at DATETIME NOT NULL,
  reset_at DATETIME NULL, reset_by_user_id INT NULL,
  open_slot TINYINT GENERATED ALWAYS AS (CASE WHEN reset_at IS NULL THEN 1 ELSE NULL END) STORED,
  CONSTRAINT fk_umd_template FOREIGN KEY (mob_template_id) REFERENCES mob_templates(id) ON DELETE CASCADE,
  INDEX ix_umd_template (mob_template_id),
  UNIQUE KEY uq_umd_open (mob_template_id, open_slot),  -- at most one un-reset death per template
  INDEX ix_umd_killed (killed_at)
);
```
Same generated-column + UNIQUE pattern as `character_quests.active_slot` / `quest_assignments.open_slot`. **Templates 252 / 140 / 240 are NOT set by the migration** (ids differ between local and prod): PM flips «Уникальный» on prod via the admin form after deploy (data step, listed in §3.11).

### 3.3 World-quest race (locations-service, new module `quest_world.py`)

Raw-SQL module like `quest_failure.py` (no crud import; crud/main import it).

* `ensure_state(session, quest_id)` — called by admin create/update when `is_world` becomes 1 (INSERT if missing; no dialect-specific upsert needed at runtime).
* **Reserve** (in `complete_quest`, after all refusals that change nothing — place, reward choice, completable check, party prep — and BEFORE `reserve_turn_in` and the collect-item take), committed:
  ```sql
  UPDATE world_quest_states SET status='reserved', reserved_cq_id=:cq, reserved_at=:now
   WHERE quest_id=:q AND (status='open'
         OR (status='reserved' AND (reserved_cq_id=:cq OR reserved_at < :now - 120s)))
  ```
  rowcount 0 → read the state: `closed` → fail own row(s) via `fail_rows(..., REASON_WORLD_CLOSED)`, commit, notify, **409 «Вас опередили: дело уже сделано»**; `reserved` by another → **409 «Это дело сейчас сдаёт другой игрок — попробуйте через минуту»** (nothing changes). Party quest: `:cq` = the caller's row (one reservation per run).
* Every HTTPException raised after the reservation releases it (`UPDATE … SET status='open', reserved_cq_id=NULL WHERE quest_id=:q AND status='reserved' AND reserved_cq_id=:cq`, own commit) — implemented as a `try/except HTTPException` wrapper around the remainder of the handler; a crash is covered by the 120 s TTL.
* **Close** inside the completion transaction (solo: right after `complete_quest_record`; party: right after the run claim in `_finish_party_turn_in`):
  ```sql
  UPDATE world_quest_states SET status='closed', closed_at=:now, closed_by='turn_in',
         winner_character_id=:char, winner_character_quest_id=:cq, winner_party_run_id=:run,
         ending_stage_id=:stage, ending_title=:title, reserved_cq_id=NULL, reserved_at=NULL
   WHERE quest_id=:q AND status <> 'closed'
  ```
  + `UPDATE quests SET world_closed_at=:now WHERE id=:q` + INSERT `world_events` (`world_quest_closed`, `source_key = wq_close:{quest}:{cq}`), all in the same commit as the payout. rowcount 0 → rollback (nothing paid) → fail own row → 409 «Вас опередили…». Exactly one turn-in commits the close — this is the atomic guarantee; the reservation only protects collected items.
* **After the commit** (`_after_quest_completion` for the winner only — new helper `quest_world.after_close(quest_id)`):
  1. `fail_rows` every remaining `active` row of the quest with `REASON_WORLD_CLOSED`, text «Вас опередили: дело уже сделано» (party runs close via the existing path);
  2. open GM offers of the quest → `status='revoked'`, `fail_reason='Дело уже сделано'`, `revoked_by_user_id=NULL`;
  3. commit, `quest_notify.notify_failures(failures)` (existing message «Задание «X» провалено: Вас опередили: дело уже сделано»; no cooldown sentence since the reason is non-penalising).
* **Safety nets**: `quest_failure.refresh_character` and `sweep_once` also fail active rows whose quest has `world_closed_at IS NOT NULL` (one indexed join; covers the accept-vs-close window and a crash between commit and step 1).
* **Failure / abandon of a world quest** do nothing to the world state (requirement 3). The holder's own retake follows the usual cooldown rules.
* New fail reasons in `quest_failure.py` (≤ 20 chars, both **non-penalising**, i.e. not in `PENALISING_REASONS`): `world_closed` («Вас опередили: дело уже сделано»), `target_gone` («Цель уничтожена другими»).

### 3.4 Visibility («quest disappears everywhere»)

`quest_world.gone_filter()` (SQL fragment / ORM clause `Quest.world_closed_at.is_(None)`) + `quest_world.dead_target_quest_ids(session, quest_ids)` (quests whose stageless/first-stage `kill_mob` targets a template with an open `unique_mob_deaths` row). Applied at every point listed in §2.2: NPC quest list, boards (+ wanted posters), readable items (`/quests/readable-items`, `/quests/items/{id}/read` → «Это дело уже сделано», nothing consumed), place discoveries (no «вы что-то заметили» push, not listed), GM offers list (hidden) and `/admin/quests/{id}/assign` (409 «Мировое задание уже закрыто» — even with «игнорировать требования»), unlock notifications, `accept_preflight` / `accept_quest` / item-take / discovery-take → **409 «Это дело уже сделано»** (dead target: «Цель уже уничтожена»). Already-accepted rows are handled by §3.3/§3.5, not by visibility. Admin lists still show the quest (with state).

### 3.5 Unique mobs (character-service) and their death as a world event

* **Death recording** — `crud.update_active_mob_status(db, character_id, 'dead', battle_id=None, killer_character_ids=None)`: if the mob's template `is_unique` and `spawn_type != 'dungeon'`: INSERT `unique_mob_deaths` in the same commit (IntegrityError on `uq_umd_open` = already dead → ignore, still commit the status); never set `respawn_at` for that mob. Returns the new death id. The route `PUT /internal/active-mob-status/{id}` gets optional `battle_id`, `killer_character_ids` (additive; old callers keep working, killers then NULL).
* **battle-service**: `_distribute_pve_rewards` sends `{"status":"dead","battle_id":…, "killer_character_ids": winner_char_ids}` (winner_char_ids already computed there; the battle id is passed into the function).
* **Nudge**: after its commit character-service calls `POST {LOCATIONS}/locations/quests/internal/world/unique-mob-sync {"death_id": N}` (X-Internal-Token, 5 s, errors logged). Payload is only the id — locations-service reads the row from the shared DB (truth) → no trust in payload, natural idempotency.
* **Respawn / spawn guards** (all in character-service, «dead-unique» = template with an open death row; «alive-unique» = a non-dungeon active mob of the template with status alive/in_battle anywhere):
  * standalone respawn (`get_mobs_at_location` lazy pass): never revive a dead-unique template's mob (its respawn_at is NULL anyway; also guard old rows with a filter);
  * chance spawn `try_spawn_at_location`: skip rules whose template is dead-unique or alive-unique;
  * pack respawn `_respawn_pack`: spawn members except dead-unique templates; a unique member is spawned at most once (quantity capped at 1 for unique templates) and skipped if alive-unique elsewhere; if nothing would be spawned → keep the pack `dead` with `respawn_at = NULL` (not rebuilt; admin sees it in the monitor);
  * `place_pack_on_location` (admin), `POST /admin/active-mobs/spawn` (admin), `POST /internal/mobs/spawn` (dialogue start_battle): **409** «Уникальный моб «X» убит — сбросьте его в разделе «Мир», чтобы вернуть» / «Уникальный моб «X» уже есть в мире»; locations-service's dialogue start_battle already surfaces a non-2xx from that call as a dialogue error — the dev verifies the text reaches the player;
  * `'dungeon'` spawns: unchanged, flag ignored.
* **locations-service handler** `quest_world.sync_unique_death(session, death_id)` (internal route + sweep reconciliation):
  1. read the death row (+ template name, killers' names); if `reset_at IS NULL`: INSERT `world_events` `unique_mob_killed` with `source_key = unique_mob_death:{id}` — duplicate key → already processed, stop (idempotent). If `reset_at` is set: INSERT `unique_mob_reset` with `unique_mob_reset:{id}` (same idempotency).
  2. For a fresh death: active rows that have an **incomplete** progress row of a `kill_mob` objective with `target_id = template` on their **current** stage (or stageless), whose character is NOT a killer and whose party run contains no killer → `fail_rows(..., REASON_TARGET_GONE, «Цель уничтожена другими»)`.
  3. World quests (open) whose stageless/first-stage objectives contain that `kill_mob`: if no active row remains → close them: `closed_by='target_gone'`, winner_character_id = first killer (info only, no reward), `world_closed_at`, chronicle `world_quest_closed` (closed_by = target_gone). If a killer still holds the quest → stays open (they turn in normally and win).
  4. commit, notify failures.
* **Later stages**: `refresh_character` (and the sweep, via the fail-check pass) handles a row that ENTERS a stage with a `kill_mob` on a dead-unique template: character among the death's killers → mark that progress row completed (he did it); otherwise → fail `target_gone`.
* **Sweep reconciliation** (in `quest_failure.sweep_once`, cheap): death rows without a matching `unique_mob_death:{id}` (or, for reset rows, `unique_mob_reset:{id}`) event → `sync_unique_death`. Guarantees the world event even if the nudge was lost.
* **Admin reset** (character-service): `POST /characters/admin/unique-mobs/{template_id}/reset` → `reset_at=now, reset_by_user_id` on the open death row (409 «Моб жив» if none) → nudge the same sync endpoint. The mob is NOT auto-placed — the admin places/spawns it again (packs: the next `place`). Quests failed with `target_gone` stay failed (history).

### 3.6 New requirement kinds (locations-service `quest_requirements.py`)

| kind | params | met when | texts (positive / `not`) |
|---|---|---|---|
| `world_quest_closed` | `{quest_id}` | `world_quest_states.status='closed'` (any closed_by) | «свершилось: «{quest}»» / «ещё не свершилось: «{quest}»» |
| `world_quest_ending` | `{quest_id, stage_id}` | closed by `turn_in` with that `ending_stage_id` | ««{quest}» завершилось: «{ending}»» / ««{quest}» завершилось не так» |
| `unique_mob_dead` | `{mob_template_id}` | open `unique_mob_deaths` row | «повержен «{name}»» / ««{name}» ещё жив» |

* Faction quests → «секретное событие» (same rule as `quest_*` kinds). Deleted quest/stage/template → broken = unmet (existing `_broken`). Each kind = one batched read per context (`prefetch`).
* Allowed in: dialogue option conditions + board access conditions (add to `DIALOGUE_CONDITION_KINDS` in `quest_requirements.py` AND `schemas.py`), fail conditions (`FAIL_CONDITION_KINDS`; world kinds — NOT in `FAIL_PERSONAL_KINDS`), and the new **`quests.take_conditions`** (all-of, ≤ 10, kinds = `DIALOGUE_CONDITION_KINDS`). `take_conditions` join `quest_requirements(quest, …)` → they gate accept («Нужно: …»), NPC/board lists (locked state), readable items, and place discoveries (`discovery_hidden_until_met` already keys on the quest requirements). Reference validation reuses `_validate_condition_refs` (+ a template-exists check for `unique_mob_dead`). Delete guards: `guard_quest_deletion` / `guard_stage_deletion` must also scan `take_conditions` (same as dialogue references).

### 3.7 Per-ending reputation and fame

* `quest_stages.reward_reputation` (−2000..2000, NULL) and `reward_fame` (0..1000, NULL), accepted only on ending stages (422 «Репутация/слава концовки задаётся только у концовки» otherwise).
* At turn-in: `rep_delta = ending.reward_reputation if not None else quest.reputation_reward`; `fame = ending.reward_fame if not None else quest.fame_reward`. Region and idempotency keys unchanged (`quest_reward:cq:{cq}`, `fame:quest:cq:{cq}`) — one call each, as today; party: per participant as today. `ending_ref` / `reward_snapshot` add `reputation` / `fame` for the history view.
* Note: `rep_delta == 0` must skip the call (existing `!= 0` check — keep it using the resolved value).

### 3.8 Weekly quests

* `QUEST_TYPE_WEEKLY = "weekly"`; `quest_week_start(now) = quest_day_start(now) - timedelta(days=now.weekday())` (Monday 00:00 UTC = 03:00 MSK); `next_quest_week_start`.
* `_completed_blocks`: weekly blocks iff `last_completed >= quest_week_start`. `_take_block`: `MSG_WEEKLY_DONE = "Задание уже выполнено на этой неделе, приходите в понедельник после 03:00 МСК"`. `_quest_cards` / board cards / history: `available_again_at = next_quest_week_start` for weekly (generalise the daily branch). grep every `QUEST_TYPE_DAILY` use (crud 8893, 8986, 9310 + history) and treat weekly alongside.
* Validation (create/update): `quest_type ∈ {standard, daily, repeatable, weekly}` — 422 «Неизвестный тип задания». Verify first on dev DB that no other value exists (`SELECT DISTINCT quest_type FROM quests`); if one does, include it in the allowed set.
* `is_world` only with `standard` (422 «Мировым может быть только обычное задание (не ежедневное, не еженедельное, не повторяемое)»). Changing the type of a world quest → same 422. The existing repeatable-switch guard (crud 8150) is reviewed for weekly.

### 3.9 API contracts

**locations-service** (all under `/locations`):

| Method / path | Auth | Request → Response |
|---|---|---|
| `POST /admin/quests`, `PUT /admin/quests/{id}` (changed) | `get_admin_user` | + `is_world: bool`, `take_conditions: [record] \| null`, stages[] + `reward_reputation`, `reward_fame`; `quest_type` may be `weekly`. `QuestRead`/`QuestListItem` + `is_world`, `world_state: {status, closed_at, closed_by, winner_name, ending_title} \| null` |
| `GET /admin/world/quests?status=open\|closed\|all&page=` | `get_admin_user` | `{items:[{quest_id, title, status, closed_at, closed_by, winner:{character_id,name}\|null, party_member_names:[], ending:{stage_id,title}\|null, active_holders:int}], total}` |
| `POST /admin/world/quests/{quest_id}/reset` | `require_permission("quests:progress")` | → state `open`, `world_closed_at=NULL`, chronicle `world_quest_reset` (actor). 404 not a world quest, 409 already open |
| `GET /admin/world/events?type=&page=` | `get_admin_user` | paged chronicle `{items:[{id,event_type,created_at,quest_title,mob_name,character_name,participant_names,ending_title,closed_by,location_name}], total}` |
| `POST /quests/internal/world/unique-mob-sync` | `verify_internal_token` | `{death_id:int}` → `{ok, processed:bool}` (idempotent) |
| player cards (NPC list, board notes, readable item view, discoveries, GM offers, journal active/completed/failed) | existing | + `is_world: bool`; failed rows already carry `fail_reason`/`fail_text` (new values `world_closed`, `target_gone`); weekly `available_again_at` |
| `POST /quests/{id}/complete` (changed) | existing | new 409s: «Вас опередили: дело уже сделано», «Это дело сейчас сдаёт другой игрок — попробуйте через минуту» |

**character-service** (under `/characters`):

| Method / path | Auth | Request → Response |
|---|---|---|
| mob template create/update/read (changed) | `mobs:manage` | + `is_unique: bool` (create default: `true` when tier=`boss`, else `false`); read + `unique_state: {dead:bool, killed_at, killer_names}` |
| `GET /admin/unique-mobs?status=alive\|dead\|all` | `require_permission("mobs:manage")` | `[{template_id, name, tier, avatar, status:'alive'\|'dead'\|'absent', alive_at_location:{id,name}\|null, killed_at, killers:[{id,name}], battle_id, death_location:{id,name}\|null}]` |
| `POST /admin/unique-mobs/{template_id}/reset` | `require_permission("mobs:manage")` | → `{ok}`; 404 not unique, 409 «Моб жив» |
| `PUT /internal/active-mob-status/{id}` (changed, additive) | internal | + `battle_id?: int`, `killer_character_ids?: int[]` |
| `POST /admin/active-mobs/spawn`, pack place, `POST /internal/mobs/spawn` (changed) | existing | new 409s (§3.5) |

**character-service contract notes (Backend Dev, tasks #1/#2 — refinements, no breaking change):**
* `PUT /internal/active-mob-status/{id}` response is now `{ok, status, unique_death_id: int|null}` (additive). The nudge to `unique-mob-sync` runs as a FastAPI background task after the response (never delays battle-service's 5 s call).
* `POST /internal/mobs/spawn` (dialogue) 409 details are **player-facing**: «Противник «X» уже повержен» / «Противник «X» сейчас в другом месте» (the admin texts mention the admin «Мир» page, wrong for a player). Admin spawn + pack place keep «Уникальный моб «X» убит — сбросьте его в разделе «Мир», чтобы вернуть» / «Уникальный моб «X» уже есть в мире».
* `GET /admin/unique-mobs`: rows also carry `is_unique: bool`; the list includes unique templates **and** templates whose flag was switched off while they still hold an open death row (so they can be reset). Filter `alive` = not dead (`alive` + `absent`), `dead` = dead only, unknown filter → 422.
* `POST /admin/unique-mobs/{id}/reset`: 404 «Шаблон моба не найден» / «Моб не уникальный» (flag off and no open death), 409 «Моб жив»; a template with the flag off but an open death CAN be reset.
* Mob template `PUT`: `is_unique: null` = unchanged. List items + detail carry `is_unique` and `unique_state: {dead, killed_at, killer_names}`; create/update responses carry `is_unique`.
* For locations-service: open death rows are NOT filtered by `mob_templates.is_unique` on the character side (a death stays open until reset even if the flag is switched off) — locations' «dead unique target» check should key on the open `unique_mob_deaths` row, as §3.4 says.
* battle-service `killer_character_ids` = `winner_char_ids` (alive members of the winning team — the same set that gets rewards and quest kill credit), as §3.5 says.

**locations-service contract notes (Backend Dev, tasks #3/#4 — refinements, no breaking change):**
* `GET /admin/world/quests` and `GET /admin/world/events` also accept `page_size` (default 20, max 100); `type` is validated against the four event types (422 otherwise). Event items additionally carry `quest_id` and `mob_template_id`.
* `POST /admin/world/quests/{id}/reset` → `{ok, quest_id, status: "open"}`. Rows failed by the close stay failed (history), only the quest re-opens.
* Admin `QuestRead` also returns `take_conditions` (as stored); `QuestStageRead` + `reward_reputation`, `reward_fame`; the turn-in `ending` (and the history ending) + `reputation`, `fame` — present only when the ending sets its own value (absent/null = the quest's).
* Unknown `quest_type` on save → 422 «Неизвестный тип задания» (only when the type is set/changed — an unchanged unknown stored value is tolerated; local DB has only `standard`/`repeatable`). World + non-standard type → 422 «Мировым может быть только обычное задание…». Ending reputation/fame on a non-ending stage → 422.
* 409 texts: take of a closed world quest «Это дело уже сделано»; take of a quest whose first target (unique) is dead «Цель уже уничтожена»; GM assign of a closed world quest «Мировое задание уже закрыто» (dead-target quest → «Цель уже уничтожена»).
* Visibility: a quest gone for the world stays visible ONLY to a character still holding it (a killer may still turn it in). Reading a note of a gone quest still works (`quest: null` in the read view).
* Killer side of a unique death: the dead-target rule marks the killers' unfinished `kill_mob` objective of that template **completed** (and advances stages) — in the sync and in the safety nets — even when the battle's own kill credit got lost. Stage transitions from this path are not notified (the journal shows them).
* Requirement texts (`met` flags the truth): «свершилось: «Квест»», ««Квест» завершилось: «Концовка»», «повержен «Моб»»; with `not` the texts are «ещё не свершилось: «Квест»» / ««Квест» завершилось не так» / ««Моб» ещё жив». A faction quest → «секретное событие». A missing table (`unique_mob_deaths` before character 058) reads as «nobody is dead» / «open».

### 3.10 Security

* No new RBAC permissions: resets reuse `quests:progress` and `mobs:manage`; reads use `get_admin_user`. → `test_rbac_permissions.py` needs no new seed section (state it in the review). Admin auto-gets both.
* Internal sync route behind `verify_internal_token` and the `/quests/internal/` prefix (nginx already 403s `internal` paths — dev to confirm the prefix pattern matches the existing auto-progress route).
* All SQL parameterised; reset endpoints record `actor_user_id`. Player-facing errors Russian, no ids/stack traces. Winner names in the chronicle are character names (public info).

### 3.11 Data / ops steps for PM (no code)

* After deploy: in admin «Мобы» switch «Уникальный» ON for templates 252 (Главарь «БезКонечности»), 140 (Мелюзина), 240 (Элитная флибустьерша); check 198 / 145 / 155 are OFF (they are not bosses — verify their tier). If any boss is meant to recur (e.g. seasonal Крампус placed by hand) — switch it OFF.
* «Красный Серп»: pure data — create via existing admin «Фракции» (`POST /characters/admin/factions`), no code.
* Mark Хопфенау storyline quests as «Мировое событие»; convert «Разыскивается» posters of unique mobs to world quests, species posters to daily/weekly/repeatable.
* Технобук article update (world events, unique mobs, weekly).

### 3.12 Frontend

All new code TS + Tailwind, responsive (360 px+), no `React.FC`, design-system classes, every API error shown in Russian.
* **QuestEditor.tsx**: «Еженедельный» in `QUEST_TYPES`; checkbox «Мировое событие — единственное в мире» (disabled with hint for daily/weekly/repeatable); «Условия взятия» list (reuse `QuestConditionListEditor`); list badge «Мировой» + state chip (открыт / закрыт: кем, когда).
* **QuestStagesEditor.tsx** (ending stage block): «Репутация за концовку» (signed int, ±2000) and «Слава за концовку» (0..1000), empty = as quest.
* **Condition editors** (`QuestConditionListEditor.tsx`, `DialogueOptionLogicEditor.tsx`, board access + fail conditions): three new kinds with quest / ending-stage / mob-template pickers (reuse existing pickers from ObjectiveParamsEditor / Dungeons `pickers.tsx`).
* **AdminMobTemplateForm.tsx / MobRow.tsx**: «Уникальный» toggle (defaults on when tier = boss for a new template); row badges «Уникальный» / «Убит».
* **New `components/Admin/WorldPage/AdminWorldPage.tsx`** (route `/admin/world`, `ProtectedRoute` for admin/moderator; link in AdminPage): tabs «Мировые квесты» (filter open/closed, winner, ending, holders, «Сбросить» with confirm — hidden without `quests:progress`), «Уникальные мобы» (alive/dead, killers, place, «Воскресить» — hidden without `mobs:manage`), «Летопись» (paged events). API module `api/world.ts`.
* **Player**: badge «Мировое событие» (tooltip «Это дело может сделать кто-то другой — побеждает первый, кто сдаст») in `QuestOfferCard`, board note cards, readable-item view, discovery card, `QuestOffersPanel`, `QuestJournalList`, `QuestDetail`. `types/quests.ts` fail-reason labels: `world_closed` «Вас опередили», `target_gone` «Цель уничтожена другими». Weekly: `TYPE_FILTERS` «Еженедельные», questModel labels/colours «Еженедельное», «Можно взять снова: …» for weekly. Handle the two new 409 messages on turn-in (toast + journal refresh).

### 3.13 Cross-service effects

* battle-service → character-service: additive fields; old character-service ignores them (Pydantic v1 ignores extras) — deploy order free.
* character-service → locations-service: new internal call; if locations-service is older/unavailable the sweep reconciles later.
* locations-service reads `unique_mob_deaths` / `mob_templates` (shared DB, read-only) — same convention as `characters.npc_status`.
* dungeon-service, caravans, sea systems: unaffected (`'dungeon'` spawns).
* Tests on SQLite: generated column `open_slot` — follow how `character_quests.active_slot` is handled in existing test fixtures.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Agent | Description | Files | Depends On | Size | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 | Backend Dev | **DONE** — character-service: migration `058_unique_mobs` (`is_unique` + boss backfill, `unique_mob_deaths`), models/schemas (`is_unique`, `unique_state`), death recording in `update_active_mob_status` (+ route fields), respawn/spawn/pack guards (§3.5), 409s on admin/dialogue spawn & pack place, admin `GET /admin/unique-mobs`, `POST …/{id}/reset`, after-commit nudge to locations `unique-mob-sync`. Update `docs/services/character-service.md`. | `character-service/app/alembic/versions/058_unique_mobs.py`, `models.py`, `schemas.py`, `crud.py`, `main.py`, `locations_client.py` | — | L | py_compile passes; migration up/down on dev; killing a unique mob (non-dungeon) creates exactly one open death row, no respawn; dungeon/raid/sea spawns unaffected; reset works |
| 2 | Backend Dev | **DONE** — battle-service: pass `battle_id` + `killer_character_ids` in the `active-mob-status` PUT. | `battle-service/app/main.py` | — | S | py_compile; payload includes both fields; nothing else changes |
| 3 | Backend Dev | **DONE** — locations-service core: migration `072_world_quests`; models/schemas (`is_world`, `world_closed_at`, `take_conditions`, stage `reward_reputation/fame`, `world_quest_states`, `world_events`); `quest_world.py` (ensure_state, reserve/release/close, after_close, gone filter, dead-target ids, sync_unique_death); turn-in integration solo + party (§3.3); fail reasons `world_closed` / `target_gone` (non-penalising); refresh/sweep safety nets + death reconciliation; validation (world only for standard). | `locations-service/app/alembic/versions/072_world_quests.py`, `models.py`, `schemas.py`, `quest_world.py` (new), `quest_failure.py`, `crud.py`, `main.py` | 1 (reads `unique_mob_deaths`) | XL | py_compile; two concurrent turn-ins → exactly one completion, the other 409 + failed `world_closed`; collected items of the loser not taken when reservation is held; party winner = whole run |
| 4 | Backend Dev | **DONE** — locations-service visibility + requirements + extras: hide gone quests at every listing/take point (§3.4), revoke GM offers; three requirement kinds in `quest_requirements.py` + schemas kinds lists; `take_conditions` evaluation/validation/delete guards; per-ending reputation/fame (§3.7); weekly type (§3.8) incl. quest_type validation; admin world endpoints (list, reset, events) + internal sync route; `is_world` / weekly fields on player responses. Update `docs/services/locations-service.md`. | `crud.py`, `main.py`, `schemas.py`, `quest_requirements.py`, `quest_sources.py`, `quest_assign.py`, `quest_notify.py`, `quest_world.py` | 3 | L | py_compile; closed world quest invisible on NPC/board/items/discoveries/offers; take_conditions with world kinds gate accept & discoveries; ending rep overrides quest rep; weekly blocks until Monday 00:00 UTC |
| 5 | Frontend Dev (DONE) | Admin: QuestEditor (weekly, world flag, take conditions, world state chip), QuestStagesEditor ending rep/fame, condition editors (3 kinds), mob template form/row (unique toggle & badges), new AdminWorldPage (3 tabs, resets with permission checks), `api/world.ts`, `api/mobs.ts` types. | `components/AdminNpcsPage/*`, `components/Admin/MobsPage/*`, `components/Admin/WorldPage/*` (new), `components/App/App.tsx`, `components/Admin/AdminPage.tsx`, `api/world.ts` (new), `types/quests.ts` | 3, 4, 1 (API contracts §3.9) | L | `npx tsc --noEmit` + `npm run build` pass; Tailwind only, no React.FC, 360 px OK; all errors shown |
| 6 | Frontend Dev (DONE) | Player: «Мировое событие» badge in offer cards / boards / readable items / discoveries / GM offers / journal list & detail; fail-reason labels `world_closed`, `target_gone`; weekly filter, labels, «Можно взять снова»; new turn-in 409 handling. | `components/pages/LocationPage/QuestOfferCard.tsx`, `NpcQuestsModal.tsx`, board/discovery/readable components, `components/ProfilePage/QuestsTab/*`, `types/quests.ts`, `api/questBoards.ts` | 4 | M | tsc + build pass; badge visible on all sources; failed list shows «Вас опередили» |
| 7 | QA Test | **DONE** — character-service tests: unique death recorded once (duplicate PUT idempotent), dungeon spawn type ignored, standalone respawn skipped, chance spawn skips dead/alive-unique, pack respawn without unique member / not rebuilt when only unique, admin spawn & dialogue spawn 409, reset flow + nudge mocked, admin list, permission checks (403 without `mobs:manage`), boss backfill in migration logic. | `character-service/app/tests/test_unique_mobs.py` | 1 | M | all pass in container |
| 8 | QA Test | **DONE** — locations-service tests: world race (sequential & simulated concurrent close — exactly one winner), loser failed `world_closed` non-penalising + notification mocked, reservation conflict 409 / TTL steal, release on refusal, party winner, abandon/timeout keep quest open, accept-after-close safety net, visibility on all sources, GM assign refused, `unique-mob-sync` idempotency + `target_gone` (killers excluded, party run with killer excluded) + world close `target_gone`, later-stage entry rule, requirement kinds (+`not`, broken refs, faction secrecy), take_conditions gating, ending rep/fame override, weekly boundary (Sunday 23:59 vs Monday 00:00 UTC), validation 422s (world+daily/weekly/repeatable, unknown type), admin reset/list/events + 403s, internal route token, SQL-injection-ish params. | `locations-service/app/tests/test_world_quests.py`, `test_weekly_quests.py`, `test_ending_reputation.py` | 3, 4 | L | all pass in container |
| 9 | QA Test | **DONE** — battle-service test: PUT payload carries battle_id + killers. | `battle-service/app/tests/…` | 2 | S | passes |
| 10 | Reviewer | Full review: cross-service contracts, migrations (ids ≤ 32 chars, FK indexes, no ENUM changes), race safety, RBAC (no new perms → RBAC test untouched, justify), frontend rules, live verification (two characters race a world quest on localhost; kill a unique mob and confirm no respawn + chronicle + quest hidden). | all | 1–9 | M | PASS with check results + live verification |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-14
**Result:** PASS

#### Scope reviewed
Whole uncommitted tree (character-service, battle-service, locations-service, frontend, docs). Race logic (`quest_world.reserve_or_refuse` → timed reservation → collect take → `close_turn_in` in the payout commit → `after_close` after it; `except HTTPException` releases the reservation on every refusal; `_lost_world_race` rolls back the payout and fails own row), unique-mob guards in every non-dungeon spawn path (`spawn_mob_from_template` → `check_can_spawn` under a template row lock, chance spawn pre-filter, standalone respawn filter, pack place 409, pack respawn plan, admin/dialogue spawn 409 with admin/player texts), death recording in the status commit + after-response nudge, battle-service payload (`battle_id`, `killer_character_ids = winner_char_ids`), contracts §3.9 vs `api/world.ts`, `api/mobs.ts`, `types/quests.ts` (routes, `status/page/page_size/type` params, response shapes — all match), migrations, security, texts, frontend rules.

#### Findings
| # | File:line | Description | Status |
|---|-----------|-------------|--------|
| 1 | `services/locations-service/app/quest_assign.py` `list_offers` | QA LOW: a GM offer of a quest whose first unique target is dead was shown as «недоступно» instead of hidden (§3.4). Fixed: `dead_target_quest_ids` filter on the offer rows (reset of the death brings the offer back). Test `test_gm_offer_of_a_dead_target_quest_is_hidden` added to `test_world_quests_qa.py`. | FIXED (Reviewer) |

No other issues. Notes (not blocking): an offer of a dead-target ordinary quest stays `offered` in the DB (hidden from the player; the admin counter «ждут ответа» still counts it) — acceptable, it reappears after a reset; TTL steal after 120 s of a stalled turn-in could make both holders lose collected items — documented trade-off of §3.3.

#### Migrations
- `058_unique_mobs` (character, 15 chars, down `057_guild_marks_daily_cap`) and `072_world_quests` (locations, 16 chars, down `071_riddle_attempts`) — single heads, every step guarded (idempotent), downgrades present, FK indexes (`ix_umd_template`; `world_quest_states` PK = FK index), no ENUM change, no hard-coded template ids. Applied on the local DB (`alembic_version_character = 058_unique_mobs`, `alembic_version_locations = 072_world_quests`; 11 bosses backfilled as unique; existing `quest_type` values only `standard`/`repeatable`).

#### Security
- Reads `get_admin_user`; resets `require_permission("quests:progress")` / `require_permission("mobs:manage")`; no new permissions → `test_rbac_permissions.py` needs no new seed section (reused existing perms).
- `/locations/quests/internal/world/unique-mob-sync` behind `verify_internal_token` and the nginx-403 prefix `/locations/quests/internal/` (dev + prod confs). Character internal PUT under `/characters/internal/`.
- All SQL parameterised (IN-lists built from placeholders), filters regex-validated (422), killer ids capped at 200, ending rep ±2000 / fame 0..1000 validated. Player-facing texts Russian.

#### Automated Check Results
- [x] `py_compile` — PASS (32 modified/new Python files)
- [x] `pytest` character-service (`--asyncio-mode=auto`) — PASS: 11562 passed, 1 skipped
- [x] `pytest` battle-service (`--asyncio-mode=auto`) — PASS: 2467 passed
- [x] `pytest` locations-service (`--asyncio-mode=auto`) — PASS: 5175 passed, 3 skipped (world files alone: 90 passed)
- [x] `npx tsc --noEmit` (frontend container) — PASS (0 errors)
- [x] `vite build` (frontend container, NODE_OPTIONS=--max-old-space-size=6144, outDir /tmp) — PASS
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results (http://localhost, admin user, characters 761 Аэлис / 764 Годрик / 763 Ашари)
- Quest creation via admin API: world + daily → 422 «Мировым может быть только обычное задание…», unknown type → 422 «Неизвестный тип задания».
- **Race**: world quest (riddle objective, ending rep 5 / fame 3, take condition «НЕ: Древний Дракон повержен») taken by 761 and 764, both solved the riddle; two turn-ins fired simultaneously → 764: 200 (ending carries reputation 5 / fame 3), 761: 409 «Это дело сейчас сдаёт другой игрок…»; 761 then failed `world_closed` «Вас опередили: дело уже сделано» by `after_close`; retry → 409 «Вас опередили: дело уже сделано»; take by 763 → 409 «Это дело уже сделано»; quest gone from the NPC list; state `closed / turn_in / winner 764 / ending`; chronicle entry; reputation log: requested_delta 5 (ending override) in the giver's region.
- Second world quest: 761 had it open in the journal (badge «Мировое событие» in detail), 764 turned it in → the journal of 761 dropped it live; «Проваленные» shows «Мировое событие» + «Вас опередили» + «Дело сделано другими — без штрафа».
- **Unique mob**: real battle 421 (combat post → `/battles/mob-attack` → actions) — 763 killed «[ТЕСТ] Тролль-матриарх» (template 118, active mob 248): `unique_mob_deaths` row with battle 421 / killers [763] / location 197, `respawn_at` NULL; chronicle `unique_mob_killed`; an unheld world quest «kill 118» closed `target_gone` (winner info 763); 761's ordinary «kill 118» quest failed «Цель уничтожена другими»; 762's GM offer of it hidden (review fix, hot-reloaded); take → 409 «Цель уже уничтожена»; admin spawn → 409 «Уникальный моб «…» убит — сбросьте его в разделе «Мир», чтобы вернуть»; the mob is not listed on the location.
- Admin «Мир» (`/admin/world`): all 3 tabs render the above (winner, ending, holders, killers, place, battle id; chronicle with all events); «Воскресить» → mob row «Жив», chronicle `unique_mob_reset` (actor 4); «Сбросить» → world quest open again, chronicle `world_quest_reset`.
- Admin mob form: «Уникальный — единственный в мире» checkbox (on for the boss), row badge «Уникальный».
- Admin quest editor (NPC Петя): list badges «Мировой» + state chip («закрыт: сдано · Годрик · концовка …»); editor loads type list with «Еженедельный», «Мировое событие» checked, «Условия взятия (1/10)» with the three new kinds, ending «Репутация/Слава за концовку» 5/3; changed fame to 7 and saved through the UI → toast «Квест обновлён», API returns 5/7 (and the next win paid fame 7).
- 360 px (same-origin iframe) of the player journal / failed list: no horizontal overflow, badge fits.
- Console errors: none on `/admin/world`, `/admin/mobs`, `/admin/npcs`, `/profile?tab=quests`.
- Test data removed afterwards (4 test quests, their rows, chronicle rows, the death row, the gate post, the orphan offer).

---

## 6. Logging (all agents — in Russian)

[LOG] 2026-12-14 — PM: фича создана по решениям пользователя (гонка, сюжетные — мировые, провал возвращает квест другим, боссы единичны).
[LOG] 2026-12-14 — Analyst+Architect: проанализированы квесты (сдача, провалы, требования, источники), мобы (спавн, респавн, стаи, смерть в бою) и связка battle→character→locations; спроектированы мировые квесты (гонка с бронью сдачи и атомарным закрытием), уникальные мобы (журнал смертей с откатом), летопись мира, 3 новых вида условий, репутация/слава по концовкам и еженедельный тип; разбивка на 10 задач, 4 вопроса владельцу с ответами по умолчанию.
[LOG] 2026-12-14 — Backend Dev: задача #1 готова — миграция 058_unique_mobs (флаг «уникальный», все боссы помечены, таблица смертей с одной открытой записью на шаблон), запись смерти в том же коммите с блокировкой строки шаблона (повторный отчёт ничего не добавляет), запрет респавна/шанс-спавна/ручного спавна/спавна из диалога/размещения стаи для убитых и уже живых уникальных, стая возрождается без убитого уникального, админ-список и сброс, толчок в locations после коммита; миграция проверена вверх/вниз/вверх на локальной MySQL.
[LOG] 2026-12-14 — Backend Dev: задача #2 готова — battle-service шлёт battle_id и killer_character_ids (живые победители) в отчёте о смерти моба. Уточнения контракта записаны в §3.9 (тексты 409 для игрока в диалоге, ответ с unique_death_id, фильтр alive = «не убит»).
[LOG] 2026-12-14 — Backend Dev: задача #3 готова — миграция 072_world_quests (флаг мирового задания, отметка закрытия, условия взятия, репутация/слава концовок, состояние мировых заданий и летопись мира), модуль quest_world: бронь сдачи до забора предметов (120 с), атомарное закрытие в транзакции выплаты, проигравшим — провал «Вас опередили» без штрафа, групповой победитель = весь прогон; страховки в ленивом обновлении и в обходе, сверка смертей без записи в летописи; миграция проверена вверх/вниз/вверх на локальной MySQL.
[LOG] 2026-12-14 — Backend Dev: задача #4 готова — закрытое для мира задание (или задание с убитой уникальной первой целью) пропадает у жителей, на досках, в записках, местах, разблокировках и предложениях ГМа, взятие и выдача → 409; толчок unique-mob-sync (идемпотентно, «Цель уничтожена другими» для не-убийц, закрытие никем не взятого мирового задания); три новых вида условий; условия взятия; репутация/слава концовки заменяют значения задания; еженедельный тип (понедельник 03:00 МСК) и проверка типа при сохранении; админка «Мир» (список, сброс, летопись). Уточнения контракта — в §3.9. Тесты: test_world_quests.py (27), золотой список жителя дополнен is_world.
[LOG] 2026-12-14 — Backend Dev: полные прогоны: character-service 11541 passed; battle-service 2442 passed, 13 failed — все в test_passives_wave1.py::TestEngineKwargs (нет маркера async, к фиче не относится); обнаружен баг, добавлен в ISSUES.md.

[LOG] 2026-12-14 — Frontend Dev: задачи #5 и #6 выполнены. Админка: в редакторе квеста — тип «Еженедельный», флаг «Мировое событие» (только для обычного типа, снимается при смене типа), «Условия взятия» на общем редакторе условий, чип состояния мирового квеста в списке и в форме; в концовках — «Репутация/Слава за концовку» (заменяют значения задания); три новых вида условий (свершилось / концовка / уникальный моб повержен) в диалогах, досках, условиях взятия и провала; в форме моба — «Уникальный» (для нового босса включён по умолчанию), статус «Жив/Убит» и «Воскресить»; бейджи «Уникальный»/«Убит» в списке мобов; новая страница «Мир» (/admin/world: мировые квесты со сбросом, уникальные мобы с воскрешением, летопись) и плитка в админ-панели (админ/модератор с quests:progress или mobs:manage).
[LOG] 2026-12-14 — Frontend Dev: игрок — пометка «Мировое событие» на карточках жителей, досок (записки и карточка), прочитанных записок, находок, предложений Летописца, в журнале (список, детали), выполненных и проваленных; причины «Вас опередили» / «Цель уничтожена другими» (без строки отката); «Еженедельное» в подписях и фильтр журнала «Еженедельные» + «Мировые»; 409 при сдаче мирового квеста — длинный тост и перечитывание журнала. Новый класс дизайн-системы `world-quest-badge` + компонент WorldQuestBadge (описан в DESIGN-SYSTEM.md).
[LOG] 2026-12-14 — Frontend Dev: tsc и сборка проходят. Живая проверка: страница «Мир» (вкладка мобов, 360px без горизонтального скролла), форма моба — без ошибок в консоли. Квестовая часть вживую не проверена: locations-service ещё без миграции 072 (admin/quests и admin/world отдают 500) — нужно перепроверить ревьюеру.

[LOG] 2026-12-14 — QA Test: задача #7 — character-service +20 тестов в test_unique_mobs.py (список убийц: дедупликация и потолок 200, мусор/инъекции → 422, «в бою» — не смерть, вторая копия до миграции, новая смерть после сброса, живая копия в данже не мешает, план возрождения стаи, сброс возвращает моба в стаю, 401 без токена, неверный internal-токен, инъекции в фильтр → 422). Полный прогон: 11561 passed.
[LOG] 2026-12-14 — QA Test: задача #8 — locations-service: новый test_world_quests_qa.py, 62 теста (гонка: проигравший не теряет собранные предметы, проигрыш в транзакции выплаты ничего не платит, бронь/TTL/возврат брони, победа отряда целиком; провал/отказ/таймаут не закрывают мир, world_closed/target_gone без отката и без «окончательного» провала; скрытие на досках, в записках, находках, предложениях ГМа, разблокировках; условия с not и битыми ссылками, тайна фракции; репутация концовки заменяет (в т.ч. 0); неделя: вс 23:59 / пн 00:00; 422 на тип и мировой флаг; 401/403/422 админ-маршрутов и internal-токен). Полный прогон (--asyncio-mode=auto): 5168 passed.
[LOG] 2026-12-14 — QA Test: задача #9 — battle-service +2 теста (убийцы = только живые победители, по отчёту на каждого моба; без живых победителей отчёта нет). Полный прогон с аргументами CI: 2457 passed — 13 «падений» TestEngineKwargs не воспроизводятся (их запускали без --asyncio-mode=auto), ложная запись удалена из ISSUES.md.
[LOG] 2026-12-14 — QA Test: замечание (LOW): предложение ГМа на обычный квест с убитой уникальной целью не скрывается, а показывается «недоступно» (list_offers фильтрует только world_closed_at); код не правил.
[LOG] 2026-12-14 — Reviewer: начал проверку (весь незакоммиченный diff, контракты, миграции, безопасность, правила фронтенда).
[LOG] 2026-12-14 — Reviewer: исправлено замечание QA (LOW) — предложение Летописца на задание с убитой уникальной первой целью теперь скрывается, как у закрытого мирового; добавлен тест.
[LOG] 2026-12-14 — Reviewer: прогоны — character 11562, battle 2467, locations 5175 passed; tsc и сборка чистые; живая проверка: гонка двух персонажей, бой с уникальным троллем, страница «Мир», редактор квеста, форма моба, 360px — без ошибок в консоли.
[LOG] 2026-12-14 — Reviewer: проверка завершена, результат PASS.
---

## 7. Completion Summary (filled by PM — in Russian)

Что сделано:
- **Мировые квесты.** Флаг «Мировое событие» у обычного задания: взять могут многие, побеждает первый, кто сдал. Сдача защищена бронью (пока один сдаёт, второй получает «Это дело сейчас сдаёт другой игрок — попробуйте через минуту», и предметы у него не забираются), закрытие мира — в той же транзакции, что и награда. Остальные держатели получают провал «Вас опередили: дело уже сделано» без штрафа и уведомление; задание исчезает у жителей, на досках, в записках, находках и предложениях Летописца. Провал/отказ/таймаут мир не закрывают.
- **Уникальные мобы.** Все боссы уникальны по умолчанию, остальные — по флагу в форме моба. Убитый уникальный моб больше не появляется (ни респавном, ни шансом, ни стаей, ни вызовом из диалога, ни ручным спавном) до «Воскресить»; живой — только в одном экземпляре. Подземелья, налёты и морские монстры флаг не учитывают. Гибель записывается с убийцами и боем; задания «убить его» у посторонних проваливаются «Цель уничтожена другими», мировое задание, которое никто не держит, закрывается.
- **Летопись мира** (для будущей газеты): закрытия мировых заданий, гибели и воскрешения мобов, сбросы.
- **Последствия как условия:** «Мировое событие свершилось», «…завершилось концовкой», «Уникальный моб повержен» — в репликах, досках, условиях провала и новых «Условиях взятия» задания (так открывается следующее звено мира для всех).
- **Репутация и слава по концовкам** — заменяют значения задания.
- **Еженедельные задания** — сброс в понедельник 03:00 МСК.
- **Админка «Мир»** (/admin/world): мировые квесты со сбросом, уникальные мобы с воскрешением, летопись.

Проверено: полные прогоны тестов (character 11562, battle 2467, locations 5175 — всё зелёное), tsc и сборка фронтенда, живая гонка двух персонажей на локалке (победил один, второй — «Вас опередили»), настоящий бой с уникальным троллем (не возрождается, «Мир» показывает его убитым, воскрешение работает), мобильная ширина 360px, ошибок в консоли нет.

После деплоя (данные, не код): включить «Уникальный» у Главаря «БезКонечности», Мелюзины и Элитной флибустьерши; проверить, что Вильдерманн, Дюллахан и Вервольф-охотница выключены; если какой-то босс должен возвращаться (например сезонный Крампус) — выключить флаг. «Красный Серп» создаётся через админку «Фракции». Отметить сюжетные квесты Хопфенау как «Мировое событие». Обновить статью в Технобуке.
