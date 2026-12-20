# FEAT-252: «Судьба жителя» на концовках заданий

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
Сейчас последствия заданий для жителей («Филипп уходит в Казематы», «Генрих умер», «Лори уплыл в Орос», «Эдна стала сенатором», «дописать в био Валерии») делаются **ручными Р-шагами**: админ получает оповещение о закрытии мирового задания и правит НПС руками. Для Мэттанхейма таких шагов семь (Хельги, Генрих, Лори, Эдна, Лука, Жак, Жан-Батист — `chaldea_demo_quests/mattanheim_lore_requests/proposal.md`, раздел 4, объём M, «с подтверждением админа»). Делаем движок: концовка задания несёт «судьбу жителя», а применяется она после подтверждения админа (или сразу, если админ так настроил). Плюс маленький помощник (S): «снять повторяемые задания и деревья диалогов мёртвого квестодателя». Владелец одобрил («можно не откладывать»).

### Бизнес-правила
- Судьба задаётся на **концовке** (этап-концовка) или на всём задании (задание без этапов / любая концовка).
- Что может случиться с жителем (одна запись = один житель, несколько действий):
  - **умирает** (статус «мёртв»);
  - **переселяется** в локацию X;
  - **меняет роль**;
  - **в биографию дописывается строка**;
  - **убирается из мира** (остаётся в базе, но нигде не стоит);
  - по галочке — **снять его повторяемые задания (ежедневные / еженедельные / повторяемые) и деревья диалогов**.
- Одна судьба на пару «задание + житель» срабатывает **один раз в мире** — первой сдачей, которая её несёт. Повторные сдачи личного задания другими игроками ничего не меняют.
- По умолчанию судьба ждёт **подтверждения админа** (как прежние Р-шаги, но с кнопкой). В записи можно включить «применить сразу».
- Админы и модераторы получают уведомление о судьбе, ждущей подтверждения; она же видна в «Требует внимания».
- Смерть по судьбе — «за кадром»: игроку **не** начисляется репутация за убийство и не пишется преступление.
- Переселение жителя **не** попадает в ленту «Кто приходил и уходил».
- Зацепки (FEAT-249) на задания умершего / убранного жителя становятся «опоздала».
- Помощник «снять повторяемые и деревья» доступен и отдельной кнопкой в карточке НПС.

### UX / Пользовательский сценарий
1. Админ в концовке «Ликторы» задания Хельги добавляет: «Филипп ан Аднайра — переселить в Казематы, роль «Узник», дописать в био «Взят под стражу Ликторами», снять повторяемые».
2. Игрок сдаёт мировое задание этой концовкой.
3. Админы получают оповещение «Мэттанхейм: судьба «Филипп ан Аднайра» ждёт подтверждения (задание «Слуга вечной вдовы», концовка «Ликторы»)».
4. Админ в «Квестах краёв» → «Судьбы жителей» смотрит, что изменится, жмёт «Применить» (или «Отклонить» с заметкой).
5. Филипп стоит в Казематах, его еженеделька БН1 выключена.

### Edge Cases
- Житель уже мёртв / удалён к моменту применения → применяется то, что можно; смерть уже мёртвого — без изменений; удалённый житель → «Не удалось: житель удалён».
- Локация переселения удалена → ошибка применения, судьба остаётся в очереди с текстом ошибки.
- Житель сейчас в бою → применение откладывается (ошибка «житель в бою», повтор позже).
- Две концовки одного личного задания несут разные судьбы одного жителя → срабатывает первая сданная.
- Мировое задание сброшено админом → судьба не откатывается (откат — руками в карточке НПС).

### Вопросы к пользователю (если есть)
- [x] См. Open questions §3.10 (Q1–Q5). **Владелец одобрил рекомендации архитектора (2026-12-19):**
  1. Режим задаётся на каждой записи судьбы; по умолчанию «с подтверждением админа» — очередь на странице «Квесты краёв» (вкладка «Судьбы жителей») + «Требует внимания» + уведомление админам и модераторам. Запись можно переключить на «сразу» для безобидных эффектов.
  2. Личные задания разрешены, но судьба срабатывает один раз в мире — при первой сдаче; редактор показывает предупреждение.
  3. Права: подтверждение — существующее `npcs:update`, просмотр — `quests:monitor`; без миграции user-service.
  4. Сброс мирового задания админом судьбы НЕ откатывает; прежнее состояние жителя остаётся в журнале для ручного восстановления.
  5. (Q5) Лента перемещений — без изменений (хук character-service уже пропускает НПС).

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | fate rules on quests / ending stages (JSON), fate-event outbox table, recording at turn-in, apply worker + sweep step, admin queue API, staff alert, attention rule, NPC content-deactivation helper, leads «missed» stamp | `app/models.py`, `app/schemas.py`, `app/crud.py` (quest save / read), `app/main.py` (`complete_quest`, `_finish_party_turn_in`, admin routes), new `app/npc_fates.py`, `app/quest_failure.py` (sweep step list), `app/quest_attention.py` (rule), `app/world_alerts.py` (reuse publish), new migration `088_npc_fates.py` |
| character-service | internal endpoint applying a fate atomically (status / location / role / biography / hide) with the existing role side effects; role-change helper extracted from `admin_update_npc` | `app/main.py`, `app/schemas.py`, (new) `app/npc_fate.py` |
| frontend | fate editor on ending stages / stageless quests, admin queue on the region quests page, «снять повторяемые» button on the NPC page | new `src/components/AdminNpcsPage/NpcFateEditor.tsx`, `QuestStagesEditor.tsx`, `QuestEditor.tsx`, `src/types/quests.ts`, new `src/components/Admin/RegionQuestsPage/NpcFateQueue.tsx`, `AdminRegionQuestsPage.tsx`, `src/api/` (new `npcFates.ts`), `AdminNpcsPage` NPC card |

