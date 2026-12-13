# FEAT-221: Механики квестов — этап C (таймеры и провал, групповые квесты)

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-14 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Этап C новых механик квестов (после FEAT-219 этап A и FEAT-220 этап B). Пользователь утвердил механики «7. Таймеры и провал» и «9. Групповые квесты» и поручил идти по этапам до конца (2026-12-13, ночью). Решения по деталям — по умолчанию PM/архитектора, на утреннее подтверждение.

### Бизнес-правила
1. **Лимит времени.** У квеста может быть лимит времени: не успел — квест провален; взять снова можно через откат (настраивается).
2. **Провал по событию.** Квест проваливается по событию (например, погиб нужный НПС, игрок выбрал в диалоге «украсть» вместо «отдать», попал в тюрьму — набор событий определить).
3. **Групповые квесты.** Квест берёт лидер группы, прогресс общий для группы, награда каждому участнику.
4. Провал и групповые квесты не дают двойных наград и не ломают существующие квесты.

### UX / Пользовательский сценарий
- В журнале видно оставшееся время; при провале — уведомление и запись в истории («Проваленные»).
- Лидер группы берёт групповой квест — он появляется у всех участников; прогресс любого участника идёт в общий счётчик.

### Edge Cases
- Участник вышел из группы посреди квеста.
- Лидер вышел / группа распалась.
- Таймер истёк во время боя или сдачи.

### Вопросы к пользователю
- [x] Механики 7 и 9 → утверждены.
- [ ] Детали → по умолчанию, на подтверждение утром.

---

## 2. Analysis Report (filled by Architect as focused analysis — in English)

Base: FEAT-218 (`0091a82`) + FEAT-219 stage A in the working tree (backend done, head `065_quest_mechanics_a`) + FEAT-220 stage B **as designed** (`066_quest_stages_b`, `quest_stages`, `current_stage_id`, `quest_stages.py`, dialogue `conditions` / `quest_effect`, requirement kinds). Stage C is implemented **after FEAT-220 is DONE**; every reference to stage-B code below is to the FEAT-220 §3 design and must be re-read in the real code before editing.

### Affected Services
| Service | Role in stage C | Files (current) |
|---------|-----------------|-----------------|
| locations-service | owner of quests: time limits, failure, cooldowns, fail conditions, party runs, sweep loop, history «Проваленные» | `app/models.py` (`Quest` :530, `CharacterQuest` :620 — `status` VARCHAR(20) with values `active/completed/abandoned`, generated `active_slot` + `uq_character_quest_active`), `app/crud.py` (`_last_completions` :6846, `_completed_blocks` :6860, `get_available_quests_for_npc` :6873, `accept_quest` :6969, `_objective_rows` :7051, `get_active_quests` :7095, `update_quest_progress` :7148, `check_quest_completable` :7193, collect take marker :7266-7279, `complete_quest_record` :7282, `_advance_matching_objectives` :7415, `auto_progress_quests` :7484, `process_quest_event_batch` :7522, `abandon_quest` :7564, `set_custom_objective_progress` :7659, `complete_delivery` :4815, `add_experience` (commits!)), `app/main.py` (no startup hook today — `app = FastAPI()` :212; accept :4061, active :4075, completed :4090, complete :4339, abandon :4560, admin quests :3941-4044), `app/quest_requirements.py`, `app/quest_notify.py`, `app/schemas.py` (`ActiveQuestRead` :1970) |
| battle-service | emitter: add `meta.group_ref` per defeated enemy (party dedupe) | `app/main.py` `_resolve_defeated_enemies` :703 (participants dict key = participant id), `_quest_event_for_enemy` :760, `_send_quest_events` :794, loop :964-972 |
| dungeon-service | emitter: `meta.group_ref` per boss-chest completion | `app/gameplay.py` `_dungeon_complete_quest_events` :3695 |
| character-service | emitter: `meta.group_ref` per escorted caravan | `app/caravan_escort_crud.py` `_note_escort_quest_event` :880 |
| party-service | **no code change** — locations reads `parties` / `party_members` directly (shared DB, read-only) | `app/models.py` (`parties.leader_character_id`, `party_members.status` ENUM invited/accepted, one accepted membership per character), `main.py` leave :410 (leader leave → earliest-joined accepted successor, else party deleted), disband :481 (rows deleted). **No events / no RabbitMQ on leave/disband**; only `/internal/active-members` (co-located) and `/internal/xp-bonus`. `PARTY_MAX_SIZE = 4` |
| notification-service | no change (category `progress`, `ws_type quest_update` already handled) | — |
| frontend | admin quest editor (time/fail/party), dialogue effect «Провалить задание», progress panel; player journal timers, party block, tab «Проваленные», NPC board chips | `AdminNpcsPage/{QuestEditor,QuestStagesEditor*,DialogueOptionLogicEditor*,QuestProgressPanel}.tsx` (*FEAT-220 new), `ProfilePage/QuestsTab/{QuestsTab,QuestDetail,QuestHistoryList,questModel,useQuestTurnIn}.ts(x)`, `pages/LocationPage/{NpcQuestsModal,NpcDialogueModal}.tsx`, `types/quests.ts`, `api/party.ts` (read only) |

### Existing Patterns (relevant)
- locations-service async SQLAlchemy, player quest side raw `text()`; claims are conditional UPDATEs (`complete_quest_record`, `ready_notified_at`, stage-B `current_stage_id`); receipts in `quest_event_receipts` (`_claim_event_key`) for exactly-once events.
- **No scheduler in locations-service.** FEAT-218 is lazy (gathering finalize on read). The only periodic jobs in the repo: character-service daemon thread `econ_scheduler` (60 s, gated by `ECON_TICK_ENABLED`, unset = off, never under pytest; passes: law, faction, sea, caravan, reputation decay) and battle-service Celery beat (battle logs). Conditional claims make a sweep safe to run in several processes.
- Cross-service table reads are normal here (`faction_read`, `reputation_read`, `fame_read` read character-service tables; party-service itself reads `characters`). A `party_read.py` in locations-service follows the same pattern.
- Battle emits **one event per (winning player × defeated enemy)**; dungeon one event per member (per-event `source_key`); escort one per escort row. For a shared group counter these are duplicates of the same deed.
- `add_experience` commits inside → paying several participants in one transaction needs a no-commit variant.

