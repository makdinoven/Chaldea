# FEAT-253: Задача «Сопроводить жителя»

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-19 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Лорадмин хочет задания, где житель **идёт вместе с игроком**: Матерь Магнолия (паломничество в Эйбони), Марио (побег рабов), барон Лори (побег в Орос) — `chaldea_demo_quests/mattanheim_lore_requests/proposal.md`, раздел 4, объём M–L. Сейчас сопровождения нет; запасной вариант — курьер с предметом «Вещи барона», но это не то. Делаем новый вид задачи: житель следует за игроком (или лидером отряда) от точки встречи до места назначения. Владелец одобрил («можно не откладывать»).

### Бизнес-правила
- Задача «Сопроводить жителя»: житель X, место назначения Y, лимит времени (обязателен).
- Игрок приходит к жителю и жмёт «Взять с собой». С этого момента житель **переходит вместе с игроком** при каждом его перемещении (переход, телепорт, корабль, караван).
- **Успех** — игрок пришёл в Y, житель с ним. Житель остаётся в Y (или, по настройке задачи, возвращается домой).
- **Провал** — вышло время; житель погиб; игрок отказался от задания; игрок попал в тюрьму. При провале задание проваливается, а житель **возвращается домой** (туда, где его взяли).
- В групповом задании житель идёт за **лидером отряда**.
- Один житель одновременно может идти только с одним игроком.
- Перемещения жителя в ленту «Кто приходил и уходил» не пишутся.
- В пути житель виден в списке жителей локации с пометкой «В пути с …». Напасть на него нельзя. Разговаривать можно.
- Бой игрока: житель в бой не входит, ждёт на месте; после боя продолжает идти за игроком.

### UX / Пользовательский сценарий
1. Игрок берёт задание Лори «Отречение», этап «Побег».
2. В журнале у задачи «Сопроводить «Лори ан Эйдриха» до «Порт Эйдора» (24 ч)» — подсказка «Лори ждёт в Замке Ройбшир».
3. Игрок приходит в Замок Ройбшир, в журнале (или в карточке Лори) жмёт «Взять с собой».
4. Игрок идёт по локациям — Лори появляется в каждой с пометкой «В пути с …».
5. Игрок приходит в Порт Эйдора — задача выполнена, этап сменяется.
6. Если за 24 ч не дошёл — задание провалено, Лори снова в Замке.

### Edge Cases
- Игрок ушёл в офлайн на сутки — по лимиту провал, житель дома.
- Житель — торговец / стражник / капитан → редактор предупреждает; стражников водить нельзя.
- Админ вручную переставил жителя в пути → сопровождение прерывается (задание проваливается, жителя не трогаем).
- Судьба жителя (FEAT-252) сработала во время сопровождения → сопровождение прерывается.
- Игрок сменил этап веткой диалога, пока житель с ним → житель возвращается домой.

### Вопросы к пользователю (если есть)
- [x] См. Open questions §3.11 (Q1–Q6). **Решения владельца (2026-12-20):**
  1. (Q1) Старт — кнопка «Взять с собой» в локации жителя (рекомендация).
  2. (Q2/Q3/Q4) В пути житель виден в списке жителей локации с пометкой «В пути с …»; поговорить можно, напасть нельзя (409); в бой не входит — ждёт на месте.
  3. (Q5) **ПРОВАЛ МЯГКИЙ — меняет спеку.** Вышло время / отказ (сброс задачи) / тюрьма — сбрасывается только эта задача сопровождения, житель возвращается домой; игрок может начать снова («Взять с собой»), лимит времени идёт заново. Исключение — **смерть жителя**: задание проваливается (жителя больше нет). Повтор объяснить в тексте интерфейса.
  4. (Q6) Лидер ушёл из отряда — житель возвращается домой, новый лидер может начать заново. Найм в охрану каравана — разрешён.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | objective type `escort_npc`, escort state table, start / release / completion / sweep logic, journal payload, NPC-attack gate target filter | `app/schemas.py` (objective lists + params), `app/crud.py` (objective validation, journal, gate targets, abandon hook), `app/main.py` (start route, auto-progress hook), new `app/quest_escort.py`, `app/quest_failure.py` (reason + sweep step), `app/models.py`, migration `089_quest_escorts.py` |
| character-service | follow pointer column, follow-on-move in the location hook, start / stop internal endpoints, NPC list badge, fate / admin-move interplay | `app/models.py`, migration `061_npc_follow.py`, `app/location_events.py` (or new `app/npc_follow.py` registered there), `app/main.py` (internal endpoints, `/npcs/by_location`, `admin_update_npc`), `app/schemas.py`, `app/npc_fate.py` (FEAT-252: clear pointer) |
| battle-service | escorted NPC cannot be attacked | `app/main.py` (`_ensure_npc_available`) |
| frontend | objective editor fields, journal escort row + «Взять с собой», NPC badge | `src/components/AdminNpcsPage/QuestEditor.tsx` (objective form), `src/types/quests.ts`, `src/components/ProfilePage/QuestsTab/QuestDetail.tsx` + `questModel.ts`, new `src/components/ProfilePage/QuestsTab/EscortObjectiveRow.tsx`, `src/components/pages/LocationPage/` NPC card + `types.ts`, `src/api/` quests client |