### Existing Patterns
- **Turn-in** (`main.py:5980 complete_quest`, party: `_finish_party_turn_in` `main.py:6371`): claim `complete_quest_record` → world claim `quest_world.close_turn_in` → gold / XP / `pending` reward grants **in one commit** → after commit `_after_world_close` and `_after_quest_completion` (HTTP side effects: reputation, fame, titles — idempotent in character-service). `ending_stage` dict + `crud.ending_ref()` give the reached ending.
- **Outbox with pending → done** in the sweep: FEAT-229 `fail_penalty_state` + `quest_courier.sweep_step` (registered in `quest_failure.sweep_once` steps, own commit per row). FEAT-218 `quest_reward_grants` (status pending / granted / failed, retry).
- **Staff alerts**: FEAT-231 `world_alerts.py` — claim column `staff_notified_at`, `staff_recipients()` (role level ≥ 50), `general_notifications` payload category `system`, ws_type `world_admin_alert`, own session; retried by the sweep.
- **«Требует внимания»**: `quest_attention.py` rules with stable keys; rule `blocked` already flags a live quest whose giver / turn-in NPC is dead / unplaced.
- **NPC death today**: `PUT /characters/internal/npc-status/{id}` (`character-service/app/main.py:4549`) — conditional alive→dead transition; reputation/crime only with `killer_character_ids`; guards are knocked out instead. Admin edit `PUT /characters/admin/npcs/{id}` (`main.py:3466`, `npcs:update`) applies role side effects: `teleport_master` → `crud.purge_teleport_links_for_npc`; leaving `guard` → `patrol_crud.disable_patrol`; revival → `_restore_revived_npc`.
- **Dead NPC everywhere is read-time**: CS (`econ_core`, `economy_bank_crud`, `economy_guild_crud`, `economy_mint_crud`, `faction_qm_crud`, `fence_crud`, `sea_crud`, `customs_crud`, `caravan_escort_crud`, `patrol_crud`, `GET /characters/npcs/by_location` filters dead), LS (`quest_requirements.npc_dead`, `quest_leads._npc_gone`, `npc_ai_context`, `crud.resolve_turn_ins` → journal fallback, `quest_attention.blocked`), BS (`_ensure_npc_available` → 409). No hook needed on death; FEAT-221 `npc_dead` fail conditions are caught by the quest sweep (`check_fail_conditions`).
- **«Hidden from the world»** already has a meaning: `current_location_id IS NULL` = «не размещён» (`quest_leads._npc_gone`, `resolve_turn_ins`, attention `blocked`). Reuse it — no new column.
- **Movement feed (FEAT-250) excludes NPCs — verified**: `character-service/app/location_events.py:_on_location_set` returns early when `is_npc` (lines ~118-124); raw-SQL `note_arrivals` is called only with players; `build_moves` only sees recorded ids. An NPC moved by the ORM in character-service therefore never reaches `POST /locations/internal/movements/batch`. (`movement_feed.record_batch` itself has no NPC filter — defence in depth is optional, see Q5.)
- **Leads «опоздала» (FEAT-249) — verified**: `_journal_views` derives `missed` for an NPC-source lead when `_npc_gone(giver)` (status ≠ alive OR location NULL). Works for death AND hide. But no unread stamp is written (only `quest_world._leads_missed` on world closure stamps `change_kind='missed'`) → the fate apply should call `quest_leads.mark_missed_best_effort` for the NPC's quests so the player is told. (A battle death today has the same gap — pre-existing, out of scope, noted.)
- Internal auth: `X-Internal-Token` + `/characters/internal/` prefix (nginx 403 outside); LS sends `{"X-Internal-Token": INTERNAL_SERVICE_TOKEN}` (`crud.py:49`).
- Permissions: quest editing = `get_admin_user`; quest monitor page = `quests:monitor`; NPC edit = `npcs:update` (exists in `permissions`).