### Hook points
1. **Time:** deadline written at accept; every "is it still active?" read (engine SELECT, delivery SQL, completable, turn-in) needs `deadline_at > now`; a claim must separate "turn-in" from "expiry".
2. **Failure:** one claim function (`active → failed`) used by expiry, fail conditions, dialogue effect, admin, abandon, party sync; notifications after commit.
3. **Party:** accept (fan-out to members), engine (fan-out of each write to the run's rows + dedupe of group deeds), every other progress write path (deliver, custom tick, internal single, stage advance, `quest_set_stage`), turn-in (one claim, N payouts), membership drift (lazy sync against `party_members`).

### DB Changes (summary — §3.8)
locations-service only, migration `067_quest_fail_party_c`: columns on `quests`, `quest_stages`, `character_quests`; new table `quest_party_runs`.

### Risks
- **FEAT-220 not yet implemented** — stage C touches the same functions; start strictly after FEAT-220 DONE, re-read code.
- **Divergence of party rows** (per-member rows with shared counters) if some write path forgets the fan-out → single helper used by every path + QA test per path.
- **Duplicate counting of one group deed** (battle/dungeon/escort) → `meta.group_ref` + per-run receipt.
- **Turn-in vs expiry race** with a collect take already sent → turn-in reservation (§3.2.3).
- **Membership drift without events** (party-service emits nothing) → lazy sync at every read/turn-in + sweep pass.
- **Sweep loop is a new background task** in locations-service → kill switch, disabled under pytest, bounded batches, claims idempotent.
- **Hand-made SQLite DDL in many tests** → new columns/tables must be added (QA/BE).

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Principles
- **Failure is a terminal status** of a `character_quests` row: `status = 'failed'` + `failed_at`, `fail_reason`, `fail_text`. One claim: `UPDATE character_quests SET status='failed', … WHERE id IN (…) AND status='active'` — rowcount decides who notifies. History, prerequisites, dailies keep reading `status='completed'` only → a failure never counts as a completion and never pays.
- **Correctness is lazy, timeliness is a sweep.** Every read/write path treats an overdue row as not active (`deadline_at > :now` predicate) and fails it on touch; a background sweep in locations-service only makes the failure + notification happen on time for players who are offline.
- **Party quest = one run + per-member rows with mirrored progress.** Every participant has a normal `character_quests` row (so history, prerequisites, dailies, `complete_quest` events, dialogue conditions, journal all keep working per character) linked by `party_run_id`; every progress/stage write to one row is mirrored to all active rows of the run in the same transaction; the run row is the single claim for turn-in.
- Quests without the new settings behave exactly as today (all new columns NULL/0).
- New module **`app/quest_failure.py`** (fail claim, expiry, fail-condition evaluation, refresh, sweep) and **`app/quest_party.py`** (runs, mirror writes, membership sync, party turn-in payout) + **`app/party_read.py`** (read-only party tables).

### 3.1 Time limits
- `quests.time_limit_minutes INT NULL` (1..43 200 = 30 days; NULL = no limit). At accept `character_quests.deadline_at = now + limit` (naive UTC, app clock `_utcnow()`). Party run: one deadline for all rows (copied).
- Admin edits of the limit apply to **new** accepts only (existing deadlines unchanged — decision 3).
- Stages (FEAT-220) do not reset or extend the deadline; the limit covers the whole quest (decision 4).
- **Predicate** `(cq.deadline_at IS NULL OR cq.deadline_at > :now)` added next to `cq.status = 'active'` in: engine SELECT (`_advance_matching_objectives`), `update_quest_progress`, `_DELIVERY_SQL`, `check_quest_completable`, turn-in offers, stage-B `advance_stages` / `enter_stage` claims, dialogue `quest_effect` lookup. An overdue row never progresses even before it is formally failed.
- **Expiry claim** (`quest_failure.expire_due(session, character_id=None, limit=500)`): select ids `status='active' AND deadline_at <= :now AND (turn_in_started_at IS NULL OR turn_in_started_at < :now - 10 min)` → fail claim with `fail_reason='timeout'`, `fail_text='Время вышло'`, `failed_at = deadline_at` (the real moment). Party rows: the whole run (all active rows + run row `failed`).

#### 3.1.1 Turn-in vs expiry (`POST /quests/{id}/complete`)
After all validation (completable, place, option, fail conditions) and **before** the collect take: **turn-in reservation** `UPDATE character_quests SET turn_in_started_at = :now WHERE id=:cq AND status='active' AND (deadline_at IS NULL OR deadline_at > :now OR turn_in_started_at > :now - 10 min)`; commit. 0 rows → re-read: failed/expired → **409 «Время на задание вышло»** (+ lazy fail claim). Once reserved, the completion claim does **not** look at the deadline, and the expiry sweep skips the row for 10 minutes (`TURN_IN_RESERVATION_MINUTES = 10`), so a turn-in started before the deadline always finishes (items taken → reward paid). A crashed turn-in can be retried within the window; after it the row expires normally. The completion claim itself stays `status='active' → 'completed'` (+ stage-B `current_stage_id` condition) — expiry and completion are mutually exclusive by status.
- Expiry during a battle: the battle's events arrive after the deadline → not counted (predicate); the quest fails. No pause (decision 5).

#### 3.1.2 Retake after failure
- `quests.retry_cooldown_minutes INT NULL` (0..43 200; NULL/0 = retake right away) and `quests.fail_is_final TINYINT(1) DEFAULT 0` (a failure closes the quest for this character forever).
- `_last_failures(session, character_id, quest_id=None)` → `{quest_id: (failed_at, reason)}` of failure rows **with a penalising reason** (`timeout | condition | dialogue | admin | abandoned`; party-drop reasons `party_left | party_disbanded` never penalise — decision 9).
- Accept: final → **400 «Задание провалено — взять его снова нельзя»**; cooldown running → **400 «Задание можно взять снова после ДД.ММ ЧЧ:ММ (МСК)»**. Failure never satisfies `quest_completed` and does not block a non-repeatable quest (it was never completed).
- NPC board `player_status` gains `cooldown` (with `available_again_at`) and `failed_final`; `active > completed > failed_final > cooldown > available`.
- **Abandon** (`POST /quests/{id}/abandon`) of a quest with a time limit, a cooldown, final failure or fail conditions = failure with reason `abandoned` (status `failed`, cooldown applies — anti-dodge, decision 8); other quests keep `status='abandoned'` as today. Response `{detail, failed: bool}`; detail «Задание провалено (вы отказались)» when failed.

### 3.2 Failure by event
#### 3.2.1 Fail conditions (state-based, evaluated lazily + by the sweep)
- `quests.fail_conditions JSON NULL` (whole quest) and `quest_stages.fail_conditions JSON NULL` (only while `current_stage_id` = that stage). List ≤ 10, **any-of** (the first met condition fails the quest). Records reuse the FEAT-220 condition format `{kind, …params, not}` and the `quest_requirements` evaluator; `fail_text` = «Провал: » + the positive text of the met condition.
- Kinds allowed in fail conditions (`FAIL_CONDITION_KINDS`):

| kind | params | met when | text |
|---|---|---|---|
| `npc_dead` **new** | `npc_id` | `characters.npc_status = 'dead'` for that NPC (deleted NPC = **not** met + admin warning) | «погиб «N»» |
| `jailed` **new** | — | `characters.jailed_until > now` (FEAT-198) | «вы попали в тюрьму» |
| `has_item` (B) | `item_id`, `quantity` | bag count ≥ quantity (usually with `not` = «предмет утрачен») | «нет предмета «N»» with `not` |
| `quest_completed` (A) | `quest_id` | a rival quest completed | «выполнено задание «X»» |
| `quest_ending` (B) | `quest_id`, `stage_id` | a rival ending reached | «задание «X» завершено так: «E»» |
| `reputation_tier` (A) | `tier`, `region_id?` (default giver's region) | with `not` = reputation dropped | «репутация в крае ниже: T» |

  Open/unresolvable params → not met (a failure must never come from missing data — opposite of the take-requirement rule).
- **Evaluation points** (`quest_failure.refresh_character(session, character_id, now)` = expire_due + fail conditions + party sync for that character's active rows; commits only when something failed; returns failure messages for after-commit notify): `GET /quests/active`, `GET /npcs/{npc}/quests`, `GET /npcs/{npc}/turn-ins`, dialogue GET/choose with `character_id`, accept, complete (before the reservation; a met condition → **409 «Задание провалено: …»**), deliver. **Not** in the event engine (cost) — events may still advance a doomed row; the turn-in re-check makes that harmless.
- Party runs: per-character kinds (`jailed`, `has_item`, `reputation_tier`) fail only that participant's row; world kinds (`npc_dead`, `quest_completed`, `quest_ending`) are evaluated per row too — they become true for everyone, so the whole run ends naturally. A run with no active row left → run `failed`.

#### 3.2.2 Dialogue effect `quest_fail` (extends FEAT-220 `quest_effect`)
```json
{ "type": "quest_fail", "quest_id": 17, "from_stage_ids": [52], "fail_text": "Вы украли амулет" }   // from_stage_ids optional ≤10; fail_text ≤255 optional
```
Executed in `choose` with the same checks as `quest_set_stage` (character, ownership, lock, gate, conditions, implicit "quest active and stage in from"): fail claim with `fail_reason='dialogue'`, `fail_text` (default «Провалено в разговоре с «NPC»»); party row → whole run. Response `quest_update {quest_id, quest_title, failed: true, message «Задание «X» провалено: …»}`. Idempotent (second click: row not active → option hidden / 409 «Задание не взято»).

#### 3.2.3 Admin fail
`POST /locations/admin/quests/progress/cq/{character_quest_id}/fail` `{ "reason": "…≤255" | null, "scope": "character" | "party" }` (`get_admin_user`; `scope` default `party`, ignored for solo rows) → fail claim `fail_reason='admin'`, `fail_text` = reason or «Провалено администрацией» → `{ "failed_character_quest_ids": [..] }`; 404 when not active.

#### 3.2.4 Failure side effects
- `ready_notified_at` irrelevant; pending reward grants impossible (no completion). Collect take never runs for a failed row (reservation order).
- Stage-B history: the open `character_quest_stages` row gets `completed_at = failed_at`; `ending_stage_id` stays NULL.
- Notification (after commit, `quest_notify.notify_failures`): «Задание «X» провалено: <fail_text>» (+ « Взять снова можно после …» / « Задание закрыто навсегда»), category `progress`, `ws_type quest_update`, `ws_data.kind = failed`. One message per failed row; party members each get theirs.

### 3.3 Sweep (`quest_failure.sweep_loop`, locations-service startup)
- `@app.on_event("startup")` starts an asyncio task (pattern of skills-service consumer task); env `QUEST_SWEEP_ENABLED` (default **on**; never under pytest unless a test calls `sweep_once` directly), `QUEST_SWEEP_SECONDS` (default 60, min 15); first run after 30 s; added to `docker-compose.yml` `environment` of locations-service (+ prod override if it lists env).
- `sweep_once(now)`: (1) `expire_due(limit=500)`; (2) fail conditions for ≤200 active rows of quests that have fail conditions (quest or stage level), oldest `fail_checked_at` first (`ORDER BY fail_checked_at IS NOT NULL, fail_checked_at, id`), stamping `fail_checked_at`; (3) party sync for ≤200 active runs (oldest `checked_at` first). Each step its own commit; notifications after commit; exceptions logged, never kill the loop.
- **Why not character-service `econ_scheduler`:** it is off unless `ECON_TICK_ENABLED`, would need a new internal HTTP route and couples quests to the economy tick. **Why a loop at all:** without it a timed-out offline player never gets the failure notification and jail-based failures (temporary state) could be missed entirely. Correctness never depends on the loop.

### 3.4 Party quests
#### 3.4.1 Model
- `quests.is_party TINYINT(1) DEFAULT 0`. A party quest can **only** be taken by a party leader; solo accept is impossible (decision 11).
- `quest_party_runs`: `id, quest_id, party_id, leader_character_id (who accepted), status active|completed|failed, fail_reason, created_at, closed_at, checked_at`.
- Each participant: normal `character_quests` row + `party_run_id`; progress rows created as for any accept; `deadline_at` and stage-B `current_stage_id` identical across the run.
- Participants are **fixed at accept** (decision 12): members who join later are not added; nobody can be added afterwards (blocks reward farming by rotating members). Max = party size (≤4).
- `party_read.py`: `party_of(character_id) -> {party_id, leader_character_id, members: [ids accepted]} | None`, `party_members(party_id) -> set | None` (None = party gone). Plain SELECTs on `parties` / `party_members` (`status='accepted'`).

#### 3.4.2 Accept (`POST /quests/{id}/accept`, same route)
1. Caller must be the leader of a party (`party_of(cid).leader_character_id == cid`) → else **403 «Групповое задание берёт лидер отряда»**. Shown on the NPC board as a virtual requirement kind `party_leader` («лидер отряда (от 2 участников)») in `requirements` / `locked_reason` — not stored in DB.
2. Leader passes all existing checks (403/400 as today + cooldown/final).
3. For each other accepted member: `refresh_character`, then faction gate, requirements, active row, completed/daily block, cooldown/final — failing members are **skipped** with a reason (`{character_id, name, reason}`); no 4xx.
4. Participants (leader + eligible) < `PARTY_QUEST_MIN_PARTICIPANTS = 2` → **400 «Для группового задания нужен отряд хотя бы из двух участников, которым оно доступно»** + skipped reasons in the text.
5. One transaction: run row, N `character_quests` (deadline, first stage, `party_run_id`), progress rows, stage history `via='start'`. Any member's `IntegrityError` (concurrent accept) → whole accept 400 «Кто-то из отряда уже взял это задание — попробуйте снова».
6. After commit: members get «Лидер отряда «L» взял групповое задание «X»» (kind `party_accepted`).
Response `{detail, character_quest_id, party: {run_id, participants: [{character_id, name}], skipped: [{character_id, name, reason}]} | null}`.
Members' location / activity lock are not checked (decision 13).

#### 3.4.3 Shared progress (mirror writes)
- Helper `quest_party.run_rows(session, cq_id) -> [cq ids]` — active rows of the same run ordered by id (just `[cq_id]` for solo rows). **Every** path that writes progress or stage uses it:
  - engine `_advance_matching_objectives`: for a matched row with `party_run_id` → (a) if `meta.group_ref` is set, claim receipt `qpr:{run_id}:{group_ref}` (`_claim_event_key`, once per run per event, cached within the call so all objectives of that event pass); claim fails → skip this run for this event; (b) apply `SQL_ADVANCE_PROGRESS` to the progress row of the **same objective** in every run row (ascending cq id → consistent lock order), each producing its own transition (per-member notifications).
  - `complete_delivery`, `set_custom_objective_progress`, `update_quest_progress`: same mirror.
  - stage B: `advance_stages(run_rows)`, `enter_stage` for `quest_set_stage` applied to every run row (each its own claim, same target); `reconcile_holders` naturally covers all rows.
  - `quest_fail` / timeout / admin(`party`) → all run rows + run row.
- **Group deeds** (`meta.group_ref`, optional, additive to the batch contract): battle `battle:{battle_id}:{participant_id}` per defeated enemy; dungeon `dungeon:{session_id}:{stamp}`; escort `caravan:{caravan_id}:{stamp}`. Events without `group_ref` (posts, crafts, gathering, visits, talk, deliver) are individual deeds — each counts (sum). Solo rows ignore `group_ref`.
- `collect` objectives are **forbidden** in party quests (422 «В групповом задании вместо «Собрать предмет» используйте «Доставить предмет НПС»») — the bag is per character (decision 15). `deliver` by any participant counts for all.
- Invariant: all active rows of a run have equal progress and stage. Admin "objective reset/raise" already touches all holders.

#### 3.4.4 Membership drift (lazy sync, no party-service change)
`quest_party.sync_run(session, run_id, now)`: `members = party_read.party_members(run.party_id)`; for every active row whose character ∉ members → fail claim `fail_reason='party_left'`, text «Вы покинули отряд»; party gone (`None`) → all rows `party_disbanded`, «Отряд распался». No active row left → run `failed`. Called from: `refresh_character` (runs of the character), engine before mirroring (one SELECT per run per call), turn-in, accept (candidates' old runs), sweep step 3.
- **Leader leaves** (party-service promotes the earliest member): only the leader's row fails; the run continues; the turn-in passes to the new leader.
- **Rejoining** the same party does not restore participation (row already failed).
- Penalty: party-drop reasons never start a cooldown.

#### 3.4.5 Turn-in (`POST /quests/{id}/complete`, same route)
- Caller's row has `party_run_id` → sync run; caller must be the **current party leader** and an active participant; if the current leader is not an active participant, **any** active participant may turn in (decision 14). Otherwise **403 «Групповое задание сдаёт лидер отряда»**.
- Completable check, NPC place (caller's gate), reward option (chosen once for all), stage-B ending — on the caller's row (identical for all). Fail conditions checked for the caller; other participants who fail at this moment simply drop out.
- XP multipliers fetched per participant **before** the claim (≤4 HTTP calls).
- Reservation on the caller's row; then **run claim** `UPDATE quest_party_runs SET status='completed' … WHERE id=:run AND status='active'` (0 → 409 «Задание уже сдано»), then `complete_quest_record` per active participant row (+ `expected_stage_id`), then per participant in the **same commit**: gold ledger op key `quest_reward:cq:{that participant's cq_id}` (existing key format), XP via a **no-commit** `add_experience` variant (`commit=False`), grants rows, `reward_snapshot` on each row. One commit for everybody.
- After commit, per participant: grants delivery, reputation / fame / faction points / cumulative stats / `complete_quest` auto-progress / unlock notices (existing helpers looped), notification to non-callers «Отряд сдал задание «X»: +G марок, +E опыта» (kind `party_completed`).
- Who gets a reward: every participant still active at turn-in (still in the party, not failed), wherever they are (decision 16). Each reward = the full quest reward (not split, decision 17).
- Response + `party_rewards: [{character_id, name, reward_currency, reward_exp}]`.

#### 3.4.6 Abandon in a party
A participant's abandon drops only their row (`fail_reason='party_left'`, no cooldown); the leader's abandon is the same (decision 18). The run fails when no active row is left.

### 3.5 Interaction with stages / branches (FEAT-220)
- Stage fail conditions apply only on that stage; a branch can lead to failure via `quest_fail` on a dialogue option instead of an ending.
- Timeout on any stage fails the quest; time is not reset by stages.
- Party: a branch choice (`quest_set_stage`) or `quest_fail` made by **any** participant applies to the whole run (decision 19); concurrent choices — first claim wins (rows of the run are moved in ascending id order; the loser's 409).
- `reconcile_holders` (admin edits) treats run rows like any holders — the mirror invariant holds because the same edit applies to all.

### 3.6 Notifications (`quest_notify.py`)
New kinds: `failed`, `party_accepted`, `party_completed` (category `progress`, `ws_type quest_update`). Priority inside one batch per row: failed > ready > stage > objective_done. No pre-expiry reminder in this stage (decision 7).

### 3.7 API contracts (locations-service, under `/locations`, Pydantic v1)

**Admin quests (`get_admin_user`)**
- `QuestCreate` / `QuestUpdate` + `time_limit_minutes: Optional[conint(ge=1, le=43200)]`, `retry_cooldown_minutes: Optional[conint(ge=0, le=43200)]`, `fail_is_final: bool = False`, `fail_conditions: Optional[List[dict]]` (≤10, normalised by `normalize_fail_conditions` with `FAIL_CONDITION_KINDS`), `is_party: bool = False`; `QuestStageWrite` + `fail_conditions`. `QuestRead` / `QuestStageRead` + same; `QuestListItem` + `time_limit_minutes`, `is_party`.
- 422 (Russian): unknown kind / bad params / missing NPC/item/quest/stage, `fail_is_final` with `retry_cooldown_minutes` > 0 («Выберите: откат или окончательный провал»), `is_party` with a `collect` objective (any stage). Warnings: fail-condition NPC deleted, rival quest = this quest.
- Quest delete referenced in another quest's fail conditions → 409 «Квест используется в условиях провала задания «X»».
- `GET /admin/quests/{id}/progress` holders + `deadline_at`, `party_run_id`, `party_participants: [{character_id, name, status}]`.
- **New** `POST /admin/quests/progress/cq/{character_quest_id}/fail` (§3.2.3).

**Admin dialogue** — `quest_effect` accepts `type: "quest_fail"` (§3.2.2), validated like `quest_set_stage`.

**Player**
- `GET /npcs/{npc}/quests` items + `time_limit_minutes`, `retry_cooldown_minutes`, `fail_is_final`, `is_party`, `fail_conditions: [{text}]` (quest-level only, faction-masked), `player_status ∈ {active, completed, failed_final, cooldown, available}`, `available_again_at` also for cooldown; requirements include `party_leader` for party quests.
- `POST /quests/{id}/accept` → `{detail, character_quest_id, party | null}`; new errors 400 cooldown / final / min participants, 403 not leader.
- `GET /quests/active` items + `deadline_at: datetime | null`, `seconds_left: int | null` (server-computed), `time_limit_minutes`, `fail_conditions: [{text}]` (quest + current stage), `party: {run_id, party_id, leader_character_id, is_leader, can_turn_in, participants: [{character_id, name, avatar, active: bool}]} | null`.
- **New** `GET /quests/failed?character_id&page&page_size` (private access, paging like completed) → `{items: [{character_quest_id, quest_id, title, accepted_at, failed_at, fail_reason, fail_text, party: bool, available_again_at: datetime|null, final: bool, stages: [...] (B path)}], total, page, page_size}`.
- `POST /quests/{id}/complete` — new 409 «Время на задание вышло», 409 «Задание провалено: …», 403 «Групповое задание сдаёт лидер отряда», 409 «Задание уже сдано»; response + `party_rewards`.
- `POST /quests/{id}/abandon` → `{detail, failed}`.
- Dialogue `choose`: `quest_update` + `failed: bool`.

**Internal** — batch events: optional `meta.group_ref: str ≤ 100` (additive; ignored for solo rows). No other contract change.

### 3.8 DB changes — locations-service `067_quest_fail_party_c` (revises `066_quest_stages_b`, 22 chars)
Idempotent (inspector per step), FK-index rule respected.
```sql
ALTER TABLE quests ADD COLUMN time_limit_minutes INT NULL,
                   ADD COLUMN retry_cooldown_minutes INT NULL,
                   ADD COLUMN fail_is_final TINYINT(1) NOT NULL DEFAULT 0,
                   ADD COLUMN fail_conditions JSON NULL,
                   ADD COLUMN is_party TINYINT(1) NOT NULL DEFAULT 0;
ALTER TABLE quest_stages ADD COLUMN fail_conditions JSON NULL;
CREATE TABLE quest_party_runs (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  quest_id BIGINT NOT NULL,              -- FK fk_qpr_quest -> quests.id ON DELETE CASCADE
  party_id INT NOT NULL,                 -- no FK (party-service table, rows deleted on disband)
  leader_character_id INT NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'active',   -- active | completed | failed
  fail_reason VARCHAR(20) NULL,
  created_at DATETIME NOT NULL,
  closed_at DATETIME NULL,
  checked_at DATETIME NULL,
  KEY ix_qpr_quest (quest_id),
  KEY ix_qpr_status_checked (status, checked_at)
);
ALTER TABLE character_quests ADD COLUMN deadline_at DATETIME NULL,
                             ADD COLUMN failed_at DATETIME NULL,
                             ADD COLUMN fail_reason VARCHAR(20) NULL,   -- timeout|condition|dialogue|admin|abandoned|party_left|party_disbanded
                             ADD COLUMN fail_text VARCHAR(255) NULL,
                             ADD COLUMN turn_in_started_at DATETIME NULL,
                             ADD COLUMN fail_checked_at DATETIME NULL,
                             ADD COLUMN party_run_id BIGINT NULL,
  ADD KEY ix_cq_party_run (party_run_id),
  ADD CONSTRAINT fk_cq_party_run FOREIGN KEY (party_run_id) REFERENCES quest_party_runs(id) ON DELETE SET NULL,
  ADD KEY ix_cq_char_status_failed (character_id, status, failed_at),
  ADD KEY ix_cq_status_deadline (status, deadline_at);
```
No backfill (all old rows: no deadline, not party). `status` stays VARCHAR(20) — `'failed'` fits; `active_slot` unchanged (failed = NULL slot). Downgrade: drop FK/indexes/columns/table (lossy: failures turn into… rows with `status='failed'` are converted to `'abandoned'` first so old code reads them). Models: `Quest` + 5 columns, `QuestStage.fail_conditions`, `CharacterQuest` + 7 columns, `QuestPartyRun`. Fixture DDL in existing tests + `parties` / `party_members` DDL for party tests. No permissions (admin stays `get_admin_user`), no other service schema.

### 3.9 Security
- Accept of a party quest: JWT + ownership of the leader character + activity lock of the leader; members are read from DB (never from the request). Turn-in: ownership + leader rule server-side.
- Fail effect / branch from dialogue: same server-side checks as FEAT-220 (conditions, gate, ownership, lock); `fail_text` from admin data only.
- Party data exposed to a participant: names/avatars of the run's participants only (already public via `/party/by-location`); no other party info.
- All new JSON normalised (whitelist kinds, ≤10, bounded ints, unknown keys dropped); `group_ref` ≤100 chars, used only inside a parameterised receipt key (truncated/hashed to fit `source_key` VARCHAR(128) — `qpr:{run}:{sha1(group_ref)[:32]}` if longer).
- Rate limiting: no nginx change (accept/complete keep existing limits; sweep is internal).
- Anti-abuse table:

| Risk | Guard |
|---|---|
| Rotating members to farm rewards | participants fixed at accept; late joiners never added |
| Same character in two runs / solo + party | `uq_character_quest_active` per row |
| One kill counted by every member | `group_ref` receipt per run |
| Double payout of a run | run claim + per-row completion claim + per-row ledger key + grants |
| Turn-in after deadline | reservation condition; claim mutually exclusive with expiry by status |
| Dodging the cooldown by abandoning | abandon of timed/conditioned quests = failure |
| Dodging a fail condition by not opening the journal | sweep + turn-in re-check |
| Leaving the party to keep the quest solo | leaver's row fails |

### 3.10 Frontend (TypeScript, Tailwind + design-system classes, no `React.FC`, 360px+, all API errors shown in Russian)
- **Admin `QuestEditor.tsx`** — section «Время и провал»: «Лимит времени» (number + unit минуты/часы/дни, empty = без лимита), «Взять снова после провала через» (same input) / checkbox «Провал окончательный» (mutually exclusive), «Условия провала» (shared condition list editor — extract from FEAT-220 `DialogueOptionLogicEditor` into `QuestConditionListEditor.tsx` with an `allowedKinds` prop; new kinds `npc_dead` (NPC picker), `jailed`); checkbox «Групповое задание (берёт лидер отряда, награда каждому)» with hint and client-side warning about `collect`. **`QuestStagesEditor.tsx`**: per-stage «Условия провала на этом этапе». **`DialogueOptionLogicEditor.tsx`**: effect type select «Перевести на этап» / «Провалить задание» (+ «Текст провала»). **`QuestProgressPanel.tsx`**: deadline column, party badge with participants, button «Провалить» (confirm; for party rows radio «только этого игрока / весь отряд»).
- **Player `QuestDetail.tsx`**: timer «Осталось 1 ч 12 мин» (from `seconds_left`, ticking locally every second/minute, amber < 25 %, red < 10 %; on 0 → «Время вышло» + journal refetch); «Провал, если: …» list; party block «Групповое задание» + participants (left ones struck-through) + «Сдаёт лидер отряда» (turn-in button only when `can_turn_in`). **`QuestsTab.tsx`**: third tab «Проваленные» → new `QuestFailedList.tsx` (title, date, reason text, «Можно взять снова: …» / «Закрыто навсегда», party mark), paging like history. **`QuestJournalList.tsx`**: small timer chip. **`NpcQuestsModal.tsx`**: chips «Лимит: 2 ч», «Групповое», «Откат N мин»/«Провал окончательный»; statuses cooldown («Можно взять снова: …») and failed_final; accept of a party quest shows a confirm and then a result card with participants + skipped reasons. **`NpcDialogueModal.tsx`**: `quest_update.failed` → red toast + `quest-updated` event. **`useQuestTurnIn.tsx`**: new 403/409 messages; party rewards summary in the success card.
- **`types/quests.ts`**: `QuestFailCondition`, `QuestPartyInfo`, `QuestPartyParticipant`, `FailedQuestItem`, `FailedQuestPage`, `QuestFailEffect`, fail reason labels, new player statuses.

### 3.11 Data flow
```
Accept(party) → leader check (party_read) → member eligibility → run + N rows (deadline) → commit → notify members
Event → engine (status active AND deadline > now) → party row? group_ref receipt → mirror SQL_ADVANCE_PROGRESS to run rows
      → advance_stages(run rows) → commit → notify each member
Read (journal/board/dialogue/turn-in) → refresh_character: expire_due + fail conditions + sync runs → commit → notify failed
Sweep (60 s) → expire_due | fail conditions (round robin) | sync runs → notify
Turn-in → checks → fail conditions → reservation (deadline) → collect take → run claim → N row claims → N payouts (1 commit)
        → after commit: grants / rep / fame / faction / stats / notify participants
Dialogue quest_fail → checks → fail claim (run) → commit → notify
```

### 3.12 Test plan (QA)
- **Migration 067**: upgrade on empty + half-applied schema, downgrade (failed → abandoned), head pins.
- **Compat**: FEAT-219/220 scenarios unchanged for quests without new settings; journal `deadline_at = null`, `party = null`.
- **Time**: deadline at accept; event after deadline not counted; journal read after deadline → failed + notification once; sweep expires an offline row; reservation: turn-in started before deadline completes after it; turn-in after deadline → 409, nothing taken; sweep skips a reserved row ≤10 min; real-MySQL race sweep vs turn-in → exactly one outcome.
- **Cooldown / final**: accept 400 texts; board statuses; failure not counted as completion (prerequisite stays unmet); abandon of timed quest → failed + cooldown; abandon of plain quest unchanged.
- **Fail conditions**: each kind (`npc_dead`, `jailed`, `has_item` not, `quest_completed`, `quest_ending`, `reputation_tier` not); stage-scoped only on its stage; missing NPC → not met; turn-in 409; sweep round robin stamps `fail_checked_at`.
- **Dialogue `quest_fail`**: fails, hidden afterwards, idempotent, party → whole run.
- **Admin**: validations 422/409, admin fail (character / party scope), progress fields.
- **Party**: accept by non-leader 403; skipped members with reasons; <2 participants 400; concurrent accept → one run; mirror for kill/deliver/custom tick/internal single/stage advance/branch; battle with 2 members and 3 mobs → +3 (group_ref), two battles → sum; posts by two members → sum; member leaves → row failed, others continue; leader leaves → new leader turns in; disband → all failed; late joiner not added; turn-in by non-leader 403; payout to every active participant once (gold ledger per row, XP no-commit variant, grants per row), concurrent turn-ins by two members → one payout set; collect in party quest 422.
- **Emitters** (battle / dungeon / character services): `group_ref` present and stable; no other payload change.
- **Security**: foreign character 403 on failed history; party info only for participants; injection-like strings stored verbatim.

### 3.13 Decisions taken by default (to confirm with the user)

#### Decisions to confirm with the user
1. **Провал — отдельный статус** «Провалено»; провал не считается выполнением (не открывает следующие квесты цепочки) и ничего не платит.
2. **Лимит времени — на весь квест**, от момента взятия, от 1 минуты до 30 дней; часы идут и когда игрок не в игре.
3. **Если админ поменял лимит**, у тех, кто квест уже взял, срок не меняется.
4. **Этапы не продлевают время** — лимит общий на квест (лимит на отдельный этап — позже, если понадобится).
5. **Время вышло во время боя** — убийства после срока не засчитываются, квест провален. Но если игрок **начал сдачу до срока**, сдача завершится и награда будет выдана.
6. **Откат после провала** настраивается админом (по умолчанию — взять снова можно сразу); есть галочка «провал окончательный» — тогда квест закрыт для персонажа навсегда.
7. **Напоминание «осталось 10 минут»** не делаем в этом этапе; приходит только уведомление о провале.
8. **Отказ от квеста с лимитом/откатом/условиями провала = провал** (с откатом), чтобы нельзя было «сбросить» таймер отказом. Обычные квесты отменяются как раньше.
9. **Выход из отряда не наказывается откатом** — квест у вышедшего просто проваливается.
10. **Условия провала**: погиб НПС, персонаж попал в тюрьму, пропал предмет, выполнен «соперничающий» квест или его концовка, репутация упала ниже порога; плюс ответ в диалоге «провалить задание» и ручной провал админом. «Проиграл бой» — позже.
11. **Групповой квест берёт только лидер отряда**, нужно минимум 2 участника, которым квест доступен; в одиночку групповой квест взять нельзя.
12. **Состав фиксируется при взятии**: кто вступил в отряд позже, квест не получает (защита от «прокрутки» участников ради наград).
13. **Участникам не нужно быть рядом** с лидером при взятии; кому квест недоступен (уровень, требования, откат), тот его не получает — лидер видит список и причины.
14. **Сдаёт групповой квест лидер отряда**; если лидер ушёл — новый лидер; если новый лидер не участник квеста — любой участник.
15. **«Собрать предмет» в групповых квестах запрещён** (сумки у всех свои) — вместо него «Доставить предмет НПС», доставка любого участника засчитывается всем.
16. **Награду получают все участники, кто остался в отряде** на момент сдачи, где бы они ни были.
17. **Награда не делится** — каждый участник получает полную награду квеста.
18. **Отказ участника или лидера от группового квеста** выводит из квеста только его; квест проваливается, когда не осталось ни одного участника или отряд распался.
19. **Выбор ветки или «провал» в диалоге любым участником** действует на весь отряд.
20. **Одно убийство/одно подземелье/один караван засчитывается отряду один раз**, даже если участвовали все; посты, крафт, сбор — каждый свой засчитывается.
21. **Игроку видны условия провала** («Провал, если: погибнет «Староста»») — чтобы провал не был неожиданным.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Rules: locations-service backend tasks #1–#3 touch the same files → **sequential**, Edit only (never Write) on shared files, re-read before editing. **Task #1 starts only after FEAT-220 is DONE** (FEAT-220 agents edit the same functions). All agents: **no git commit / push / stash / reset / checkout**; py_compile / pytest / tsc / build inside Docker (no node on host).

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Foundation: migration `067_quest_fail_party_c` (§3.8, idempotent, downgrade converts failed→abandoned), models (`Quest`, `QuestStage`, `CharacterQuest`, new `QuestPartyRun`), schemas (§3.7 admin fields, `normalize_fail_conditions`, `quest_fail` effect normaliser), new requirement kinds `npc_dead`, `jailed`, virtual `party_leader` in `quest_requirements.py`; admin quest CRUD validations/warnings/409 (fail conditions references, `is_party` + collect, final vs cooldown); `party_read.py`; skeletons `quest_failure.py` (`fail_rows` claim, `expire_due`) and `quest_party.py` (`run_rows`); fixture DDL of existing tests (+ `parties`, `party_members`) so the full suite stays green | Backend Developer | DONE | `alembic/versions/067_quest_fail_party_c.py`, `app/models.py`, `app/schemas.py`, `app/quest_requirements.py`, `app/crud.py` (admin quest section), `app/party_read.py` (new), `app/quest_failure.py` (new), `app/quest_party.py` (new), `app/tests/conftest.py` + hand-made DDL | **FEAT-220 DONE** | upgrade twice + `downgrade -1` OK on local MySQL; admin round-trip of the new fields; every 422/409 Russian; full locations pytest green; py_compile OK |
| 2 | Time limits + failure: deadline at accept; deadline predicate in engine / internal single / deliveries / completable / turn-in offers / stage claims; `refresh_character` at all read points (§3.2.1); fail conditions evaluation (quest + stage); turn-in reservation + 409s; cooldown / final in board + accept; abandon semantics; dialogue `quest_fail` effect; admin fail route; `GET /quests/failed`; journal fields (`deadline_at`, `seconds_left`, `fail_conditions`); notifications `failed`; sweep loop + startup + env (`QUEST_SWEEP_ENABLED`, `QUEST_SWEEP_SECONDS` in `docker-compose.yml`); docs `docs/services/locations-service.md` | Backend Developer | DONE | `app/quest_failure.py`, `app/crud.py` (player quest + engine), `app/main.py` (accept, active, failed, complete, abandon, dialogue choose, admin fail, startup), `app/quest_stages.py` (predicate in claims), `app/quest_notify.py`, `app/schemas.py`, `docker-compose.yml`, docs | #1 | A timed quest fails on read and by the sweep (one notification); turn-in started before the deadline completes; cooldown/final enforced; each fail-condition kind fails the quest; `quest_fail` option works; FEAT-219/220 tests green; py_compile OK |
| 3 | Party quests: accept fan-out (§3.4.2) with skipped reasons; `quest_party.py` mirror writes in engine (+ `group_ref` receipt), deliver, custom tick, internal single, stage advance / `quest_set_stage` / `quest_fail` for the run; `sync_run` (lazy + sweep step 3); turn-in by leader with run claim + per-participant payout in one commit (`add_experience(commit=False)` variant), after-commit effects per participant; abandon in party; journal `party` block; board `party_leader` requirement; admin progress party fields; notifications `party_accepted` / `party_completed`; docs | Backend Developer | DONE | `app/quest_party.py`, `app/party_read.py`, `app/crud.py`, `app/main.py` (accept, complete, abandon, batch), `app/quest_stages.py`, `app/quest_notify.py`, `app/schemas.py`, docs | #2 | Two characters in one party: leader accepts → both hold it; a battle with both vs 3 mobs counts 3; posts by both sum; member leaves → only his row fails; turn-in by leader pays both exactly once; non-leader 403; py_compile OK |
| 4 | Emitters: `meta.group_ref` — battle-service per defeated enemy (`battle:{id}:{participant_id}`, add `participant_id` to `_resolve_defeated_enemies`), dungeon-service (`dungeon:{session}:{stamp}`), character-service escort (`caravan:{caravan_id}:{stamp}`); docs of the three services | Backend Developer | DONE | `battle-service/app/main.py`, `dungeon-service/app/gameplay.py`, `character-service/app/caravan_escort_crud.py`, `docs/services/{battle,dungeon,character}-service.md` | **FEAT-220 DONE** (parallel with #1–#3: other services) | Payloads carry a stable `group_ref`; existing emitter tests green; py_compile OK |
| 5 | Admin frontend: «Время и провал» section, `QuestConditionListEditor.tsx` (extracted, `allowedKinds`), stage fail conditions, «Групповое задание», dialogue effect «Провалить задание», progress panel deadline / party / «Провалить»; error mapping; types | Frontend Developer | DONE | `AdminNpcsPage/QuestEditor.tsx`, `QuestStagesEditor.tsx`, `DialogueOptionLogicEditor.tsx`, `QuestConditionListEditor.tsx` (new), `QuestProgressPanel.tsx`, `validationErrors.ts`, `types/quests.ts` | #1 | Admin builds a timed quest with fail conditions and a party quest from the UI; 409/422 readable; existing quests open/save unchanged; 360px; `npx tsc --noEmit` + `npm run build` OK |
| 6 | Player frontend: journal timer + fail conditions + party block + leader-only turn-in; tab «Проваленные» (`QuestFailedList.tsx`); NPC board chips / statuses / party accept result; dialogue fail toast; turn-in errors + party rewards | Frontend Developer | DONE | `ProfilePage/QuestsTab/{QuestsTab,QuestDetail,QuestJournalList,QuestFailedList (new),questModel,useQuestTurnIn}.ts(x)`, `pages/LocationPage/{NpcQuestsModal,NpcDialogueModal}.tsx`, `types/quests.ts` | #2, #3, #5 (shared types) | Timer counts down and flips to failed without reload (WS refresh); failed tab lists reasons and retake time; party participants visible; all errors shown; 360px; tsc + build OK |
| 7 | QA — locations-service tests per §3.12 (migration, compat, time, reservation race on real MySQL session, cooldown/final, fail conditions, `quest_fail`, admin, party incl. mirror per path, group_ref dedupe, membership drift, payout once, security) | QA Test | DONE | `app/tests/test_quest_fail_qa.py` (new, 75), `app/tests/test_quest_party_qa.py` (new, 35) — extend the developers' `test_quest_fail_party_foundation.py`, `test_quest_time_failure.py`, `test_quest_party.py` | #1, #2, #3 | `pytest` green in the locations-service container; every §3.12 case covered |
| 8 | QA — emitter tests: `group_ref` in battle-service, dungeon-service, character-service | QA Test | DONE | `battle-service/app/tests/test_quest_battle_events.py`, dungeon `test_*quest*`, character `test_*escort*` | #4 | pytest green in the three containers |
| 9 | Demo: extend «Тропа Скитальца» (scratchpad script next to `demo_chain_219.py` / `demo_chain_220.py`, ids from FEAT-219/220 §6) with quests 6 and 7 below via the admin API; record ids + how-to-verify in §6 | Backend Developer | DONE | none in the repo (scratchpad script) | #1–#4 (+ FEAT-220 #7 done) | Quests 6/7 and the dialogue option exist, load in the admin editors without warnings |
| 10 | Review: contracts (Pydantic ↔ TS), security checklist, py_compile / pytest (4 services) / tsc / build, **live verification** in Chrome on localhost with demo quests 6/7: timer in journal, expiry → failed tab + bell notification, cooldown on the board, turn-in just before the deadline, `quest_fail` dialogue option, NPC-death fail condition (admin sets NPC dead or kills it), party accept by leader (two characters of two test users in one party), shared kill counter from a joint battle, member leaves → his row failed, leader turn-in pays both, admin fail; FEAT-219/220 demo chain still works; zero console errors; 360px | Reviewer | PASS | all | #1–#9 | Checklist passed, live verification documented in §5 |

### Demo quests (task #9) — «Тропа Скитальца», quests 6 and 7
**Quest 6 «Гонец до заката»** (NPC A gives, turn-in at NPC B, `time_limit_minutes = 5` for the live check — the script prints how to set it to 60 afterwards, `retry_cooldown_minutes = 2`, reward 60 марок): objectives `talk_to` NPC B («Передать весть скупщику»). Fail conditions: `npc_dead {NPC B}`. Dialogue option at NPC B «Оставить письмо себе» → `quest_fail {quest 6, fail_text «Вы утаили письмо»}`. Verify: (a) finish in time → reward; (b) wait 5 min → failed tab + bell, board shows cooldown 2 min; (c) take again → choose «Оставить письмо себе» → failed.
**Quest 7 «Облава»** (NPC A, `is_party = true`, journal turn-in, reward 50 марок + 30 опыта each): `kill_mob_any ×3` with `region_id` = A's region. Verify with two characters (two test users) in one party: leader accepts → both hold it; one joint battle vs 2 mobs → 2/3 for both; a solo battle of the member → 3/3 for both; leader turns in → both paid once; second run: member leaves the party → his row failed («Вы покинули отряд»), leader continues.

#### Demo quests 6–7 — as created locally (2026-12-14, LOCAL DB only)

Script (idempotent; quests matched by title + NPC, objective ids kept by sort_order; tree matched by NPC + title): scratchpad `demo_chain_221.py` (session-specific; next to `demo_chain_220.py`, which it imports for the HTTP helpers / login / tree of Дастин). `python demo_chain_221.py [--long] [--dry-run] [--force]`: default quest 6 limit = **5 min** (live check), `--long` = 60 min (new accepts only — existing deadlines stay); the tree of Дастин is re-sent whole (all FEAT-220 nodes/options unchanged + the new answer) and is **not** overwritten if it was hand-edited since (`--force` to override). Admin creds from env `CHALDEA_ADMIN_LOGIN` / `CHALDEA_ADMIN_PASSWORD` (default = local dev admin); hard-wired to `http://localhost`. Re-run keeps quest/objective ids (checked); tree node/option ids are re-created on each save (nothing refers to them). Both quests and tree 12 load with `warnings: []`. Tree 11 (Петя) not touched.

| # | Quest (id) | Giver | Type | Turn-in | Time / failure | Objectives (id) | Reward |
|---|---|---|---|---|---|---|---|
| 6 | «Гонец до заката» (990030) | Петя 33 | repeatable | **at NPC B** Дастин 63 | `time_limit_minutes 5`, `retry_cooldown_minutes 2`, not final; fail condition `npc_dead` 63 («погиб «Дастин Дурлэ»») | 990053 `talk_to` 63 ×1 «Передать весть скупщику…» | 60 марок |
| 7 | «Облава» (990031) | Петя 33 | repeatable, **`is_party`** | journal | — | 990054 `kill_mob_any` ×3 `region_id 9` (общий счёт отряда) | 50 марок + 30 опыта each participant |

**Dialogue tree 12 «Дастин Дурлэ — скупщик Лагеря Теней»** — root now: «Чем торгуешь?», «Покажу редкий товар.» (`has_item` 13 ×10, locked), «Хочу продать амулет.» (quest 5 branch), **«Оставить письмо себе.»** → `quest_fail {quest_id 990030, fail_text «Вы утаили письмо»}` (no `from_stage_ids`; implicitly hidden unless quest 6 is active), «Ухожу.»; new answer node «Дастин провожает взглядом письмо…» → «Ухожу.».
Deviations from the spec above: both quests are **repeatable** (so the reviewer can run success / expiry / dialogue failure / several party runs on one character; cooldown still applies after a failure); no prerequisites (FEAT-220 review wiped quest-1 completions of 761/763/764); party verification uses the existing local party **9402 «Тени Стола»** (leader Ашари 763 + Аэлис 761 + Годрик 764, all user 4 = the local admin account, all at Холм Эха 197) because the passwords of the two-user pair (19 / user 3, 30 / user 5) are not known locally and both stand on a non-existent location 15.

Verified via API right after creation (`verify_221_demo.py` in the scratchpad; character 763 / party 9402; everything cleaned afterwards — 0 `character_quests` / runs / receipts for 990030–990031, the new notifications of user 4 deleted, Дастин back to `alive`):
- Board of Петя for 763: q6 `available`, `time_limit_minutes 5`, `retry_cooldown_minutes 2`, `fail_conditions [«погиб «Дастин Дурлэ»»]`; q7 `is_party: true`, requirement `party_leader` «лидер отряда (от 2 участников)» met. For 761 (member, not leader): q7 `locked_reason` «Нужно: лидер отряда (от 2 участников)».
- q6 accept → journal `deadline_at` +5 min, `seconds_left 299`, fail conditions listed; Дастин root for 763 (read-only filter in the container) shows «Оставить письмо себе.».
- Expiry (deadline moved 1 min into the past by SQL) → journal read fails it: «Проваленные» `timeout` «Время вышло», `available_again_at` = failed_at + 2 min; board `player_status: cooldown`; re-accept → 400 «Задание можно взять снова после 13.12 09:59 (МСК)»; Дастин's root hides «Оставить письмо себе.».
- Dialogue failure (crud `apply_dialogue_option` in the container — the HTTP choose needs 763's intent post at 453): `quest_update.failed: true`, «Задание «Гонец до заката» провалено: Вы утаили письмо»; «Проваленные» `dialogue`; second click → 409 «Задание не взято».
- `npc_dead`: admin `PUT /characters/admin/npcs/63 {"npc_status":"dead"}` → next journal read fails q6, «Проваленные» `condition` «Провал: погиб «Дастин Дурлэ»»; revived with `{"npc_status":"alive"}`.
- q7: accept by 761 → 403 «Групповое задание берёт лидер отряда»; by 763 → `party.participants` 763 / 761 / 764, `skipped: []`; journal of 761: `party` block (`is_leader false`, `can_turn_in false`, 3 active participants); internal batch: joint battle 763+761 vs 2 mobs (`group_ref` per enemy) + solo kill by 764 → 3/3 on all three rows; turn-in by 761 → 403 «Групповое задание сдаёт лидер отряда». The leader turn-in was not run here (payout once per participant is covered by the task #3 smoke and is left to the review).

How to walk it locally (Chrome, login = local admin = owner of 761/763/764). Note: the player-side UI named below (board chips, journal timer, tab «Проваленные», fail toast, party result card) is task #6 — still TODO when this was written; until it lands use the same API calls as `verify_221_demo.py`.
1. **Quest 6, success (a)** — 5 minutes is tight for 197 → 196 → 451 → 453 + an intent post, so first `python demo_chain_221.py --long` (60 min). At Холм Эха accept «Гонец до заката» from Петя (board chips «Лимит», «Откат 2 мин»; journal timer). Go to Лагерь Теней, intent post «Диалог с НПС» → Дастин, open his dialogue: opening it counts `talk_to` → ready; turn in via the dialogue «Сдать задание» → 60 марок. Then `python demo_chain_221.py` again (back to 5 min).
2. **Expiry (b)** — accept again, wait 5 min (or move `deadline_at` back by SQL): the journal timer turns red and flips to «Время вышло» → tab «Проваленные» («Время вышло», «Можно взять снова: …»), bell «Задание «Гонец до заката» провалено: Время вышло. Взять снова можно после …» (the sweep sends it within ~1 min even with the journal closed). Board: «Можно взять снова: …»; accept → 400 with the time. After 2 minutes it is available again.
3. **Dialogue failure (c)** — accept, walk to Дастин (needs the 60-min limit or a fast walk), intent post → Дастин, dialogue → «Оставить письмо себе.» → red toast «Задание «Гонец до заката» провалено: Вы утаили письмо», answer node «Дастин провожает взглядом письмо…»; «Проваленные» → «Вы утаили письмо»; the answer is gone from the dialogue.
4. **NPC death** — accept; `PUT /characters/admin/npcs/63 {"npc_status":"dead"}` as admin (or kill him in a fight); within a minute (sweep) or on the next journal/board read → failed «Провал: погиб «Дастин Дурлэ»». **Revive him afterwards** (`{"npc_status":"alive"}`) — he is the turn-in NPC of quests 2 and 6 and the giver of quest 3.
5. **Quest 7, party** — Ашари 763 is the leader of party 9402 (761, 764 members; all at 197). As 763 accept «Облава» from Петя → confirm → result card with 3 participants; all three get it (bell «Лидер отряда «Ашари» взял групповое задание «Облава»»). One joint battle at 197 of 763 + 761 vs 2 mobs → 2/3 for all three; a solo battle of 761 or 764 → 3/3 for all; turn-in from the journal of 761 → 403; 763 turns in → every participant +50 марок +30 опыта exactly once (`party_rewards`). Second run: accept again, then one member leaves the party (Profile → «Отряд» → «Покинуть отряд», or `POST /party/9402/leave {"character_id":764}`) → within a minute his row is failed «Вы покинули отряд» (no cooldown), the leader continues. **Re-invite him afterwards** to restore party 9402 (invite: location page → battles → «Сбор группы» → «Пригласить игроков на локации», or `POST /party/9402/invite {"character_id":764}` as the leader + `POST /party/9402/respond {"character_id":764,"accept":true}`), and wipe the demo rows (see cleanup below).
   - **Two-user variant** (19 «ЭЛЬФИЙКА» / user 3 + 30 «Тамзи» / user 5, neither in a party): needs both users' logins (not known locally) and both characters moved to 197 by an admin (they stand on location 15, which does not exist locally — and the kill filter is region 9). Then: user 3 `POST /party/ {"leader_character_id":19,"name":"…"}` (Profile → «Отряд» → «Создать отряд»; creation is free locally, `PARTY_CREATE_COST_ACTIVE_XP = 0`), invite 30 (same location required), user 5 accepts (pending invites panel on the location page) — the rest as above. Disband afterwards (`DELETE /party/{id}` as the leader) so nothing is left formed.
6. **Cleanup after a review run** (local SQL, ids of these two quests only): delete `character_quest_progress` / `character_quest_stages` / `quest_reward_grants` / `character_quests` rows of quests 990030–990031, `quest_party_runs` of them and `quest_event_receipts` `qpr:{run_id}:%` — exactly what `verify_221_demo.py`'s `wipe()` does.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS

#### Checks
- [x] Types match (Pydantic ↔ TS): `QuestRead/Create/Update` (+5 fields), `QuestStageWrite.fail_conditions`, `AdminQuestHolderRead` (`deadline_at`, `party_run_id`, `party_leader_character_id`, `party_participants`), `AdminQuestFailRequest {reason ≤255, scope character|party}` / `AdminQuestFailResponse`, `ActiveQuestRead` (`deadline_at`, `seconds_left`, `time_limit_minutes`, `fail_conditions[{kind,text}]`, `party: QuestPartyRead`), `QuestAvailableRead` (+chips fields, `player_status` cooldown/failed_final, `available_again_at`), `FailedQuestPage/FailedQuestRead`, `QuestCompleteResponse.party_rewards[]`, accept `{detail, character_quest_id, party}`, abandon `{detail, failed}`, dialogue `quest_update.failed` ↔ `types/quests.ts` / `questModel.ts` / `QuestProgressPanel.tsx` — all fields and URLs match; WS kinds `failed / party_accepted / party_completed` handled in `useWebSocket.ts` / journal.
- [x] Cross-service: `meta.group_ref` additive in battle (`battle:{id}:{participant_id}`), dungeon (`dungeon:{session}:{stamp}`), character escort (`caravan:{id}:{stamp}`); locations consumes it only for party rows (`qpr:{run}:{ref}`, sha1 when long). No contract break for solo rows. `QUEST_SWEEP_ENABLED` / `QUEST_SWEEP_SECONDS` in both compose files (+ `config.py` defaults on/60). Deploy order: one commit; old emitters without `group_ref` keep working (sum semantics), new emitters against old locations are ignored keys — any order is safe.
- [x] Migration 067 on a throwaway full copy of the local DB (`rev221mig`, root-created, dropped afterwards): head → `downgrade -1` (seeded `failed` row → `abandoned`, columns/table/FK gone) → `upgrade` → `downgrade -1` → `upgrade` → repeated `upgrade` (no-op); FKs `fk_cq_party_run` (SET NULL) + `fk_qpr_quest` and all indexes present. Head pins: `test_customs_posts.py`, `test_pirate_havens.py` = 067; no stale 066 pins.
- [x] Security: accept/complete/abandon — JWT + `verify_character_ownership` (+ activity lock on accept/complete); party members read from DB, never from the request; `GET /quests/failed` — `require_private_access` (anon / stranger 403); admin fail — `require_permission("quests:progress")` (deviation from §3.2.3 `get_admin_user`, consistent with the neighbouring progress routes, accepted). Party turn-in: run claim → per-row completion claim → per-row ledger key `quest_reward:cq:{cq}` → one commit; live: each participant paid exactly once. Reservation vs expiry: `turn_in_started_at` before any take; expiry/conditions skip reserved rows ≤10 min; whole run blocked when any row is reserved. Party delivery: claim `quest_deliver_claim:{run}:{obj}` (stale 120 s) before the take + re-read + refund grant if a mirror won. Sweep: kill switch, off under pytest, bounded batches, each step own commit, exceptions logged; notifications only for rows whose fail claim won (rowcount) → no double notify (live: one bell entry per failure).
- [x] Frontend rules: all new/changed FEAT-221 files `.ts/.tsx`, Tailwind + design-system classes, no `React.FC`, no new `window.confirm` (fail/abandon/party accept use modals; existing `window.confirm` in QuestEditor/QuestStagesEditor/QuestProgressPanel move-to-stage are FEAT-220 code), errors shown in Russian toasts, 360px OK.
- [x] `python -m py_compile` — 64 modified/new .py files OK
- [x] `npx tsc --noEmit` — 0 errors (frontend container)
- [x] `npm run build` (vite build) — OK
- [x] `pytest` — locations 4574 passed / 3 skipped (`--asyncio-mode=auto`, 18 min); battle 2462 passed + 1 env-only failure (see below); dungeon (CI args `--timeout=30 --timeout-method=signal`) exit 0, ~942 passed; inventory 2621 passed; character 11497 passed / 1 skipped (23 min)
- [x] `docker compose config` (dev and dev+prod) — OK
- [x] User-facing strings in Russian

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS
- [x] `npm run build` — PASS
- [x] `py_compile` — PASS
- [x] `pytest` — PASS (battle `test_internal_headers.py::test_the_sweep_has_no_exemption_list` fails ONLY when the repo is mounted directly — `inspect.getsource` → «could not get source code» from stale `__pycache__` in the working copy; a fresh copy of the same working-tree battle-service and clean HEAD both pass 33/33 → environment artefact, CI unaffected)
- [x] `docker-compose config` — PASS
- [x] Live verification (Chrome, localhost) — PASS

#### Live Verification Results (Chrome, localhost, user 4 / Ашари 763, party 9402)
- Admin: «Гонец до заката» and «Облава» open in QuestEditor; «Время и провал» shows 5 мин / откат 2 мин / `npc_dead` Дастин; «Групповое задание» checked, «Собрать» hidden; both saved unchanged (PUT 200, DB values identical).
- Q6: board chips «Лимит: 5 мин», «Откат 2 мин», «Провал, если: погиб «Дастин Дурлэ»»; accept → toast; journal timer «Осталось 4 мин 34 с» (+ chip in list). Deadline moved into the past **by SQL** → the **sweep** failed it within ~40 s with the journal open: journal refreshed by WS, bell «…провалено: Время вышло. Взять снова можно после 13.12 10:46 (МСК).» (one entry), «Проваленные» «Время вышло» + «Можно взять снова …»; board «ЗАДАНИЕ ПРОВАЛЕНО · Можно взять снова …», accept → 400 «Задание можно взять снова после … (МСК)». (Cooldown windows were shortened by SQL `failed_at` edits between steps.)
- Dialogue: 763 moved to Лагерь Теней **by SQL** (back to 197 afterwards; existing open intent gate reused) → Дастин shows «Оставить письмо себе.» → red notice «Задание «Гонец до заката» провалено: Вы утаили письмо» + toast + bell; answer node shown.
- NPC death: `PUT /characters/admin/npcs/63 dead` → next journal read failed it «Провал: погиб «Дастин Дурлэ»»; Дастин revived.
- Turn-in after deadline (deadline in the past by SQL) → 409 «Время на задание вышло», nothing paid; turn-in in time with two parallel requests → 200 (+60) and 404, balance +60 once.
- Q7: «Взять для отряда» → confirm modal → result modal «Получили задание (3): Ашари, Аэлис, Годрик», bells «Лидер отряда … взял групповое задание». Real battle 342 (763 vs Дикий Волк 1000040, combat gate inserted by SQL instead of a post) → 1/3 on all three rows, receipt `qpr:4:battle:342:795`; real battle 343 (761 vs 759) → 2/3 for all; third kill via internal batch → 3/3. 761's journal `party` block: `is_leader false`, `can_turn_in false`; 761 turn-in → 403 «Групповое задание сдаёт лидер отряда». 763 turned in from the journal → toast «Награду получил каждый участник отряда (3): …», each of 761/763/764 +50 марок +30 опыта exactly once.
- Second run: 764 left party 9402 → sweep failed only his row «Вы покинули отряд» (party_left, `available_again_at` null, not final) within ~35 s; leader's journal shows Годрик struck out; 764 re-invited and accepted (party 9402 intact, leader 763).
- Admin progress panel: holders with «Отряд (прогон #5)», participant statuses, leader star; «Провалить» → modal (reason, «весь отряд / только этого игрока») → «Только этого игрока» failed Аэлис only, toast + player bell «…провалено: Проверка ревьюера».
- 360px (same-origin iframe): journal list + detail (timer, «Провал, если»), «Проваленные», NPC board modal — no horizontal page overflow (scrollWidth 341); sub-tab row scrolls horizontally (existing pattern).
- Console errors: NONE. Service logs (locations / battle / character / party / notification / gateway) for the session: no 5xx, no tracebacks, no sweep errors.
- Cleanup: all `character_quests` / progress / stages / grants / runs / `qpr:` receipts of 990030–990031 deleted, review notifications of user 4 (ids 1170–1188) deleted, Дастин alive, 763 back at 197, party 9402 = 763 (leader) + 761 + 764. Left as is (normal gameplay side effects, local only): rewards paid (763 +110 марок, 761/764 +50, +30 quest XP each), battles 342/343 with their XP, mobs 759 / 1000040 defeated, my two consumed combat gates.

#### Notes (non-blocking)
- Delivery of a timed quest can still consume items if the row fails during the HTTP take (`complete_delivery` does not re-check status; acknowledged deviation of task #2) → added to `docs/ISSUES.md` (LOW).
- Dialogue fail shows two toasts (action result + WS notification) — cosmetic.

#### Issues Found
| # | File:line | Description | Assigned To | Status |
|---|-----------|-------------|-------------|--------|
| — | — | No blocking issues | — | — |

---

## 6. Logging (filled by all agents — in Russian)

Running log of progress updates. Each agent writes brief Russian entries here.

```
[LOG] YYYY-MM-DD HH:MM — PM: фича создана, запускаю анализ
[LOG] YYYY-MM-DD HH:MM — Analyst: начал анализ кодовой базы
[LOG] YYYY-MM-DD HH:MM — Analyst: анализ завершён, затронуто N сервисов
[LOG] YYYY-MM-DD HH:MM — Architect: начал проектирование
[LOG] YYYY-MM-DD HH:MM — Architect: спроектировано N задач
[LOG] YYYY-MM-DD HH:MM — Backend Dev: начал задачу #1
[LOG] YYYY-MM-DD HH:MM — Backend Dev: задача #1 завершена
[LOG] YYYY-MM-DD HH:MM — Frontend Dev: начал задачу #2
[LOG] YYYY-MM-DD HH:MM — Frontend Dev: задача #2 завершена
[LOG] YYYY-MM-DD HH:MM — QA: тесты написаны, N тестов проходят
[LOG] YYYY-MM-DD HH:MM — Reviewer: проверка завершена, результат PASS
[LOG] YYYY-MM-DD HH:MM — PM: фича закрыта
[LOG] 2026-12-14 — PM: фича создана (этап C); запускаю архитектора заранее, реализация — после FEAT-220
[LOG] 2026-12-14 — Architect: проведён анализ (квесты locations-service, party-service, эмиттеры боёв/данжей/караванов) и спроектирован этап C поверх дизайна FEAT-220: статус «провалено» с причиной и текстом, лимит времени (срок фиксируется при взятии, ленивая проверка везде + фоновая проверка раз в минуту в locations-service, бронь сдачи против гонки со сроком), откат / окончательный провал, условия провала (погиб НПС, тюрьма, пропал предмет, квест-соперник, репутация) на квесте и этапе, действие диалога quest_fail, ручной провал админом, вкладка «Проваленные»; групповые квесты — запуск (run) + строки у каждого участника с зеркальным прогрессом, дедупликация общих дел через meta.group_ref (бой/данж/караван), состав фиксируется при взятии, выход из отряда ленивой сверкой с party_members (party-service не меняется), сдача лидером с наградой каждому в одном коммите; миграция locations 067_quest_fail_party_c; 10 задач (старт после закрытия FEAT-220); 21 решение по умолчанию на подтверждение в §3.13
[LOG] 2026-12-14 — PM: FEAT-220 закрыт (DONE), запускаю backend-задачи #1 и #4
[LOG] 2026-12-14 — Backend Dev: задача #1 завершена. Миграция locations 067_quest_fail_party_c (лимит/откат/окончательный провал/условия провала/флаг группового у quests, условия провала у этапов, таблица quest_party_runs, у character_quests срок, провал, бронь сдачи, отметка проверки, party_run_id + индексы и FK SET NULL) — на локальной MySQL up → повторный up (stamp 066 + upgrade) → down → up прошли; модели, схемы (normalize_fail_conditions, эффект диалога quest_fail), новые виды условий npc_dead / jailed и виртуальный party_leader в quest_requirements, проверки админки (422 откат vs окончательный провал, collect в групповом, ссылки условий провала; 409 при удалении квеста/этапа из чужих условий провала; подсказки), party_read.py, заготовки quest_failure.py (fail_rows, expire_due) и quest_party.py (run_rows, close_empty_runs), фикстуры (parties / party_members / jailed_until / QuestPartyRun), пины головы миграций → 067; новые тесты test_quest_fail_party_foundation.py (45); живая проверка админки через шлюз (создание/422/очистка/удаление) ОК; документация обновлена
[LOG] 2026-12-14 — Backend Dev: адаптации к реальному коду FEAT-220: виды условий провала ложатся в общий вычислитель (битая ссылка = не выполнено при любом not — для провала это и нужно); JSON условий провала хранится как SQL NULL (none_as_null), иначе «пусто» писалось бы как 'null'; подсказки условий провала встроены в quest_admin_warnings (чтобы не ломать заглушки старых тестов); проверка ссылок эффекта диалога пропускает to_stage_id для quest_fail, а исполнение quest_fail в choose оставлено задаче #2 (до неё такой ответ работает как обычный); добавлен 409 на удаление этапа, названного в чужих условиях провала (симметрично диалогам)
[LOG] 2026-12-14 — Backend Dev: задача #4 завершена — meta.group_ref добавлен в эмиттеры: battle-service (battle:{battle_id}:{participant_id} на каждого побеждённого врага, participant_id теперь отдаёт _resolve_defeated_enemies), dungeon-service (dungeon:{session_id}:{created_at} — общий для всех участников забега), character-service (caravan:{caravan_id}:{created_at каравана} для охранников одного рейса); ключи source_key и прочие поля не менялись; тесты добавлены во всех трёх сервисах, полные прогоны зелёные; документация сервисов обновлена
[LOG] 2026-12-14 — Frontend Dev: задача #5 завершена (кроме панели прогресса — см. ниже). Общий редактор условий вынесен в QuestConditionListEditor.tsx (список kinds, новые виды «Погиб НПС» с выбором НПС и «Персонаж в тюрьме», подсказки, ошибки по строкам); DialogueOptionLogicEditor переведён на него и получил «Действие с заданием»: «Перевести на этап» / «Провалить задание» (задание, этапы «с», текст провала ≤255). В QuestEditor новый блок «Время и провал» (QuestTimeFailSection.tsx: лимит в минутах/часах/днях до 30 дней, откат после провала, «Провал окончательный» — взаимоисключающе, условия провала квеста), галочка «Групповое задание» с пояснением — «Собрать» скрыто из типов задач, старые задачи «Собрать» подсвечены и сохранение блокируется; в карточке этапа — «Условия провала на этом этапе»; бейджи списка «Таймер: 2 ч» / «Отряд»; ошибки 422 разложены по полям (лимит, откат, условие провала k, условие провала этапа i/k, тип задачи), 409 показываются тостом. Типы в types/quests.ts (FailConditionKind, DialogueFailEffect, лимиты). tsc и build в контейнере — OK; в Chrome на localhost форма квеста и диалога открываются, ошибок в консоли нет. Панель «Игроки с заданием» (срок, отряд, кнопка «Провалить») не трогал: роут ручного провала и поля прогресса появятся в задачах #2/#3 — сделать вместе с задачей #6 или отдельно
[LOG] 2026-12-14 — Backend Dev: задача #2 завершена. Срок фиксируется при взятии (deadline_at); просроченная строка неактивна везде (движок событий, internal single, доставки, предложения сдачи, журнал, доска, отказ, захваты этапов, условия/ветки диалога, отметка «Особое»); ленивая проверка quest_failure.refresh_character (истечение + условия провала квеста и текущего этапа) на доске, взятии, журнале, «Проваленных», сдаче, отказе, диалоге (GET/choose), доставке; бронь сдачи (turn_in_started_at) до изъятия предметов — начатая до срока сдача завершается, после срока 409 «Время на задание вышло» без изъятия; откат / окончательный провал во взятии (400) и на доске (cooldown / failed_final + available_again_at); отказ от квеста с правилами провала = провал abandoned с откатом (групповая строка — party_left); эффект диалога quest_fail исполняется (весь групповой прогон, quest_update.failed); админ-маршрут POST /admin/quests/progress/cq/{id}/fail; GET /quests/failed; поля журнала deadline_at / seconds_left / time_limit_minutes / fail_conditions / party(null); уведомления «Задание «X» провалено: …» (kind failed); фоновая проверка раз в минуту (QUEST_SWEEP_ENABLED / QUEST_SWEEP_SECONDS в обоих compose-файлах, под pytest выключена). Тесты: новый test_quest_time_failure.py (37), в трёх старых тестах с моками (factions, reputation_trade, xp_books) добавлена заглушка ленивой проверки; полный прогон locations зелёный. Живая проверка на локальной MySQL с временным квестом (провалился фоновой проверкой за ~40 с без чтений, «Проваленные», откат на доске и 400 при взятии, 409 при сдаче, отказ = провал, админ-провал, 2 уведомления) — квест и уведомления удалены, демо-квесты не тронуты; документация обновлена
[LOG] 2026-12-14 — Backend Dev: отступления: админ-провал под правом quests:progress (как соседние маршруты прогресса), а не get_admin_user; отказ (abandoned) не шлёт уведомление (игрок видит ответ); сдача уже проваленного квеста отвечает 409 с причиной вместо 404; complete_delivery после изъятия предметов срок не перепроверяет (узкое окно, предметы уже забраны)
[LOG] 2026-12-14 — Backend Dev: задача #3 завершена. Групповые квесты: берёт только лидер отряда (403 иначе), каждый другой участник проходит те же проверки, что и соло-взятие (фракция, репутация, требования, уже взят, выполнен, откат) — не прошедшие пропускаются с причиной, меньше двух участников → 400 с причинами, гонка взятия → 400 «Кто-то из отряда уже взял…», прогон + строки в одной транзакции, участникам уведомление «Лидер отряда … взял групповое задание»; на доске виртуальное требование «лидер отряда (от 2 участников)». Зеркальный прогресс одним набором помощников quest_party (mirror_targets / progress_mirror_rows / stage_mirror_rows) во всех путях: движок событий, internal single, доставка, «Особое» (отметка и снятие), продвижение этапов, ветка диалога, админский перевод на этап, quest_fail и админ-провал party. Общие дела (meta.group_ref) засчитываются прогону один раз (квитанция qpr:{run}:{ref}), посты/крафт/сбор — суммой. Сверка состава (sync_run): лениво в refresh_character, в движке перед зеркалированием (события вышедшего не считаются), при сдаче и шагом 3 фоновой проверки; вышел → party_left, распался → party_disbanded, прогон без активных строк → failed. Сдача: текущий лидер (если он участник, иначе любой участник), захват прогона → захваты строк → полная награда каждому в одном коммите (свой ключ леджера, свой множитель опыта, add_experience(commit=False)), после коммита — выдачи/репутация/слава/фракции/статистика по каждому, остальным «Отряд сдал задание …»; ответ + party_rewards. Журнал: блок party (участники с аватарами, active/status, текущий лидер, can_turn_in); админ-панель: party_participants и party_leader_character_id. Тесты: новый test_quest_party.py (38); полный прогон locations зелёный. Живая проверка на локальной MySQL (персонажи 19 и 30 разных пользователей во временном отряде, временный квест): лидер взял — у обоих, член отряда 403; совместный бой против 2 мобов → 2/3 у обоих, соло-бой члена → 3/3; член 403 при сдаче; две одновременные сдачи лидера → одна выплата (+5 марок, +3 опыта каждому, 2 операции леджера), вторая 409 «Задание уже сдано»; второй прогон — член вышел, фоновая сверка провалила его строку (party_left), лидер продолжил; «Проваленные» у члена. Квест, отряд, прогоны, квитанции удалены, опыт возвращён; демо-квесты не тронуты
[LOG] 2026-12-14 — Backend Dev: отступления по задаче #3: в test_internal_auth_feat170 ожидание вызова auto_progress_quests дополнено transitions_out (маршрут internal single теперь уведомляет о провалах сверки); сверка состава в движке событий проваливает строки вышедших сразу (уведомления идут через тот же список переходов, kind failed); админский перевод на этап тоже двигает весь прогон (иначе ломался бы инвариант); сдача берёт run_id из check_quest_completable; отказ участника отвечает «Вы вышли из группового задания»; после живой проверки у персонажей 19 и 30 осталось по +5 марок (две проводки леджера quest_reward:cq:990030/990031)
[LOG] 2026-12-14 — QA Test: задача #8 завершена — добавлены 23 теста на крайние случаи group_ref: battle-service 10 (PvP 2×2, смешанный бой с союзным НПС и неупавшим врагом, три моба одного шаблона = три разных ref, ключи участников int/str дают одинаковый ref, заранее переданный список врагов без participant_id, source_key и форма пакета не меняются при разбиении, нулевые id, длина ≤100, без мутаций, инъекционный ключ доходит как есть), dungeon-service 5 (ref = префикс source_key без id персонажа, пустой created_at → штамп 0, дубли участников, длина при максимальном id, сбой БД → пусто), character-service 8 (обычная и контрабандная ветка одного каравана дают один ref, ref не зависит от строки охраны / joined_at, пустой created_at → :0 без влияния на source_key, str/int id и строковые даты, без регионов, разные рейсы — разные ref, длина и инъекционный штамп); полные прогоны: battle 2453 passed / 10 skipped, dungeon 941 passed / 1 skipped, character 11496 passed / 2 skipped; багов не найдено
[LOG] 2026-12-14 — Backend Dev: задача #9 завершена — на локалке через админ-API продолжена демо-цепочка «Тропа Скитальца»: 990030 «Гонец до заката» (Петя 33, повторяемый, сдача у Дастина 63, talk_to Дастин, лимит 5 мин — `--long` ставит 60, откат 2 мин, условие провала «погиб Дастин», 60 марок) и 990031 «Облава» (Петя 33, групповой, повторяемый, сдача из журнала, kill_mob_any ×3 в регионе 9, по 50 марок + 30 опыта каждому); в дерево 12 Дастина (все старые узлы и ответы сохранены) добавлен ответ «Оставить письмо себе.» → quest_fail «Вы утаили письмо». Предупреждений нет. Проверено через API на Ашари 763 и отряде 9402 «Тени Стола» (763 лидер, 761, 764 — все пользователя-админа; пара 19/30 не годится: пароли неизвестны, стоят на несуществующей локации 15): фишки доски (лимит, откат, условие провала, «лидер отряда»), таймер журнала, истечение → «Проваленные» + откат на доске + 400 при взятии, провал ответом в диалоге, провал по смерти Дастина (оживлён), групповое взятие (403 члену, 3 участника), общий счёт 3/3, 403 при сдаче членом. Прогресс, прогоны, квитанции и новые уведомления удалены, отряд 9402 не тронут. Скрипты scratchpad demo_chain_221.py и verify_221_demo.py; как пройти — «Demo quests 6–7» в §4
[LOG] 2026-12-14 — Frontend Dev: задача #6 завершена (+ остаток задачи #5 — панель «Игроки с заданием»). Журнал: таймер (QuestTimer.tsx — отсчёт от seconds_left, синий / янтарный < 10 % лимита или < 10 мин / красный < 1 мин, при нуле «Время вышло» и одна перезагрузка журнала), чип таймера и значок отряда в списке; «Провал, если: …»; блок «Групповое задание» (участники с аватарами, выбывшие зачёркнуты, отметка лидера), кнопка «Сдать» только при can_turn_in, иначе «Сдаёт лидер отряда «X»»; отказ — в модалке вместо window.confirm, с предупреждением, что для заданий с лимитом/условиями это провал (для группового — выход из него), ответ failed показывается красным тостом. Новая вкладка «Проваленные» (QuestFailedList.tsx: постранично, причина по-русски, текст провала, «Можно взять снова: …» / «Закрыто навсегда» / «Можно взять снова у НПС», отметка группового, путь этапов). Доска НПС: чипы «Лимит: 5 мин», «Групповое», «Откат 2 мин» / «Провал окончательный», «Провал, если: …», статусы cooldown (с датой) и failed_final; групповое берётся через модалку подтверждения, затем модалка «кто получил / кто пропущен и почему»; ошибки 400/403 взятия показываются как есть. Сдача: тост с перечнем участников отряда, получивших награду. Диалог: quest_update.failed — красный тост и красная плашка, событие quest-updated с kind failed. WS-пуши failed / party_accepted / party_completed обновляют журнал и «Проваленные». Админ-панель прогресса: срок (красный, если истёк), участники прогона со статусами и лидером, кнопка «Провалить» → модалка с причиной (≤255) и выбором «весь отряд / только этот игрок» для групповых. Типы в types/quests.ts. tsc и vite build в контейнере frontend — OK. Chrome на localhost: вкладки журнала и «Проваленные» с подменёнными ответами (таймер, истечение → ровно одна перезагрузка, отряд, модалка отказа — не подтверждалась), доска НПС «Петя» с демо-квестами 990030/990031 (чипы, условия провала, модалка группового — отменена), 360px без горизонтального скролла, ошибок в консоли нет. Квесты не брались и не проваливались — данные демо не тронуты; админ-панель с данными вживую не проверена (держателей нет)
[LOG] 2026-12-14 — QA Test: задача #7 завершена. Перед началом полный прогон locations — 4454 passed / 8 skipped (зелёный после последней правки задачи #3). Добавлено 110 тестов в двух новых файлах (дополняют тесты разработчиков, без дублей): test_quest_fail_qa.py (75) — миграция 067 вверх→вниз→вверх с данными (failed→abandoned), откат полупримененной схемы, ключи и индексы quest_party_runs / character_quests, порядок «индекс до FK»; граничные значения лимита/отката, «Собрать» в этапе группового квеста, правка лимита не трогает взятые; просрочка на оставшихся путях (отметка «Особое» 404, условие диалога quest_active, ветка диалога 409, админский перевод на этап, доска); гонка брони сдачи и фоновой проверки на двух реальных сессиях в обе стороны (бронь раньше — сдача завершается и платит; проверка раньше — 409 без изъятия), протухшая бронь, повтор внутри окна, взаимоисключение захватов провала и сдачи, условия провала не трогают забронированную строку; фоновая проверка — выключатель и период, хук старта, цикл переживает ошибку и останавливается по отмене, лимиты партий и порядок (старейший срок / старейшая отметка, круговой обход), сломанный шаг не мешает следующим, уведомления после коммита, групповой прогон истекает целиком; все виды условий провала на уровне этапа, репутация с not (регион выдающего и явный), открытые/битые записи не проваливают, any-of; quest_fail — не тот этап, не взято, просрочено, инъекционный текст как есть, без персонажа 400, чужой 403; админ-провал (party на одиночной строке, 404, инъекционная причина, штраф отката, право quests:progress); отказ (только откат / только окончательный / не взят / чужой), откат от последнего провала; «Проваленные» постранично без пересечений, приватность (чужой и аноним 403); регрессия одиночных квестов без срока/этапов. test_quest_party_qa.py (35) — взятие (участник на откате / с окончательным провалом пропускается с причиной, выход из старого отряда не штрафует, приглашённые не участники, откат самого лидера, уведомление только участникам, чужой персонаж 403); общие дела (длинный ref хэшируется и считается раз, разные длинные ref с общим префиксом — разные, ref считается раз на ПРОГОН — две группы в одном бою, одиночные строки игнорируют ref, откат пакета не оставляет квитанцию); сверка состава на доставке/диалоге/доске, зеркалирование пропускает выбывшего; сдача — старый лидер 409 «Вы покинули отряд», не-лидер 403 после смены лидера, разжалованный лидер 403, отказ лидера передаёт сдачу любому участнику, участник с выполненным условием провала выбывает без награды, свой множитель опыта у каждого (30/45) и тексты «Отряд сдал задание», две реальные сессии сдают одновременно (любой участник / двойной клик лидера) — одна выплата каждому, 2 проводки леджера; журнал показывает только участников прогона. Найдено 3 бага (закреплены strict xfail, код не менялся): (1) СРЕДНИЙ — одновременная доставка двумя участниками: у второго inventory-service забирает предметы (свой ключ изъятия), затем завершение находит задачу уже выполненной зеркалом → 409 «Предмет уже передан», предметы потеряны (test_quest_party_qa.py::TestDriftAtEveryHook::test_concurrent_deliveries_never_lose_items); (2) НИЗКИЙ — внутренний маршрут /quests/internal/progress/update (crud.update_quest_progress) зеркалирует без сверки состава: вышедший из отряда всё ещё засчитывает прогресс прогону (…::test_internal_single_update_of_a_leaver_counts_nothing); (3) НИЗКИЙ (текст) — уведомление о провале склеивает причину и правило повторного взятия без точки: «…провалено: Время вышло Взять снова можно после …» (test_quest_fail_qa.py::TestFailureMessageText::test_reason_and_retake_rule_are_separate_sentences). Живую проверку миграции на копии таблиц в отдельной схеме MySQL сделать не удалось (у пользователя сервиса нет права CREATE DATABASE, root-доступ не выдан) — опираюсь на проверку up/повторный up/down/up на локальной MySQL из задачи #1. Полный прогон locations после добавления тестов: 4560 passed / 9 skipped / 3 xfailed (12 мин). Демо-данные и чужие данные не трогал
[LOG] 2026-12-14 — PM: пользователь подтвердил все решения по умолчанию («Всё ок, оставляй как есть»)
[LOG] 2026-12-14 — Backend Dev: исправлены 3 бага, найденные QA (задача #7), xfail-метки сняты. 1) Одновременная доставка в групповом квесте: перед забором предметов участник берёт бронь цели прогона (quest_deliver_claim:{run}:{objective} в quest_event_receipts, брошенная перехватывается через 120 с, снимается в finally) и перечитывает цель под бронью — второй участник получает 409 «Другой участник отряда уже передаёт этот предмет…» без забора, уже сданная цель — 409 «Предмет уже передан» без забора; если зеркало всё же закрыло цель во время забора (путь без брони) и забор не был повтором — предметы возвращаются строкой quest_reward_grants (сразу отправляется, сбой — повтор из журнала), 409 «…ваши предметы возвращены». _take_items_from_bag теперь возвращает флаг replayed. 2) internal single (update_quest_progress) сначала сверяет состав прогонов персонажа: вышедший проваливается (party_left), ничего не засчитывается, маршрут шлёт уведомление о провале. 3) Текст уведомления о провале: причина закрывается точкой (если сама не кончается на .!?…) — «Время вышло. Взять снова можно после …». Тесты: +6 новых (бронь занята / перехват брошенной / сдана под бронью / возврат / уведомление internal single / причина с «!»), точные тексты в test_quest_time_failure обновлены, в test_internal_auth заглушка принимает **kwargs; полный прогон locations: 4568 passed / 9 skipped, 0 xfail. Документация обновлена
[LOG] 2026-12-14 — Reviewer: ревью #1 — PASS. Контракты BE↔FE↔тесты сходятся, миграция 067 прогнана вверх/вниз/вверх на одноразовой копии БД, py_compile / tsc / build чистые; тесты: locations 4574 passed, battle 2462 (+1 падение только из-за __pycache__ в смонтированной папке, на чистой копии проходит), dungeon зелёный, inventory 2621, character 11497 passed. Живая проверка в Chrome: таймер, истечение через фоновую проверку → «Проваленные» + колокольчик + откат, провал из диалога, смерть НПС, сдача после срока (409) и двойная сдача (выплата один раз), групповое «Облава» с реальными боями (счёт у всех), сдача лидером (каждому по разу), выход из отряда → провал только его строки, админское «Провалить» (только игрока), 360px. Ошибок в консоли и 5xx нет. Узкое окно провала во время доставки (одиночный путь) записано в ISSUES.md (LOW). Демо-строки квестов и уведомления ревью удалены, отряд 9402 и Дастин на месте
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Лимит времени на квест (от взятия, идёт и офлайн), таймер в журнале; после срока прогресс не засчитывается, фоновая проверка раз в минуту проваливает квест и шлёт уведомление (выключатель QUEST_SWEEP_ENABLED в обоих compose).
- Провал: отдельный статус, вкладка «Проваленные», откат перед повторным взятием или «окончательный провал»; условия провала (погиб НПС, тюрьма, пропал предмет, квест-соперник, репутация), ответ в диалоге «провалить», кнопка админа; отказ от такого квеста = провал.
- Групповые квесты: берёт лидер (от 2 участников), прогресс общий, общее дело (убийство/подземелье/караван) засчитывается отряду один раз, сдаёт лидер, каждый получает полную награду; вышедший теряет квест без штрафа.
- Метка общего дела (group_ref) в боях, подземельях и караванах.
- Админка: время/провал/отряд в редакторе, действие «Провалить задание» в диалогах, панель прогресса со сроком, участниками и кнопкой «Провалить».
- Демо-квесты «Гонец до заката» и «Облава» пройдены ревьюером вживую.
- QA нашёл 3 ошибки (пропажа предметов при одновременной сдаче в отряде, прогресс от вышедшего, склеенный текст) — исправлены.

### Что изменилось от первоначального плана
- Ручной провал и перевод на этап защищены разрешением quests:progress (как остальные действия панели прогресса).

### Оставшиеся риски / follow-up задачи
- Соло-квест с таймером может провалиться во время самой передачи предметов — предметы уже забраны (LOW в ISSUES.md).
- Оборванная сдача в отряде держит цель занятой до 2 минут.
- Двойной тост при выборе ветки/провале в диалоге — косметика.