### Existing Patterns
- **Every write of `characters.current_location_id` is in character-service** (locations-service moves go through `PUT /characters/internal/{id}/update_location`); `location_events.py` records per session the first old and final new location of every **player** (ORM listener skips NPCs; raw-SQL writers call `note_arrivals`), tags the move kind (`tag_move`: walk / teleport / jail / flee / eject / ashore), and after commit posts `visit_location` quest events (`/locations/quests/internal/auto-progress/batch`) and FEAT-250 movement-feed rows. Jail moves are tagged `jail` (`crud.ADMIN_MOVE_FEED_KINDS`), and `characters.jailed_until` is set.
- **FEAT-212 caravan escort** (`caravan_escort_crud.py`): pointer column on `characters` (`escort_caravan_id`, CS the only writer, BS / LS / party read it with deploy-skew fallbacks — `battle-service/app/activity_lock.py:211-223`), raw-SQL group move `move_escorts` + `note_arrivals(..., hidden_reason=...)`, `release` / `leave`, housekeeping that clears dangling pointers, `_in_battle` / `_probe` direct reads. Reused here: the pointer-on-characters idea, the housekeeping reconciliation, the deploy-skew read fallback.
- **Objective machinery (LS)**: `schemas.QUEST_OBJECTIVE_TYPES`, `QUEST_OBJECTIVE_TARGET_REQUIRED`, `QUEST_OBJECTIVE_PARAM_KEYS` + `validate_objective_params`; `quest_objectives.target_npc_id` exists (FEAT-218 `deliver`); player-action objectives completed outside events: FEAT-225 `quest_riddles.py` and `crud.set_custom_objective_progress` (stage auto-advance via `_advance_stages_of`, party mirroring `_advance_party_objective`, notices `quest_notify.notify_transitions`).
- **Failure**: `quest_failure.fail_rows` claim, reasons ≤ 20 chars, `PENALISING_REASONS`, `quest_notify.notify_failures`; sweep every 60 s (`sweep_once` steps); abandon `POST /quests/{quest_id}/abandon` → `crud.abandon_quest`; party sync fails rows on `party_left` / `party_disbanded`.
- **NPC visibility**: `GET /characters/npcs/by_location` (`character-service/app/main.py:3634`) — the location NPC list; `NpcInLocation` schema.
- **NPC attack**: BS `POST /battles/npc-attack` (`battle-service/app/main.py:1364`) → `_ensure_npc_available` (409 dead / KO / no HP); LS gate targets `crud.validate_character_gate_targets` (`npc_attack` targets must be non-mob NPCs on the location).
- **Guards / patrols**: CS `patrol_core` moves guard NPCs on routes — escorting a guard would fight the patrol; guards never die (FEAT-198).
- **FEAT-250**: NPC moves never reach the feed (verified in FEAT-252 §2). The follow update here is a raw-SQL `UPDATE` on NPC rows → bypasses the ORM listener entirely → no feed row, no `visit_location` event for the NPC.

### Cross-Service Dependencies
```
locations-service ──HTTP internal──> character-service POST /characters/internal/npc-escort/start   (new)
locations-service ──HTTP internal──> character-service POST /characters/internal/npc-escort/stop    (new)
character-service ──(same tx, before_commit)──> UPDATE characters (followers of a moving player)
character-service ──HTTP after commit (existing)──> locations-service auto-progress batch (visit_location of the player)
battle-service ──SQL read──> characters.npc_follow_character_id (new column; skew-tolerant)
locations-service ──SQL read──> characters.npc_follow_character_id / current_location_id / npc_status (reconciliation)
```

### DB Changes
- character-service: `characters.npc_follow_character_id INT NULL` + index `ix_characters_npc_follow` — migration **`061_npc_follow`** (down `060_npc_ai_fields`).
- locations-service: table `quest_escorts` — migration **`089_quest_escorts`** (down `088_npc_fates`, FEAT-252).

### Risks
- **NPC stranded** (lost stop call, crash between LS and CS writes) → mandatory time limit + sweep reconciliation both ways (LS row without CS pointer, CS pointer without LS row) + return home on every failure path.
- **Follow inside the commit hook** must never break a player's move → the follow UPDATE is wrapped (logged on error) and is a no-op for players without followers (indexed lookup).
- **Jail**: the follower must not walk into a prison → skip `jail`-tagged moves and jailed players; the sweep fails the escort.
- **Popular personal quest**: one NPC, many players → «Житель уже в пути с другим» refusal; documented for authors (prefer world / short escorts).
- **Deploy skew**: BS / LS read the new CS column → fallback «not escorted» while the column is missing (pattern of `activity_lock.py`).
- **Test fixtures** (SQLite) of all three services build `characters` by hand → add the column where the new code reads it.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Objective definition
- `objective_type = "escort_npc"`; `target_npc_id` = the escorted NPC (required); `target_id` = destination location (required); `target_count = 1`.
- `params`: `{"time_limit_minutes": int (required, 10..10080), "on_success": "stay" | "return" (default "stay")}`. Constants: `ESCORT_TIME_MIN = 10`, `ESCORT_TIME_MAX = 7 * 24 * 60`, `ESCORT_ON_SUCCESS = ("stay", "return")`.
- Schema lists: add to `QUEST_OBJECTIVE_TYPES`, `QUEST_OBJECTIVE_TARGET_REQUIRED`, `QUEST_OBJECTIVE_PARAM_KEYS["escort_npc"] = {"time_limit_minutes", "on_success"}`; **not** in `QUEST_DIRECT_EVENTS` / `QUEST_TARGETED_TYPES` (never advanced by generic events); add to `QUEST_EVENTS_IGNORED`.
- Save validation (crud): NPC exists, `is_npc = 1`, role ∉ (`mob`, `guard`) → 422 «Стражника / моба сопровождать нельзя»; location exists; warnings: NPC dead; NPC's current location == destination; NPC has a functional role (merchant, banker, minter, guild, fence, caravaneer, captain, customs, port_owner, teleport_master, auctioneer, quartermaster, innkeeper) — «пока житель в пути, его лавка / услуги будут в другой локации»; more than one `escort_npc` per stage → 422 (one escort per stage keeps the state simple).
- Party quests allowed (the leader leads).