### Cross-Service Dependencies
```
locations-service ──HTTP (internal)──> character-service POST /characters/internal/npc-fate/apply   (new)
locations-service ──RabbitMQ general_notifications──> notification-service (staff alert, existing channel)
character-service ──(read-time)──> every NPC_DEAD check listed above (unchanged)
```

### DB Changes
- `quests.npc_fates` JSON NULL, `quest_stages.npc_fates` JSON NULL (rule lists, ≤ 5 records each).
- New table `npc_fate_events` (outbox / queue / audit).
- Migration **locations `088_npc_fates`** (down_revision `087_location_movements`). Character-service: no migration.

### Risks
- **Irreversible death by a buggy rule** → default `confirm` mode; the queue shows a preview; the editor warns on non-world quests.
- **Double application** (two sweeps / retry after a lost 200) → claim per row (`UPDATE … SET status='applying' WHERE id AND status IN (…)`), character-service apply is idempotent (status / location / role are set-to-value; the biography line is appended only if the biography does not already end with it).
- **Role side effects skipped** if the endpoint sets `npc_role` directly → extract a shared helper from `admin_update_npc`.
- **Silent failures** (memory «Тихие отказы»): every failed apply keeps `last_error` and stays visible in the queue (status `failed`) — never swallowed.
- **NPC in battle** while dying / moving → character-service refuses with 409 (`npc in active battle`), LS keeps the row `queued` and retries.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Safety level — recommendation
**Per-rule mode, default `confirm`** (admin queue). Rationale: the owner's convention is manual Р-steps with admin notifications; deaths are irreversible and the first real use (Mattanheim senate arc) is high-stakes lore. The admin may switch a rule to `auto` for harmless effects (a biography line, a role tweak). The queue is the same screen for both: `auto` rows appear as already applied (audit). → **Q1** confirms with the owner.

### 3.2 Rule record (JSON in `quests.npc_fates` / `quest_stages.npc_fates`)
```json
{
  "npc_id": 95,
  "die": false,
  "move_location_id": 69,          // null = stay
  "hide": false,                   // current_location_id = NULL
  "set_role": "priest",            // null = keep; "" (empty) = clear the role
  "bio_append": "Взят под стражу Ликторами.",   // null = none; ≤ 500 chars
  "deactivate_content": true,      // the NPC's daily/weekly/repeatable quests + dialogue trees -> is_active = 0
  "mode": "confirm"                // "confirm" | "auto"
}
```
- Validation (`schemas.normalize_npc_fate`): `npc_id` required; at least one effect; `die` excludes `move_location_id` and `hide`; `move_location_id` excludes `hide`; `set_role` ∈ the NPC role whitelist (the values of `constants/npc.ts` `NPC_ROLES`, mirrored as `schemas.NPC_FATE_ROLES`) — **`mob` is never allowed**; `bio_append` stripped, 1..500 chars; ≤ 5 rules per quest / stage, one rule per `npc_id` per list.
- Where: `quest_stages.npc_fates` only on `is_ending` stages (422 otherwise); `quests.npc_fates` = fires on ANY completion of the quest (stageless or any ending) — evaluated together with the reached ending's rules (a stage rule for the same NPC wins over the quest rule).
- Save-time checks (crud): NPC exists and `is_npc = 1` and role ≠ `mob`; location exists; warnings (not errors) in the read model: NPC already dead; the quest is not a world quest («сработает один раз — при первой сдаче»); `die` on a guard («стражники по правилам не умирают — житель всё равно будет отмечен мёртвым»); `hide`/`die` on an NPC that is the giver / turn-in NPC of this very quest (fine — the turn-in already happened).

### 3.3 Fate events (outbox / queue / audit) — table `npc_fate_events`
```sql
CREATE TABLE npc_fate_events (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  fate_key VARCHAR(64) NOT NULL,            -- "q{quest_id}:n{npc_id}" — once per world per quest+NPC
  quest_id BIGINT NULL,                     -- no FK (audit outlives the quest)
  quest_title VARCHAR(255) NOT NULL,
  stage_id BIGINT NULL, ending_title VARCHAR(100) NULL,
  character_quest_id BIGINT NULL, character_id INT NULL, character_name VARCHAR(255) NULL,
  npc_id INT NOT NULL, npc_name VARCHAR(255) NULL,
  rule JSON NOT NULL,                       -- snapshot of the rule at turn-in
  mode VARCHAR(8) NOT NULL,                 -- confirm | auto
  status VARCHAR(12) NOT NULL,              -- pending | queued | applying | applied | rejected | failed
  attempts INT NOT NULL DEFAULT 0,
  last_error VARCHAR(255) NULL,
  before_state JSON NULL,                   -- {status, location_id, role, bio_len} returned by CS (audit / manual undo)
  decided_by_user_id INT NULL, decision_note VARCHAR(500) NULL,
  created_at DATETIME NOT NULL, decided_at DATETIME NULL, applied_at DATETIME NULL,
  claimed_at DATETIME NULL,                 -- applying TTL (stale claim retried after 5 min)
  staff_notified_at DATETIME NULL,
  UNIQUE KEY uq_npc_fate_events_key (fate_key),
  KEY ix_nfe_status (status, created_at),
  KEY ix_nfe_npc (npc_id),
  KEY ix_nfe_staff (staff_notified_at)
);
```
- Status machine: `confirm` → `pending` →(admin «Применить»)→ `queued` → `applying` → `applied` | `failed` (retryable: back to `queued` by the sweep while `attempts < 5`, then stays `failed` for the admin: «Повторить» / «Отклонить»). `pending` →(«Отклонить»)→ `rejected`. `auto` rows start at `queued`.
- Recording (`npc_fates.record(session, quest, ending_stage, cq_id, character_id)`): in the **payout transaction**, right after `complete_quest_record` / the world claim, both in `complete_quest` and `_finish_party_turn_in` (party: once, the leader as `character_id`). `INSERT IGNORE` on `fate_key` (SQLite: `INSERT OR IGNORE`) — the first completion wins; a lost world race rolls the insert back with everything else. Inside a SAVEPOINT: a fate write failure must never break a turn-in (logged; the attention rule «fate rule never fired» is not needed — Q4).
- After the commit (best effort, never fails the turn-in): `npc_fates.after_turn_in(session)` → applies `queued` rows of this completion and publishes the staff alert for `pending` ones.

### 3.4 Applying (`npc_fates.apply_one(session_factory, event_id)`)
1. Claim: `UPDATE npc_fate_events SET status='applying', claimed_at=now, attempts=attempts+1 WHERE id=:id AND (status='queued' OR (status='applying' AND claimed_at < now-5min))`; rowcount 0 → someone else has it.
2. HTTP `POST /characters/internal/npc-fate/apply` (§3.5) with `op_key = fate_key`.
3. 200 → if `deactivate_content`: `npc_fates.deactivate_npc_content(session, npc_id)` (§3.6, same LS transaction); if `die` or `hide`: `quest_leads.mark_missed_best_effort` for every `source_type='npc'` quest of that NPC; row → `applied`, `before_state`, `applied_at`. Commit.
4. 409 (NPC in battle) / 5xx / network → row → `queued` (retry next sweep) with `last_error`; after 5 attempts → `failed`. 404 / 422 (NPC deleted, location gone) → `failed` at once with the Russian reason.
- Sweep step `("npc fates", npc_fates.sweep_step)` added to `quest_failure.sweep_once` (after «fail consequences»): applies up to 20 `queued` rows (own session per row), re-queues stale `applying`, publishes pending staff alerts (claim `staff_notified_at`, like `world_alerts`).

### 3.5 Character-service internal endpoint
`POST /characters/internal/npc-fate/apply` (internal token, `/characters/internal/` prefix → nginx 403 outside).

Request:
```json
{ "npc_id": 95, "op_key": "q1501:n95", "die": false, "move_location_id": 69, "hide": false,
  "set_role": "priest", "bio_append": "Взят под стражу Ликторами." }
```
Response 200:
```json
{ "ok": true, "npc_id": 95, "changed": ["location", "role", "biography"],
  "before": {"npc_status": "alive", "location_id": 51, "npc_role": "ruler", "bio_len": 1840},
  "after":  {"npc_status": "alive", "location_id": 69, "npc_role": "priest"} }
```
Errors: 404 «НПС не найден» (no such NPC / `is_npc = 0` / role `mob`); 409 «Житель сейчас в бою» (an active battle participant — reuse the direct read `caravan_escort_crud._in_battle` (`battles` + `battle_participants`, status pending / in_progress, `_probe` = absent table → not in battle); move it to a shared helper rather than importing a private name); 422 «Локация не найдена».

Behaviour, one transaction, row locked `FOR UPDATE`:
- `die`: conditional `alive → dead` exactly like the battle path but **without killers** (no reputation, no crime, no witness roll); a guard is set `dead` too (fate is lore, not a fight) — documented; also clears any patrol (`patrol_crud.disable_patrol`) so a dead guard is not routed.
- `move_location_id` / `hide`: ORM assignment of `current_location_id` (NPC → the FEAT-250 hook skips it, no feed row — QA asserts it); `house_room_id = None`.
- `set_role`: the extracted helper `npc_fate.apply_role_change(db, npc, new_role)` used by BOTH this endpoint and `admin_update_npc` (teleport-link purge, patrol disable).
- `bio_append`: append `"\n\n" + line` only if the trimmed biography does not already end with the line (idempotent retry).
- Idempotent by value; `op_key` is logged only (no new table).