### 3.2 State — `quest_escorts` (locations-service, migration `089_quest_escorts`)
```sql
CREATE TABLE quest_escorts (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  character_quest_id BIGINT NOT NULL,      -- the starter's row (party: the leader's row)
  objective_id BIGINT NOT NULL,            -- no FK (history)
  quest_id BIGINT NOT NULL,
  party_run_id BIGINT NULL,
  npc_id INT NOT NULL,
  leader_character_id INT NOT NULL,        -- whom the NPC follows
  home_location_id BIGINT NULL,            -- NPC location at start (return point)
  destination_location_id BIGINT NOT NULL,
  status VARCHAR(12) NOT NULL,             -- starting | active | arrived | failed | released
  end_reason VARCHAR(20) NULL,             -- arrived | timeout | npc_dead | jailed | abandoned | quest_closed | stage_changed | npc_moved | admin | start_failed
  started_at DATETIME NOT NULL, deadline_at DATETIME NULL, ended_at DATETIME NULL,
  returned_home TINYINT(1) NOT NULL DEFAULT 0,
  stop_pending TINYINT(1) NOT NULL DEFAULT 0,   -- the CS stop call still owed (retried by the sweep)
  active_slot TINYINT GENERATED ALWAYS AS (CASE WHEN status IN ('starting','active') THEN 1 ELSE NULL END) STORED,
  UNIQUE KEY uq_qe_npc_active (npc_id, active_slot),
  UNIQUE KEY uq_qe_cq_obj_active (character_quest_id, objective_id, active_slot),
  KEY ix_qe_status_deadline (status, deadline_at),
  KEY ix_qe_leader (leader_character_id, status),
  KEY ix_qe_stop_pending (stop_pending)
);
```
(Generated-column pattern = `character_quests.active_slot` / `quest_assignments.open_slot`; SQLite variant as in models.)

### 3.3 Character-service: follow pointer and follow-on-move
- Column `characters.npc_follow_character_id` (NPC rows only; CS the only writer; never added to public schemas except the badge below).
- Follow: a `before_commit` listener on `Session` (registered next to the FEAT-218 hooks; new module `npc_follow.py` imported by `location_events.py`): for every player in the pending arrivals (`SESSION_KEY`, first-old vs final-new differ, new not NULL) whose move tag kind ≠ `jail` and who is not jailed (`jailed_until` > now) → `UPDATE characters SET current_location_id = :new, house_room_id = NULL WHERE is_npc = 1 AND npc_status = 'alive' AND npc_follow_character_id = :pid`. Raw SQL → no ORM listener → no feed row, no quest event for the NPC. Errors are logged and swallowed (a move never fails because of a follower). Covers ORM moves AND raw-SQL `note_arrivals` moves (caravans, ship decks travel as locations).
- `POST /characters/internal/npc-escort/start` `{npc_id, character_id}` → locks the NPC row; 404 not an NPC / mob; 409 «Житель погиб» / «Житель уже в пути с другим» (pointer set to someone else) / «Стражника сопровождать нельзя» / «Житель сейчас в бою» (`_in_battle`) / «Житель в другой локации» (NPC location ≠ player location) / player activity-locked (jail, law encounter, caravan escort, dungeon, unconscious) → `activity_lock.lock_message`. 200 `{home_location_id, npc_name}`; the same character re-starting = idempotent 200.
- `POST /characters/internal/npc-escort/stop` `{npc_id, character_id, return_location_id: int | null}` → clears the pointer only when it equals `character_id`; moves the NPC to `return_location_id` when given and the NPC is alive and not in battle (in battle → 409, LS retries); idempotent (pointer already NULL → 200 `{stopped: false}`).
- `admin_update_npc`: a change of `current_location_id` or `npc_status` on an escorted NPC clears the pointer (the LS sweep then ends the escort as `npc_moved` / `npc_dead` without moving it back). FEAT-252 `npc-fate/apply` clears the pointer too. `update_npc_status` (battle death) clears it.
- `GET /characters/npcs/by_location`: `NpcInLocation.escorted_by: {id, name} | null` (one extra query for the listed NPCs with a pointer).