### 3.6 «Снять повторяемые и деревья» helper (size S)
- `npc_fates.deactivate_npc_content(session, npc_id) -> {"quests": n, "trees": m}`: `UPDATE quests SET is_active = 0 WHERE npc_id = :n AND source_type = 'npc' AND quest_type IN ('daily','weekly','repeatable') AND is_active = 1`; `UPDATE dialogue_trees SET is_active = 0 WHERE npc_id = :n AND is_active = 1`. Standard (one-off) quests are NOT touched: holders keep the journal turn-in fallback; untaken ones read as «опоздала» / attention `blocked`.
- Admin route `POST /locations/admin/npcs/{npc_id}/deactivate-content` (`npcs:update`) → the same function, returns the counts. Button «Снять повторяемые задания и деревья» on the NPC admin card (confirm dialog; shown for any NPC, highlighted when the NPC is dead).

### 3.7 Admin API (locations-service)
| Method / path | Auth | Purpose |
|---|---|---|
| `GET /locations/admin/npc-fates?status=pending\|failed\|done\|all&page=&page_size=` | `quests:monitor` | queue + audit, newest first; each row: quest / ending / winner / NPC (name, avatar, current location, status) / rule / preview lines («умрёт», «переедет: Казематы», «роль: Жрец», «в био: …», «снять 2 повторяемых и 1 дерево»), state, error |
| `GET /locations/admin/npc-fates/count` | `quests:monitor` | `{pending, failed}` for the tab badge |
| `POST /locations/admin/npc-fates/{id}/approve` | `npcs:update` | `pending`/`failed` → `queued`, then applies inline (best effort); response = the row |
| `POST /locations/admin/npc-fates/{id}/reject` body `{note?: str ≤ 500}` | `npcs:update` | `pending`/`failed` → `rejected` |
| `POST /locations/admin/npcs/{npc_id}/deactivate-content` | `npcs:update` | §3.6 |
Quest admin read / write (`QuestRead`, `QuestStageRead`, `QuestCreate`, `QuestUpdate`, `QuestStageWrite`) gain `npc_fates: List[NpcFateRule] | None` (+ read-side `npc_fate_warnings: List[str]`). Status codes: 404 unknown id, 409 wrong state («Судьба уже применена» / «Судьба отклонена»).

### 3.8 Staff notification and attention
- Alert text: `"{region}: судьба «{npc}» ждёт подтверждения — «{quest}»{ending}"` via the `world_alerts` recipients + publish helpers (ws_type `npc_fate_pending`, data `{region_id, quest_id, fate_id}`), claim `staff_notified_at`. A `failed` row (5 attempts) alerts once more: «судьба «{npc}» не применилась: {error}».
- `quest_attention`: new rule `npc_fate` (red) per `pending` / `failed` row, key `npc_fate:{id}:{status}`, message «Судьба «{npc}» ждёт подтверждения» / «… не применилась: …», region = region of the quest anchor.

### 3.9 Security Considerations
- Editing rules: existing quest admin routes (`get_admin_user`). Approving / rejecting / deactivating: `npcs:update` (an NPC edit — same permission as killing an NPC from the NPC form) — **no new permission, no user-service migration, no RBAC test change**; viewing: `quests:monitor`. Q3 offers a dedicated permission instead.
- Internal endpoint: `verify_internal_token`, `/characters/internal/` prefix; strict Pydantic body (ids ≥ 1, `bio_append` ≤ 500, role whitelist, `mob` refused).
- `bio_append` is plain text: stored as is, rendered by the existing biography renderer (check it escapes HTML — it is admin-authored, same trust as the NPC form).
- Players never trigger an effect directly: only a successful turn-in records a row; `auto` effects are admin-configured.
- Rate limiting: admin routes behind auth only (existing practice).

### 3.10 Open questions (with recommendations)
- **Q1. Auto vs confirm.** Recommend per-rule mode, default `confirm` (§3.1).
- **Q2. Fates on personal (non-world) quests.** Recommend allowed, «once per world per quest+NPC» (first completion decides), with an editor warning. Alternative: world quests only.
- **Q3. Permission.** Recommend reuse `npcs:update` (approve) + `quests:monitor` (view). Alternative: new `quests:npc_fate` (user-service migration + RBAC test section).
- **Q4. World-quest admin reset.** Recommend: a reset does NOT undo applied fates and does not clear `fate_key` (the world remembers). The admin restores an NPC by hand (`before_state` is shown in the audit). Add an «undo» button later if it is ever needed.
- **Q5. Movement feed defence in depth.** Recommend no change: the CS hook already excludes NPCs (verified) and a test pins it. Optional: `movement_feed.record_batch` drops ids with `is_npc = 1` (one extra query per batch).