### 3.4 Locations-service flow (`quest_escort.py`)
- **Start** — `POST /locations/quests/escort/start` `{character_id, character_quest_id, objective_id}` (player JWT, ownership via `verify_character_ownership`, `check_not_locked_for_quest`):
  checks: row active, quest has that `escort_npc` objective on the **current** stage (stageless: any), objective not completed, party run → caller is the run leader (403 «Вести жителя может только лидер отряда»), no other active escort of this row/objective → insert `starting` (unique indexes = races) → commit → CS start → 200: row `active`, `home_location_id`, `deadline_at = now + time_limit_minutes` → commit. CS refusal → delete the `starting` row, answer CS's 409 text. Network error → row `failed/start_failed` + `stop_pending = 1` (the sweep calls stop without return).
  Response: the journal escort block (§3.6).
- **Arrival** — after `auto_progress_quests_batch_internal` handles a batch, `quest_escort.on_arrivals(session, events)` (only `visit_location` events of characters that lead an active escort — one indexed query): when `target_id == destination` and the NPC row (shared DB read) stands there alive with the pointer = leader → complete the objective through the FEAT-225 / custom-objective completion path (`crud.set_custom_objective_progress`-like helper: stage auto-advance, party mirroring, «можно сдать» / «Новый этап» notices), row `arrived`, `stop_pending = 1` → commit → CS stop (`return_location_id` = home when `on_success = "return"`, else null) → `stop_pending = 0`.
- **Release** (any end that is not arrival) — `quest_escort.release(session, escort, reason, return_home)`: row `failed` / `released`, `end_reason`, `stop_pending = 1` in the caller's transaction; after commit CS stop with `return_location_id = home_location_id` (when `return_home`).
  Hooks: abandon route (after `crud.abandon_quest`), `quest_failure.fail_rows` callers via the sweep step (below), admin fail route, stage change by dialogue / admin (`stage_changed`).
- **Quest failure for escort ends**: `fail_reason = "escort"` (new, ≤ 20 chars, added to `FAIL_REASONS` and `PENALISING_REASONS` — Q5), texts: «Время сопровождения вышло», «Житель «{npc}» погиб», «Вы попали в тюрьму — «{npc}» вернулся домой», «Житель «{npc}» ушёл». Abandon keeps the existing `abandoned` reason.
- **Sweep step** `("escorts", quest_escort.sweep_step)` in `quest_failure.sweep_once` (≤ 200 rows/pass, own commit, notifications after):
  1. active + `deadline_at` passed → fail quest row (`escort`, timeout text) + release(return home);
  2. active + NPC dead / pointer ≠ leader / NPC deleted → fail (`npc_dead` / `npc_moved`) + release(no return);
  3. active + leader jailed (`jailed_until` > now) → fail (jailed) + release(return home);
  4. active + quest row not active (completed, failed, expired, deleted) or the objective no longer on the current stage → release(return home), no extra failure;
  5. active + leader and NPC both at destination (a lost `visit_location` event) → arrival;
  6. `starting` older than 2 min, `stop_pending = 1` rows → retry CS stop;
  7. orphan pointers: `characters.npc_follow_character_id IS NOT NULL` without an active `quest_escorts` row → CS stop (no return — we do not know the home; logged).
- **Party**: leader = `quest_party_runs.leader_character_id` at start; leaving the party already fails the member's row (`party_left`) — if the leaver is the escort leader, step 4 releases (return home) and the run continues without the NPC (the objective can be restarted by the new leader). Q6.

### 3.5 Combat, visibility, attack — decisions
- **Visibility**: the NPC moves for real (`current_location_id`), so it is listed where the leader stands, with the badge «В пути с {имя}». Other players may talk to it (dialogue trees work as anywhere); its own quests / trade work at its current location (editor warning for functional roles). Q2.
- **Attack**: forbidden while escorted — BS `_ensure_npc_available` gains `npc_follow_character_id IS NOT NULL → 409 «Житель сейчас в пути под охраной»` (skew fallback: column missing → allowed); LS `validate_character_gate_targets` refuses escorted NPCs as `npc_attack` targets with the same text. Q3.
- **Combat of the leader**: battles do not change location → the NPC stays, not a participant. A move after the battle (flee, defeat relocation) is followed like any move except jail. Q4.
- **Movement feed**: no rows for the NPC (raw SQL, NPC). The leader's own rows are unchanged. Q1 of FEAT-252 style defence not needed.

### 3.6 Journal payload and UI
- Objective read model (`QuestDetail` objective) gains `escort: {state: "waiting" | "active" | "arrived" | "failed", npc_id, npc_name, npc_avatar, home_location_id, home_location_name, destination_location_name, deadline_at, can_start: bool, start_hint: str | null}` (`start_hint` e.g. «Лори ждёт в «Замок Ройбшир»», «Вести жителя может только лидер отряда», «Житель уже в пути с другим»).
- `EscortObjectiveRow.tsx` (new, Tailwind, 360px): NPC mini-avatar + names, state line, countdown (`deadline_at`), button «Взять с собой» (`btn-blue`) when `can_start`; errors from the start route shown in Russian (toast / inline).
- Location page NPC card: badge «В пути с {имя}» (link to the player profile).
- Admin objective form (`QuestEditor.tsx`): type «Сопроводить жителя», NPC picker (same as `deliver`), destination location picker, time limit (required), «После прибытия: остаётся / возвращается домой», warnings from the read model.