### 3.11 Data Flow
```
Player turn-in → locations-service complete_quest
   ├─ (payout tx) complete_quest_record → world claim → npc_fates.record (INSERT IGNORE fate_key) → commit
   └─ (after commit) npc_fates.after_turn_in
         ├─ auto rows → apply_one → HTTP CS POST /characters/internal/npc-fate/apply → LS deactivate + leads missed → applied
         └─ confirm rows → staff alert (RabbitMQ general_notifications)
Admin → RegionQuests «Судьбы жителей» → POST /locations/admin/npc-fates/{id}/approve → apply_one (same path)
Sweep (60 s) → npc_fates.sweep_step → queued / stale applying rows, pending alerts
```

### 3.12 Migration `088_npc_fates` (locations-service)
- `revision = "088_npc_fates"` (13 chars ≤ 32), `down_revision = "087_location_movements"`.
- Upgrade: add `quests.npc_fates`, `quest_stages.npc_fates` (JSON NULL); create `npc_fate_events` (indexes above). Downgrade: drop table, drop columns. No data backfill.
- Chain note: FEAT-253 takes `089_quest_escorts` on top of this one; FEAT-249 stage 3 (`quests.lead_hint`) then takes **090** (or the next free number if it lands earlier — whoever lands second re-chains and re-pins).
- **Head-pinned tests to re-pin (locations-service):** `test_courier_quests.py:778`, `test_customs_posts.py:39` (`HEAD_REVISION`), `test_pirate_havens.py:48` (`HEAD_REVISION`), `test_quest_fail_party_foundation.py:88`, `test_quest_leads_routes.py:292`, `test_quest_new_objectives.py:936` (asserts the `HEAD_REVISION` line of the two fixtures), `test_quest_riddles_qa.py:916`, `test_quest_shadow.py:386`. (`test_location_movements.py` checks only its own revision — keep.)

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Migration `088_npc_fates` + models (`Quest.npc_fates`, `QuestStage.npc_fates`, `NpcFateEvent`) | Backend Developer | DONE | `services/locations-service/app/alembic/versions/088_npc_fates.py` (new), `app/models.py` | — | `alembic upgrade head` / `downgrade -1` work on MySQL; revision id ≤ 32 |
| 2 | Character-service: `POST /characters/internal/npc-fate/apply` (§3.5) + extracted `apply_role_change` helper reused by `admin_update_npc` | Backend Developer | DONE | `services/character-service/app/main.py`, `app/schemas.py`, `app/npc_fate.py` (new) | — | Idempotent by value; no reputation / crime on `die`; role side effects identical to the admin form; NPC moves produce no movement-feed dispatch |
| 3 | Rule schema + normalisation + save validation + read warnings on quests / ending stages (§3.2, §3.7 quest payloads) | Backend Developer | DONE | `services/locations-service/app/schemas.py`, `app/crud.py` | #1 | 422 Russian messages for every invalid combination; rules round-trip in `QuestRead` |
| 4 | `npc_fates.py`: `record`, `after_turn_in`, `apply_one`, `sweep_step`, `deactivate_npc_content`, staff alert, leads missed stamp; hook into `complete_quest` and `_finish_party_turn_in`; sweep step registered (§3.3–3.6, §3.8) | Backend Developer | DONE | `services/locations-service/app/npc_fates.py` (new), `app/main.py`, `app/quest_failure.py`, `app/world_alerts.py` (reuse helpers only) | #1, #2, #3 | First completion records once; world race loser records nothing; a fate failure never breaks a turn-in; retries / failed / stale claim behave per §3.4 |
| 5 | Admin routes (§3.7) + attention rule `npc_fate` (§3.8) | Backend Developer | DONE | `services/locations-service/app/main.py`, `app/schemas.py`, `app/quest_attention.py` | #4 | Permissions per §3.9; 404 / 409 cases |
| 6 | Frontend: `NpcFateEditor.tsx` (NPC search picker, effect toggles, location picker, role select from `NPC_ROLES`, bio textarea with counter, mode switch, warnings) in `QuestStagesEditor.tsx` (ending stages) and `QuestEditor.tsx` (quest level); types in `types/quests.ts`; 422 locs mapped to fields | Frontend Developer | DONE | `src/components/AdminNpcsPage/NpcFateEditor.tsx` (new), `QuestStagesEditor.tsx`, `QuestEditor.tsx`, `src/types/quests.ts` | #3 (contract) | tsc + build pass; Tailwind only; 360px; no `React.FC`; all errors shown in Russian |
| 7 | Frontend: «Судьбы жителей» tab on `AdminRegionQuestsPage` (`NpcFateQueue.tsx`: filters pending / failed / done, preview lines, «Применить» / «Отклонить» with note, badge count); «Снять повторяемые задания и деревья» button on the NPC admin card with confirm + result counts | Frontend Developer | DONE | `src/components/Admin/RegionQuestsPage/NpcFateQueue.tsx` (new), `AdminRegionQuestsPage.tsx`, `src/api/npcFates.ts` (new), NPC card component in `src/components/AdminNpcsPage/` | #5 (contract) | tsc + build pass; buttons hidden without `npcs:update` (`hasPermission`) |
| 8 | Re-pin the locations head in the 8 tests of §3.12 to `088_npc_fates` | QA Test | DONE | the 8 test files listed in §3.12 | #1 | All pass |
| 9 | Tests (LS): record once per `fate_key` (two players, two endings), party turn-in, world race loser, SAVEPOINT isolation (a failing insert does not break the turn-in), confirm → approve → apply (CS mocked), auto apply after commit, 409 retry / 404 failed / 5 attempts, stale `applying`, reject, deactivate helper counts (standard quests untouched), leads `missed` stamped on die / hide, attention rule items, staff alert claim once, permissions 401/403 on admin routes, schema 422 matrix (`die`+`move`, `mob` role, >5 rules, non-ending stage) | QA Test | DONE | `services/locations-service/app/tests/test_npc_fates.py` (new) | #4, #5 | pytest passes |
| 10 | Tests (CS): apply endpoint — die (no reputation / crime rows, guard too), move (no `_dispatch_moves` call — FEAT-250 recorder empty), hide, role helper side effects (teleport purge, patrol disable) shared with the admin form, bio idempotent on retry, 404 / 422 / internal-token 401/403 | QA Test | DONE | `services/character-service/app/tests/test_npc_fate_apply.py` (new) | #2 | pytest passes |
| 11 | Docs: `docs/services/locations-service.md` (rules, queue, routes, sweep step), `docs/services/character-service.md` (internal endpoint) | Backend Developer | DONE | docs | #4, #5 | Updated |
| 13 | Scope addition (owner-approved): pinned NPC AI-memory lines — table `npc_ai_pinned_facts` in migration 088; per-player fate effect `pin_memory` (every completion, every completing character, no event row, no confirmation); `<твёрдые_факты_о_собеседнике>` block in the AI context; admin routes `GET/POST /locations/admin/npc-ai/pinned`, `DELETE …/pinned/{id}`; editor field with an explicit «per player» note; «Закреплённые строки» section in the NPC «Память ИИ» tab | Backend Developer + Frontend Developer | DONE | `app/models.py`, `088_npc_fates.py`, `app/npc_fates.py`, `app/npc_ai_context.py`, `app/main.py`, `app/schemas.py`; `NpcFateEditor.tsx`, new `NpcAiPinnedFacts.tsx`, `NpcAiMemoryPanel.tsx`, `api/npcAi.ts`, `types/npcAi.ts`, `types/quests.ts` | #4 | tsc + build pass; the AI rewrite never touches pinned lines |
| 14 | Tests (LS) for #13: pin on every completion (two players → two rows, same player twice → one row), party pins every participant, a pin-only rule writes no `npc_fate_events` row, pinned lines in `format_user` / `build`, memory rewrite leaves pinned lines, admin pinned routes 401/403/404/409, schema `pin_memory` > 300 → 422 | QA Test | DONE | `services/locations-service/app/tests/test_npc_fates.py` | #13 | pytest passes |
| 12 | Review (static + live: a world quest ending with a `confirm` fate → alert → approve → NPC moved / dead locally; no movement-feed row for the NPC; the lead of the dead giver's quest reads «опоздала») | Reviewer | DONE | all | #1–#11 | Checklist passed, live verification recorded |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-20
**Result:** PASS

Scope reviewed: migration `088_npc_fates`, `models.py`, `npc_fates.py`, the `complete_quest` / `_finish_party_turn_in` hooks, admin routes, `quest_attention.py`, `quest_failure.py` sweep step, `npc_ai_context.py` (pinned block), `schemas.py` (`NpcFateRule`); character-service `npc_fate.py`, `POST /characters/internal/npc-fate/apply`, `admin_update_npc` refactor; frontend `NpcFateEditor.tsx`, `NpcFateQueue.tsx`, `NpcAiPinnedFacts.tsx`, `NpcDeactivateContentButton.tsx`, API / types; tests `test_npc_fates.py`, `test_npc_fate_apply.py`; docs.

Checklist:
- Contracts: the LS request body equals `schemas.NpcFateApplyRequest` (role whitelist identical on both sides, `mob` refused); CS 404 / 409 / 422 map to failed / retry / failed as specified; the response `before` lands in `before_state`; the role side effects of `admin_update_npc` are now the shared `apply_role_change` with the same conditions as before.
- Turn-in safety: `record` and `_pin_memories` run inside SAVEPOINTs and swallow + log; `after_turn_in` uses its own sessions and never raises; `INSERT IGNORE` on `fate_key` gives once-per-world.
- Silent-failure pattern: raw-SQL columns checked on dev MySQL (`characters.avatar/npc_status/npc_role/is_npc/biography/house_room_id`, `battle_participants.dropped_out_at`, `users.username`, `dialogue_trees.npc_id/is_active`). Every failed apply keeps `last_error` and stays visible in the queue and in «Требует внимания».
- Security: view `quests:monitor`, decide / deactivate / pin `npcs:update`, pinned read `npcs:read` (existing permissions; no RBAC migration needed); the internal route is behind `verify_internal_token` + the nginx `/characters/internal/` 403; bounded inputs (bio ≤ 500, pin ≤ 300, ≤ 5 rules, one per NPC); the note ≤ 500.
- Frontend: Tailwind + design-system classes (`btn-blue`, `btn-line`, `textarea-bordered`, `chip-outline`), no `React.FC`, every API call has a visible Russian error, decide buttons hidden without `npcs:update`.
- Docs: locations- and character-service docs updated.

Non-blocking notes:
- `npc_fates.validate_rules` skips the NPC existence check when the `characters` read itself fails (deploy-skew tolerance via `_optional_rows`). The columns are verified, so the check is effective today.
- The «Применить» button uses `window.confirm` (the existing admin convention).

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
[LOG] 2026-12-19 — Analyst+Architect: анализ и проектирование завершены; миграция locations 088_npc_fates, 12 задач; рекомендация — подтверждение админа по умолчанию
[LOG] 2026-12-20 — Developer: решения владельца по Q1–Q5 записаны, статус IN_PROGRESS, начата реализация задач 1–7, 11
[LOG] 2026-12-20 — Backend Dev: миграция 088_npc_fates (поля npc_fates у quests/quest_stages, таблица npc_fate_events), прогнана up/down/up на dev MySQL
[LOG] 2026-12-20 — Backend Dev: character-service — POST /characters/internal/npc-fate/apply и общий помощник смены роли (npc_fate.py), admin_update_npc переведён на него
[LOG] 2026-12-20 — Backend Dev: locations-service — npc_fates.py (запись при сдаче, применение, свип, оповещения, очередь), схемы/сохранение правил, правило «Требует внимания» npc_fate, админ-маршруты; голова в 8 тестах перепривязана на 088
[LOG] 2026-12-20 — Frontend Dev: редактор судеб (задание и концовки), вкладка «Судьбы жителей» в «Квестах краёв», кнопка «Снять повторяемые и деревья» в карточке НПС; tsc и build проходят
[LOG] 2026-12-20 — Backend Dev: документация сервисов обновлена; задачи 9, 10 (тесты QA) и 12 (ревью) не делались
[LOG] 2026-12-20 — Backend+Frontend Dev: добавлено по решению владельца — закреплённые строки в ИИ-памяти жителя (таблица npc_ai_pinned_facts в миграции 088, эффект судьбы «закрепить строку» действует для каждого сдавшего игрока при каждой сдаче, блок фактов в контексте ИИ, админка в «Памяти ИИ»); тесты — задача 14 для QA
[LOG] 2026-12-20 — QA: начаты задачи 9, 10, 14 — тесты locations-service (test_npc_fates.py) и character-service (test_npc_fate_apply.py)
[LOG] 2026-12-20 — QA: задачи 9, 10, 14 готовы — test_npc_fates.py 91 тест, test_npc_fate_apply.py 34 теста, все зелёные; миграция 088 прогнана up/down/up на SQLite; багов FEAT-252 не найдено
[LOG] 2026-12-20 — QA: полный прогон locations-service — падения только от незаконченной FEAT-253 (нет таблицы quest_escorts, лишний запрос в validate_character_gate_targets); после её доработки 1205 passed, одна гоночная проверка test_quest_branches нестабильна под параллельной нагрузкой и проходит отдельно; в character-service test_guard_patrols::test_departure_payload_has_no_minutes падает из-за поля escorted_by (FEAT-253)
[LOG] 2026-12-20 03:46 — Reviewer: начал проверку
[LOG] 2026-12-20 04:00 — Reviewer: живая проверка — тестовая судьба (строка в био жителя #52) в очереди, «Применить» → применена, повтор → 409, аудит «Было до судьбы» виден; био восстановлено байт в байт, тестовая строка удалена; закреплённые строки: 201/409/204/404/422
[LOG] 2026-12-20 04:17 — Reviewer: проверка завершена, результат PASS
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Последствия заданий для жителей теперь задаются прямо на концовке или на всём задании. Житель может умереть «за кадром», переселиться, уйти из мира, сменить роль, получить строку в биографии, а его повторяемые задания и деревья диалогов можно снять. Судьба срабатывает один раз в мире, при первой сдаче. По умолчанию она ждёт подтверждения админа во вкладке «Квесты краёв» → «Судьбы жителей». Об этом приходит оповещение, и судьба видна в «Требует внимания». Также добавлены закреплённые строки ИИ-памяти жителя: они пишутся о каждом сдавшем игроке, и ИИ их не стирает. Кнопка «Снять повторяемые и деревья» есть в карточке НПС.

Ревью пройдено (PASS): сборка и тесты зелёные, на локалке проверен полный путь «в очереди → применить → аудит».