### 3.7 Security Considerations
- Start route: JWT + ownership + activity-lock check; party leader rule; all state checks repeated in CS under a row lock (authoritative); the unique `active_slot` keys stop double starts.
- Internal endpoints: `verify_internal_token`, `/characters/internal/` prefix (nginx 403 outside); strict bodies (ids ≥ 1).
- No player input reaches SQL except ids (parameterised).
- Rate limiting: the start route is a cheap write behind auth; one active escort per row/objective by constraint. No nginx change.
- Griefing: an escort blocks the NPC for others at most `time_limit_minutes` (≤ 7 days, author-chosen); the admin can fail the quest row (`POST /admin/quests/progress/cq/{id}/fail`) → release.

### 3.8 Data Flow
```
Player «Взять с собой» → LS POST /locations/quests/escort/start → quest_escorts(starting) → CS /internal/npc-escort/start → pointer → LS active
Player move → (LS quick_move / move) → CS update_location (ORM) → before_commit: UPDATE followers → commit
            → after_commit: visit_location batch → LS auto-progress → quest_escort.on_arrivals → objective done → CS stop
Sweep (60 s) → quest_escort.sweep_step → timeouts / deaths / jail / lost arrivals / pending stops / orphan pointers
Others: BS npc-attack → _ensure_npc_available → 409 while escorted
```

### 3.9 Migrations
- **character-service `061_npc_follow`** (`revision = "061_npc_follow"`, down `060_npc_ai_fields`): `ADD COLUMN npc_follow_character_id INT NULL`, `CREATE INDEX ix_characters_npc_follow`. Downgrade: drop index + column.
  Head-pinned tests to re-pin: `character-service/app/tests/test_sea_caravans_core.py:330` (`revs - downs == {"061_npc_follow"}`), `test_admin_mob_region_ready.py:514-526` (add `assert "060_npc_ai_fields" in downs`, `"061_npc_follow" not in downs`). `test_npc_ai_fields.py` checks only its own file — keep.
- **locations-service `089_quest_escorts`** (`revision = "089_quest_escorts"`, down `088_npc_fates` from FEAT-252): create `quest_escorts`. Re-pin the same 8 locations tests as FEAT-252 §3.12 (to `089_quest_escorts`). If FEAT-252 is not merged first, chain on whatever the head is then and re-number (FEAT-249 stage 3 takes the next free number after both).

### 3.10 Cross-feature interplay
- FEAT-252 fate `die` / `move` / `hide` on an escorted NPC → CS clears the pointer → sweep ends the escort (no return home for `move` / `hide` / `die`).
- FEAT-251 conditions are unaffected.
- FEAT-212 caravan escort: a player who leads an NPC escort may not hire as a caravan guard (activity lock check in `caravan_escort_crud._character_refusal` reads the new pointer via «leads an active NPC escort») — optional, Q6 lists it; default: allowed (the NPC rides along via `note_arrivals`).

### 3.11 Open questions (with recommendations)
- **Q1. Start**: explicit «Взять с собой» at the NPC's location (recommended) vs auto-start when the stage begins (the NPC would teleport to the player — breaks the fiction).
- **Q2. Visibility in travel**: shown in the location list with «В пути с …», dialogue allowed (recommended) vs hidden while travelling (then nobody can see the convoy; also hides its services).
- **Q3. Attack**: forbidden while escorted (recommended — no griefing, no accidental murders that would log a crime) vs allowed (PvP ambush gameplay: death fails the escort).
- **Q4. Combat of the leader**: the NPC waits on the spot, never joins (recommended). Later option: an NPC «helper» joining as an ally — separate feature.
- **Q5. Failure semantics**: an escort failure fails the whole quest row with a penalising reason `escort` (recommended — matches the proposal's «провал при смерти или опоздании»; the author's `retry_cooldown_minutes` / `fail_is_final` decide retakes) vs only resetting the objective so the player can try again.
- **Q6. Party leader change / caravan hire during an escort**: recommend the escort stays bound to the starting leader; if they leave, the NPC returns home and the new leader may start again. Caravan hire stays allowed.

**As implemented (owner decisions 20.12 override §3.4 / §3.5 where they differ):**
- Soft failure: timeout, leader jailed, party leader changed, quest row closed / abandoned, stage moved on → the attempt ends (`quest_escorts.status` failed / released), the NPC returns home, the quest stays active, «Взять с собой» works again with a fresh time limit. The journal shows `last_attempt_text`; the leader gets a `quest_update` notice (kind `escort`).
- An admin / fate move of the NPC (pointer cleared) → soft end without moving the NPC back (no quest failure).
- Only the NPC's death or deletion fails the quest: reason `escort`, **non-penalising** (an escorted NPC cannot be attacked, so only an admin / a fate can kill it).
- Party: the leader is the party's CURRENT leader (party-service `parties.leader_character_id`); a change of leader ends the attempt (home).
- Reconciliation runs in the sweep, in `_refresh_quests` (the player's own escorts) and right after abandon / admin fail / admin stage move, instead of separate per-path release hooks.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | CS migration `061_npc_follow` + model column | Backend Developer | DONE | `services/character-service/app/alembic/versions/061_npc_follow.py` (new), `app/models.py` | — | upgrade / downgrade OK; id ≤ 32 |
| 2 | CS follow-on-move `before_commit` hook (skip jail / jailed; raw SQL; swallow + log), start / stop internal endpoints, pointer clearing in `admin_update_npc`, `update_npc_status`, FEAT-252 `npc-fate/apply`; `escorted_by` in `/npcs/by_location` (§3.3) | Backend Developer | DONE | `app/npc_follow.py` (new), `app/location_events.py` (import / register), `app/main.py`, `app/schemas.py`, `app/npc_fate.py` | #1, FEAT-252 #2 | A player move moves followers in the same commit; jail move does not; no movement-feed / quest event for the NPC |
| 3 | LS migration `089_quest_escorts` + model `QuestEscort` | Backend Developer | DONE | `services/locations-service/app/alembic/versions/089_quest_escorts.py` (new), `app/models.py` | FEAT-252 #1 | upgrade / downgrade OK on MySQL; SQLite variant for tests |
| 4 | LS objective type `escort_npc`: schema lists, params validation, save-time checks / warnings (§3.1) | Backend Developer | DONE | `app/schemas.py`, `app/crud.py` | #3 | 422 matrix; warnings in the read model |
| 5 | LS `quest_escort.py`: start route, arrival hook in the auto-progress batch route, release hooks (abandon, admin fail, stage change), fail reason `escort`, sweep step (§3.4), journal escort block (§3.6), `npc_attack` gate target refusal (§3.5) | Backend Developer | DONE | `app/quest_escort.py` (new), `app/main.py`, `app/crud.py`, `app/quest_failure.py`, `app/schemas.py` | #2, #3, #4 | Full flow works locally; every failure path returns the NPC home per §3.4 |
| 6 | BS: escorted NPC → 409 in `_ensure_npc_available` with the column-missing fallback | Backend Developer | DONE | `services/battle-service/app/main.py` | #1 | npc-attack on an escorted NPC → 409 «Житель сейчас в пути под охраной» |
| 7 | Frontend: objective editor fields (§3.6), `EscortObjectiveRow.tsx` in the quest journal with «Взять с собой» + countdown + errors, NPC badge on the location page; types | Frontend Developer | DONE | `QuestEditor.tsx`, `src/types/quests.ts`, `QuestDetail.tsx`, `questModel.ts`, `EscortObjectiveRow.tsx` (new), LocationPage NPC card + `types.ts`, quests API client | #5 (contract) | tsc + build pass; Tailwind; 360px; no `React.FC`; all errors visible in Russian |
| 8 | Re-pin heads: locations 8 tests → `089_quest_escorts`; CS `test_sea_caravans_core.py`, `test_admin_mob_region_ready.py` → `061_npc_follow` | QA Test | DONE | files in §3.9 | #1, #3 | All pass |
| 9 | Tests (CS): follower moves with walk / teleport / quick move / `note_arrivals` raw move; not on jail; dead NPC not moved; no `_dispatch_moves` / quest event for the NPC; start 404/409 matrix incl. in-battle, wrong location, guard, already escorted, idempotent restart; stop idempotent + return; admin move / status / fate clear the pointer; `escorted_by` in the NPC list; internal token 401/403 | QA Test | DONE | `services/character-service/app/tests/test_npc_follow.py` (new) | #2 | pytest passes |
| 10 | Tests (LS): objective validation; start (ownership 403, party non-leader 403, wrong stage, double start race via unique key, CS refusal mapping, network error → stop_pending); arrival completes + stage advance + party mirror; `on_success` stay / return; sweep steps 1–7; abandon → return home; dialogue stage change → release; fail reason `escort` penalising; journal block states; `npc_attack` gate refusal | QA Test | DONE | `services/locations-service/app/tests/test_quest_escort.py` (new) | #5 | pytest passes (CS calls mocked) |
| 11 | Tests (BS): `_ensure_npc_available` escorted → 409, column missing → allowed | QA Test | DONE | `services/battle-service/app/tests/test_escorted_npc_attack.py` (new) | #6 | pytest passes |
| 12 | Docs: locations / character / battle service docs (objective, table, endpoints, sweep, follow hook) | Backend Developer | DONE | `docs/services/*.md` | #2, #5, #6 | Updated |
| 13 | Review (static + live: two browsers — start an escort, walk 2–3 locations, NPC appears with the badge, attack refused, arrive → objective done; a timed-out escort returns the NPC home) | Reviewer | DONE | all | #1–#12 | Checklist passed, live verification recorded |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-20
**Result:** PASS

Scope reviewed: migrations `089_quest_escorts` (LS) and `061_npc_follow` (CS), `quest_escort.py`, the start route, the arrival hook in the auto-progress batch, the reconcile hooks (abandon, admin fail, admin stage move, `_refresh_quests`), the sweep step, `REASON_ESCORT`, the gate-target refusal; CS `npc_follow.py` (the `before_commit` follow, start / stop / clear, `escorted_by`), the pointer clearing in `admin_update_npc`, `update_npc_status` and the fate; BS `_ensure_npc_available`; frontend `EscortObjectiveRow.tsx`, `QuestDetail.tsx`, `ObjectiveParamsEditor.tsx`, the location NPC badge; tests `test_quest_escort.py`, `test_npc_follow.py`, `test_escorted_npc_attack.py`; docs.

Checklist:
- Contracts: LS ↔ CS start / stop bodies and responses match `NpcEscortStart*` / `NpcEscortStop*`; `NpcInLocation.escorted_by` matches `types.ts`; the BS and LS refusal texts are identical («Житель сейчас в пути под охраной», a BS test compares them in CI).
- Soft failure as decided by the owner: only death or deletion fails the quest (reason `escort`, non-penalising); everything else ends the attempt and sends the NPC home. The two QA bugs (orphan step vs owed stop; restart while a stop is owed) are fixed and covered by passing tests (no xfail left).
- Silent failures: the follow hook swallows errors only to protect the player's move (logged); pointer reads are skew-tolerant by design; a quest is never failed on an unreadable NPC row (explicit re-check). Columns checked on dev MySQL (`characters.npc_follow_character_id/jailed_until/house_room_id`, `battle_participants.dropped_out_at`).
- Security: the start route needs a JWT plus ownership and the activity-lock check, and the party-leader rule holds; CS re-checks everything under a row lock; the unique `active_slot` keys stop double starts; the internal routes are token-protected and refused by nginx from outside (403 live).
- Frontend: Tailwind, `btn-blue`, `rounded-card`, no `React.FC`, the start error is shown inline + toast in Russian, the retry text is explained, the layout is mobile-first (`w-full sm:w-auto`, `break-words`).
- Docs: locations-, character- and battle-service docs updated.

Non-blocking notes:
- After a party-leader change, the new leader's «Взять с собой» answers «Житель уже в пути с другим» until the sweep (≤ 60 s) or the old leader's own request ends the old attempt. `reconcile_character` only runs for the caller. Acceptable; it could reconcile the run's escorts in `start` later.
- Live, I only checked the editor and the endpoint auth. The developer recorded the full walk on dev, and the tests cover it.

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS
- [x] `npm run build` (frontend container) — PASS (built in 1m 11s)
- [x] `py_compile` — PASS (every changed / new Python file of locations-, character- and battle-service, incl. migrations and tests)
- [x] `pytest` targeted (`--asyncio-mode=auto`): locations-service 12 files (escort, character conditions, fates + the 9 head-pinned files) — 913 passed; character-service 5 files (fate apply, follow, 3 head-pinned) — 416 passed; battle-service `test_escorted_npc_attack.py` — 13 passed, 1 skipped (source-text check, runs in CI)
- [x] `pytest` full suites: battle-service — 2516 passed, 11 skipped; character-service — 11811 passed, 2 skipped; locations-service — 7013 passed, 9 skipped (30 min)
- [x] `docker compose config` — PASS
- [x] Live verification (Chrome on localhost + curl) — PASS

#### Migrations
- locations: `087_location_movements` → `088_npc_fates` → `089_quest_escorts` (linear, single head; ids 13 / 17 chars); character: `060_npc_ai_fields` → `061_npc_follow` (14 chars). All three are guarded (re-runnable) and have downgrades. Dev MySQL is at `089_quest_escorts` / `061_npc_follow`; the tables / column exist.

#### Live Verification Results (shared session for FEAT-251/252/253)
- No token: `GET/POST /locations/admin/npc-fates*`, `/locations/admin/npcs/{id}/deactivate-content`, `/locations/admin/npc-ai/pinned`, `/locations/quests/escort/start` → 401; `/characters/internal/npc-escort/start`, `/characters/internal/npc-fate/apply` through nginx → 403.
- Admin token: `GET /locations/admin/npc-fates?status=all` / `count` → 200; bad status filter → 422.
- `/admin/npcs` → new quest form: take-condition kind list shows «Пол персонажа / Класс персонажа / Раса / подраса персонажа / Есть титул»; each row renders (sex select, class chips from `/characters/classes`, race + subrace chips from `/characters/races`, `TitleSelect`) with its hint; «Судьба жителя при сдаче задания» editor renders (place chips, role, bio, deactivate, pin line, mode, non-world warning); objective type «Сопроводить жителя» renders NPC / destination / time (1440 default) / «после прибытия». The draft was discarded, nothing saved.
- NPC «Вечная Вдова» (#52): «Память ИИ» tab shows «Закреплённые строки»; the «Снять повторяемые и деревья» button is present. Pinned API: add 201, duplicate 409, delete 204, delete again 404, 301-char line 422 (test row removed).
- `/admin/region-quests?tab=fates`: a test `pending` fate (bio line on NPC #52, inserted in DB) is listed with the preview; approve via API → `applied`, `before_state` stored, repeated approve → 409; CS appended the biography line; the «Применённые и отклонённые» filter shows the audit («Было до судьбы», «Решение»). The biography was restored byte-exact and the test row deleted.
- Browser console: zero errors on both pages.
- Not driven live by me: a full two-browser escort walk (the backend developer recorded it on dev: start, follow, badge, attack refused, arrival, timeout → home, abandon → home) and the 360px viewport (checked in code: `flex-wrap`, `min-w-0`, `w-full sm:w-auto`, no fixed widths).

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-19 — Analyst+Architect: анализ и проектирование завершены; миграции character 061_npc_follow и locations 089_quest_escorts (после 088 из FEAT-252), 13 задач, затронуты 3 сервиса + фронт
[LOG] 2026-12-20 — Developer: решения владельца записаны (мягкий провал, кроме смерти жителя), статус IN_PROGRESS, начата реализация задач 1–7, 12
[LOG] 2026-12-20 — Backend Dev: character-service — миграция 061_npc_follow (up/down/up на dev MySQL), npc_follow.py (следование в before_commit, кроме тюрьмы), внутренние /internal/npc-escort/start|stop, снятие указателя при админ-правке, смерти в бою и судьбе FEAT-252, escorted_by в списке жителей локации
[LOG] 2026-12-20 — Backend Dev: locations-service — миграция 089_quest_escorts (up/down/up), задача escort_npc (схемы, проверки 422, подсказки редактора), quest_escort.py (старт, прибытие, мягкий провал с возвратом домой, смерть жителя = провал «escort» без штрафа, сверка в свипе и на путях игрока, долги stop, висящие указатели), отказ гейта npc_attack; голова перепривязана в 8 тестах locations и 2 тестах character
[LOG] 2026-12-20 — Backend Dev: battle-service — нельзя напасть на сопровождаемого жителя (409), без колонки — пропуск
[LOG] 2026-12-20 — Frontend Dev: редактор задачи «Сопроводить жителя» (житель, место назначения, время, после прибытия), блок в журнале EscortObjectiveRow (кнопка «Взять с собой», отсчёт, текст про повтор), пометка «В пути с …» и скрытая кнопка нападения в карточке жителя; tsc и build проходят
[LOG] 2026-12-20 — Backend Dev: живая проверка на dev — 422 редактора, старт, повторный старт, «В пути с …», отказ нападения (BS и гейт), переход → житель идёт следом и задача выполнена, возврат домой (on_success=return), тайм-аут → житель дома и задание активно, повтор → прибытие (житель остаётся), отказ от задания → житель дома; лента перемещений без строк жителя; тестовые данные удалены
[LOG] 2026-12-20 — Backend Dev: документация сервисов обновлена; задачи 9–11 (тесты QA) и 13 (ревью) не делались
[LOG] 2026-12-20 — Backend Dev: полные прогоны тестов: CS 11752 passed; BS 2503 passed; LS 6915 passed — найдено и исправлено: чтения сопровождений в SAVEPOINT держали блокировку SQLite (тест двух одновременных сдач задания), теперь обычные чтения; тест «один запрос на гейты» перепривязан на 2 запроса (+проверка сопровождения для npc_attack). Ещё 3 падения в полном прогоне — inspect.getsource по файлам, менявшимся во время прогона; по отдельности проходят
[LOG] 2026-12-20 — QA: написаны тесты задач 9–11: character-service tests/test_npc_follow.py (59), locations-service tests/test_quest_escort.py (94: 92 проходят + 2 xfail strict на найденные баги), battle-service tests/test_escorted_npc_attack.py (14: 13 + 1 skip в контейнере — сверка текста с исходником LS, в CI выполняется)
[LOG] 2026-12-20 — QA: полные прогоны в контейнерах: CS 11811 passed / 2 skipped; BS 2516 passed / 11 skipped; LS 7011 passed / 9 skipped / 2 xfailed — падений нет
[LOG] 2026-12-20 — QA: баг (средний): в одном проходе свипа шаг «висящие указатели» снимает указатель у жителя, чей stop ещё в долгу (stop_pending=1 после 409 «в бою»), без возврата домой; повтор stop отвечает not_following — житель навсегда остаётся там, где его бросили (quest_escort._orphan_pointers не исключает NPC с stop_pending-строкой). Тест test_owed_stop_not_preempted_by_the_orphan_step (xfail)
[LOG] 2026-12-20 — QA: баг (низкий): пока stop прошлой попытки в долгу (указатель ещё стоит), «Взять с собой» проходит как already с домом = где житель стоит; затем долг stop отправляет жителя в старый дом и снимает указатель под новой активной попыткой (сразу npc_moved). Тест test_restart_while_previous_stop_is_owed (xfail)
[LOG] 2026-12-20 — Backend Dev: оба бага QA исправлены в quest_escort.py: (1) шаг «висящие указатели» пропускает жителей, у которых есть строка со stop_pending = 1 — долг платит settle_stops и житель уходит домой; (2) повторный «Взять с собой», пока stop прошлой попытки в долгу: долг снимается (житель продолжает идти с тем же игроком), новая попытка наследует настоящий дом из старой строки. Метки xfail убраны, test_quest_escort.py — 94 passed
[LOG] 2026-12-20 03:46 — Reviewer: начал проверку
[LOG] 2026-12-20 04:17 — Reviewer: проверка завершена, результат PASS — миграции 089/061 в цепочке, оба бага QA исправлены, полные прогоны CS/BS/LS зелёные, редактор задачи и защита эндпоинтов проверены вживую
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Новый вид задачи — «Сопроводить жителя». Игрок приходит к жителю и жмёт «Взять с собой» в журнале. Житель идёт следом при каждом переходе, телепорте, на корабле или с караваном (в тюрьму — нет), а в отряде — за лидером. В списке жителей он виден с пометкой «В пути с …». Напасть на него нельзя, поговорить можно. Когда игрок с жителем доходит до места назначения, задача выполнена, и житель остаётся там или возвращается домой (по настройке). Если вышло время, игрок попал в тюрьму или отказался от задания, житель возвращается домой, а попытку можно начать заново. Задание проваливается только при смерти жителя.

Ревью пройдено (PASS): миграции character 061 и locations 089 в порядке, оба бага, найденные QA, исправлены, тесты зелёные.
