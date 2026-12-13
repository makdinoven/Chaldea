# FEAT-219: Новые механики квестов — этап A

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Продолжение FEAT-218 (ремонт квестов, на проде 0091a82). Пользователь утвердил 9 новых механик и порядок по этапам:
- **Этап A (эта фича):** 1 цепочки и требования, 2 сдача у НПС, 4 выбор награды, 6 новые цели, 8 уведомления и история.
- Этап B (потом): 3 этапы квеста, 5 ветки/концовки через условия в диалогах.
- Этап C (потом): 7 таймеры и провал, 9 групповые квесты.
Анализ текущей системы — `DONE-FEAT-218-quest-system-rework.md` §2–§3 (с поправкой на то, что ремонт уже сделан).

### Бизнес-правила
1. **Цепочки и требования для взятия.** Квест может требовать: выполненный другой квест (один или несколько), минимальный уровень, ступень репутации в крае, ступень славы. Пока требование не выполнено, квест у НПС **показывается с замком** и подсказкой «Нужно: …»; взять нельзя.
2. **Сдача у НПС.** Для каждого квеста админ выбирает: сдавать из журнала (как сейчас) или только у НПС — квестодателя или указанного другого НПС. Сдача у НПС — через диалог с ним (с постом «Диалог с НПС», как любой разговор).
3. **Выбор награды.** Кроме обязательной награды квест может иметь несколько вариантов на выбор (предмет / деньги / опыт и т.п.); при сдаче игрок выбирает ровно один.
4. **Новые цели:**
   - отыграть пост с намерением в нужной локации (длина от N символов);
   - скрафтить предмет;
   - собрать ресурс профессией;
   - пройти подземелье;
   - убить моба в определённой локации или регионе;
   - сопроводить караван / довезти груз.
5. **Уведомления и история.** Уведомления «Цель выполнена», «Квест можно сдать» (и т.п.); вкладка «Выполненные» в журнале.

### UX / Пользовательский сценарий
- У НПС видны квесты, в том числе закрытые замком с требованиями.
- Игрок выполняет цели нового типа; приходят уведомления о прогрессе.
- Сдача — из журнала или у нужного НПС в диалоге; при выборе награды — окно выбора.
- В журнале — вкладка «Выполненные».

### Edge Cases
- Требование перестало выполняться после взятия квеста (репутация упала) — квест остаётся взятым.
- НПС для сдачи удалён/недоступен — админ должен видеть предупреждение.
- Выбор награды и повтор сдачи — без двойной выдачи.

### Вопросы к пользователю
- [x] Закрытые квесты → показывать с замком.
- [x] Механики 1–9 → все берём, по этапам A/B/C как предложил PM.
- [x] Пример квеста → PM придумывает сам (на проде и локалке квестов нет); демо-цепочка для проверки механик.

---

## 2. Analysis Report (filled by Architect as focused analysis — in English)

Base: FEAT-218 (`DONE-FEAT-218-quest-system-rework.md` §2/§3) as committed in `0091a82`. Everything below was re-read in the **current** code.

### Affected Services
| Service | Role in stage A | Files (current) |
|---------|-----------------|-----------------|
| locations-service | owner of quests: schema, admin CRUD, requirements, accept, turn-in, reward choice, event engine, notifications, history; emitters for RP posts and gathering | `app/models.py:530-672`, `app/schemas.py:1199-1760`, `app/crud.py:5770-7040` (engine `SQL_ADVANCE_PROGRESS` :5806, `_quest_event_types` :6704, `_objective_matches` :6722, `_advance_matching_objectives` :6730, `process_quest_event_batch` :6808, `get_available_quests_for_npc` :6283, `accept_quest` :6376, `check_quest_completable` :6598), `app/main.py` (`_auto_progress_quest` :117, post hooks :1163-1178 / :1748-1760, dialogue GET :2772, deliver :3189, admin quests :3917-4016, NPC list :4017, accept :4034, complete :4285, batch route :4580), `app/reputation_read.py`, `app/fame_read.py`, `app/faction_read.py`, `app/rabbitmq_publisher.py`, gathering finalize `crud.finalize_due_sessions` (~:8700) |
| battle-service | emitter (`kill_mob`/`defeat_npc`/`defeat_any`) — add the battle location to `meta` | `app/main.py:760-960` (`_quest_event_for_enemy`, `_send_quest_events`, `_track_cumulative_stats`) |
| inventory-service | emitter `craft_item` (craft + refining) | `app/main.py:2716-2770` (`craft_item` route), `app/crud.py:1878` (`execute_craft`), `:2275` (`refine_items`) + its route |
| dungeon-service | emitter `complete_dungeon` | `app/gameplay.py:3692-3770` (`_handle_open_chest`, boss branch sets `status = "completed"` — the only run-completion point), `app/http_clients.py` |
| character-service | emitters `escort_caravan`, `deliver_cargo` via the existing after-commit hook | `app/location_events.py` (FEAT-218 R10 after-commit thread pool), `app/caravan_escort_crud.py:870-960` (`reward_one`, pass step 6 — claim `rewards_done`), `app/sea_cargo.py:216` (`charge_freight`, owner branch FEAT-217) |
| notification-service | **no code change** — consumer already accepts `category`, `ws_type`, `ws_data` | `app/consumers/general_notification.py`, `app/notification_categories.py` |
| frontend | admin QuestEditor + pickers; player NPC quest board, dialogue, journal, WS | `AdminNpcsPage/QuestEditor.tsx` (1152 l.), `Admin/DungeonsPage/editor/pickers.tsx`, `pages/LocationPage/{NpcQuestsModal,NpcDialogueModal,NpcProfileModal}.tsx`, `ProfilePage/QuestsTab/*`, `hooks/useWebSocket.ts` |

### Existing Patterns
- locations-service: async SQLAlchemy, quest player side = raw `text()` SQL, admin side = ORM + `selectinload`; Pydantic v1; Russian 4xx texts.
- Auth: player routes JWT + `verify_character_ownership` (+ `check_not_activity_locked` when state changes); private reads `visibility.require_private_access`; admin quest routes `get_admin_user`; internal routes `verify_internal_token` under `/…/internal/` (nginx 403).
- Event engine: one matcher (`_quest_event_types` → objective types, `_objective_matches` → target filter), one progress write `SQL_ADVANCE_PROGRESS` (`is_completed` first, `WHERE is_completed = 0` → transitions are exactly-once). Batch route `POST /locations/quests/internal/auto-progress/batch` with a **batch-level** `source_key` receipt in `quest_event_receipts` (INSERT; duplicate → no-op).
- Cross-service emitters: battle-service (one batch per battle, key `battle:{id}`), character-service `location_events.py` (ORM `set` listener + `after_commit` → thread pool → batch route, no key).
- Rewards: gold via ledger (`quest_reward:cq:{cq_id}`), XP via `add_experience`, items via `quest_reward_grants` + inventory `operation_key` (exactly-once), reputation/fame/faction after commit with idempotency keys.

### What each stage-A rule needs (where things come from today)
1. **Requirements.** Already stored on `quests`: `min_level` (but the NPC list **hides** higher-level quests — `crud.py` `Quest.min_level <= char_level`), `min_reputation_tier` (region = quest giver's region via `reputation_read.quest_gates`), `min_fame_tier` (`fame_read.quest_fame_gates`), faction/rank (`faction_read`). Missing: **prerequisite quests**. Level = `characters.level`; reputation = `reputation_read.effective_value(character, region)` + tiers; fame = `character_renown.fame` + `fame_read` tiers; completed quests = `character_quests.status='completed'` (history kept since FEAT-218 R12). Gate failures today are separate texts («Нужна репутация: X», «Нужна слава: X», 400 «Требуется уровень N»).
2. **Turn-in at NPC.** `/quests/{id}/complete` has no NPC/location check. NPC interaction gate = `npc_dialogue` intent post naming that NPC on the NPC's location (`crud.check_action_gate`, helper `main._require_npc_gate` = gate + NPC reputation tier). Gates expire when the character leaves the location, so a valid gate also proves presence. NPC liveness: `characters.npc_status` ENUM(alive, dead). GET dialogue 404s for an NPC without an active tree → turn-in must not depend on a dialogue tree.
3. **Reward choice.** Nothing exists. Completion (`main.py:4285`) already does conditional `active→completed` + gold (one ledger key) + XP + `pending` grants in one commit, items after commit — a chosen option can be folded into the same commit.
4. **New objectives — event origins:**
   - RP post with intent: `create_new_post` (`main.py:~1083`) and `move_and_post` (`main.py:~1700`) — both know `character_id`, `location_id`, plain-text `char_count`, and the normalized gate list (`[{action_type ∈ GATED_POST_TYPES = combat, pvp, gathering, dungeon, npc_dialogue, caravan; targets: [ids]}]`). House posts (`houses.py:1843`) are not in a location → out of scope.
   - Craft: inventory-service `POST /inventory/crafting/{cid}/craft` → `crud.execute_craft` (result item + quantity, `recipe.profession_id`); refining `crud.refine_items`. Sync service, no quest emission today.
   - Gather: locations-service `crud.finalize_due_sessions` (lazy finalize of `gathering_sessions`, calls inventory `/gathering/award`, skill slug from `_CATEGORY_TO_SKILL_SLUG`: mining/herbalism/woodcutting/foraging; the session row is the claim — status → `completed`/`inventory_full` with `result_quantity`).
   - Dungeon completion: dungeon-service `gameplay._handle_open_chest` boss branch (`session_obj.status = "completed"`, then commit) — the only completion point; members `_member_ids(session_obj)`; `dungeon.id`, `dungeon.location_id`.
   - Kill in location/region: battle-service already sends one event per (player on the winning team × defeated enemy) in one batch; `battle_state["location_id"]` is available (`main.py:581`). Region of a location: `econ_ledger.resolve_location` (locations-service, used by `reputation_read.location_region`).
   - Escort / cargo: character-service caravan pass step 6 `caravan_escort_crud.reward_one(escort_id)` — claimed once by `UPDATE … rewards_done = 1` (contraband branch claims too, without rewards); `econ_caravans.from_region_id/to_region_id`. Own-ship cargo: `sea_cargo.charge_freight(..., owner_id)` pays the freight to the ship owner when a caravan is unloaded at its landing port (idempotent `caravan:c<id>:freight`). Both run inside sync transactions → must emit after commit (reuse `location_events` after-commit plumbing).
5. **Notifications / history.** locations-service has `rabbitmq_publisher.publish_notification(_sync)` → `general_notifications` (category `world`, no `ws_type`). The consumer supports `category` (configurable `progress` exists — «Прогресс») and `ws_type`/`ws_data`; frontend `useWebSocket.ts` puts unknown `ws_type`s into the bell with a popup (`default:` branch) and has `bellLink(type)` for deep links. Character → user: `characters.user_id`. History: only `GET /quests/active`; completed rows are kept (R12) — index needed for paging.

### Cross-Service Dependencies (stage A)
```
battle-service    ──HTTP──> locations  POST /locations/quests/internal/auto-progress/batch  (+ meta.location_id)        [changed payload, compatible]
inventory-service ──HTTP──> locations  POST …/auto-progress/batch  (craft_item)                                          [new caller]
dungeon-service   ──HTTP──> locations  POST …/auto-progress/batch  (complete_dungeon, per-event source_key)               [new caller]
character-service ──HTTP──> locations  POST …/auto-progress/batch  (visit_location | escort_caravan | deliver_cargo)    [extended]
locations-service ──in-process──> engine (rp_post, gather_resource, talk_to, complete_quest, write_*)
locations-service ──RabbitMQ general_notifications──> notification-service ──WS──> frontend (ws_type quest_update)
```

### DB Changes (summary — details §3.6)
- locations-service only: new tables `quest_prerequisites`, `quest_reward_options`; new columns `quests.turn_in_mode`, `quests.turn_in_npc_id`, `quest_objectives.params`, `character_quests.reward_option_id`, `character_quests.reward_snapshot`, `character_quests.ready_notified_at`, index for history. Alembic head `064_quest_progress_repair` → `065_quest_mechanics_a`.
- No schema change in other services.

### Risks
- **Same-file parallel work** in locations-service `crud.py`/`main.py` (three backend tasks) — tasks are split by section; Edit-only, never Write on shared files (see §4).
- **Message/status change of quest gates** (requirements unify into «Нужно: …», level becomes 403) — existing tests `test_reputation_gates.py`, `test_quest_fame.py`, level tests assert old texts → QA updates them; frontend only displays `detail`.
- **Notification noise** — one message per transition; «ready» supersedes «objective done»; category `progress` is mutable by the player.
- **Emitter failures are silent by design** (best effort, logged with status code) — a lost event = lost progress tick, same as today.
- **`quest_event_receipts` growth** — only keyed events write receipts (battle, dungeon, escort, cargo, gather); RP posts/crafts are not keyed. Cleanup → ISSUES.md follow-up (LOW).

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Principles
- One engine, one completion path. New objective types = matcher branches + emitters; NPC turn-in and reward choice go through the **existing** `POST /quests/{id}/complete` (extended), not a second completion route.
- **Requirements are a reusable evaluator** (`locations-service/app/quest_requirements.py`), not quest-specific code: a requirement is a small typed record `{kind, …}`; quests build their list from columns + `quest_prerequisites`; stage B dialogue conditions will store the same records as JSON on options/nodes and call the same `evaluate()` (new kinds such as `quest_active`, `has_item` are added there later).
- Everything backward compatible: new request fields optional, new response fields additive, old objective types untouched.

### 3.1 Rule 1 — requirements and chains

**Data.** `quest_prerequisites(quest_id, required_quest_id)` — **all-of** semantics (every listed quest must have at least one `completed` row of this character). Max 10 per quest. Existing columns keep their meaning: `min_level`, `min_reputation_tier` (quest giver's region), `min_fame_tier`, faction/rank.

**Evaluator** `quest_requirements.py`:
```python
@dataclass(frozen=True)
class Requirement:          # kinds: quest_completed{quest_id}, min_level{level},
    kind: str               #        reputation_tier{tier, region_id|None = giver region}, fame_tier{tier}
    params: dict

@dataclass(frozen=True)
class RequirementResult:
    kind: str
    text: str               # Russian, without the «Нужно: » prefix, e.g. «уровень 5»
    met: bool

class RequirementContext:   # per character, lazily cached reads (level, completed quest ids,
    ...                     # fame value + tiers, reputation value per region + tiers, quest titles)

async def evaluate(ctx, requirements) -> List[RequirementResult]
def quest_requirements(quest, prerequisite_ids) -> List[Requirement]   # adapter for quests
def locked_reason(results) -> Optional[str]   # "Нужно: уровень 5; задание «Знак Скитальцев»; ..." or None
```
- Texts: `уровень N`, `задание «Title»` (title of a faction quest is replaced by `предыдущее задание` — no leak of secret factions' quests), `репутация в крае: <tier name>`, `слава: <tier name>`.
- One NPC list = one context (≤ 1 query per kind for the whole list). Faction gates and the NPC-level reputation gate stay as they are (they come first, unchanged texts: a secret faction's quest stays hidden, NPC gate message unchanged).

**NPC quest list** `GET /locations/npcs/{npc_id}/quests?character_id=` — the `min_level <= char_level` SQL filter is **removed**: higher-level quests are listed locked. Per item, additive fields:
```json
{ "requirements": [ { "kind": "min_level", "text": "уровень 5", "met": false },
                    { "kind": "quest_completed", "text": "задание «Знак Скитальцев»", "met": true } ],
  "locked_reason": "Нужно: уровень 5",           // existing field, now also covers level & prerequisites
  "turn_in_mode": "npc", "turn_in_npc_id": 41, "turn_in_npc_name": "Хранитель тропы",
  "reward_options": [RewardOptionRead] }
```
`player_status` stays `available|active|completed`; locked = `available` + non-null `locked_reason` (existing frontend contract).

**Accept** `POST /quests/{id}/accept` (and dialogue action `give_quest`, which calls `crud.accept_quest`): order faction (404 hidden / 403) → NPC tier gate (403, unchanged text) → requirements: any unmet → **403** `locked_reason`. (Level failure moves from 400 «Требуется уровень N» to 403 «Нужно: уровень N» — the frontend shows `detail` either way; QA updates the old assertions.) Requirements are **not** re-checked later: a taken quest stays taken (edge case §1).

**Admin save** (`POST/PUT /admin/quests`): `prerequisite_quest_ids: Optional[List[int]]` (None on PUT = unchanged, `[]` = clear). Validation (422, Russian): ids exist, no self-reference, max 10, **no cycle** (DFS over `quest_prerequisites` + the new edges). Delete of a quest that is a prerequisite of another → 409 «Квест нужен для цепочки: «A», «B»» (app check; FK `ON DELETE RESTRICT` as a safety net, IntegrityError → same 409).

**Unlock notification** — see 3.5.

### 3.2 Rule 2 — turn-in mode

**Data.** `quests.turn_in_mode VARCHAR(10) NOT NULL DEFAULT 'journal'` (`journal | npc`), `quests.turn_in_npc_id INT NULL` (only for `npc`; NULL = the quest giver).

**Resolution** `crud.resolve_turn_in(session, quest)` → `{mode, npc_id, npc_name, location_id, location_name, available: bool}`. The NPC is **unavailable** when the row is missing, `is_npc = 0`, `npc_status = 'dead'` or it has no `current_location_id`. Unavailable NPC ⇒ the quest falls back to journal turn-in (players are never stuck) and the admin sees a warning.

**Completion** `POST /locations/quests/{quest_id}/complete` — request extended:
```json
{ "character_id": 12, "npc_id": 41, "reward_option_id": 7 }   // npc_id, reward_option_id optional
```
Order (new steps in **bold**): ownership → activity lock → completable check → **turn-in check** → **reward option check** → collect take → conditional completion + gold + XP + grants (one commit) → after-commit effects (unchanged) → **unlock notifications**.
- Turn-in check, mode `npc` with an available NPC: `npc_id` must equal the resolved NPC, else **409** «Сдать задание можно только у НПС «{name}» ({location})». Then `_require_npc_gate(session, character_id, npc_id, MSG)` → 403 «Нужен пост-намерение «Диалог с НПС» с этим персонажем» / NPC tier 403. Mode `journal`: `npc_id` ignored.
- Both checks happen **before** the collect take → a refused turn-in changes nothing.

**Where the player turns in at the NPC.** Turn-in must work for NPCs without a dialogue tree, so offers come from a dedicated read and are also embedded in the dialogue:
- `GET /locations/npcs/{npc_id}/turn-ins?character_id=` (`require_private_access`) → `List[TurnInOffer]`: the character's active quests whose resolved turn-in NPC is `npc_id` and mode `npc` and NPC available:
```json
[ { "quest_id": 9, "character_quest_id": 55, "title": "Ремесло дороги", "ready": true,
    "missing": [],                                   // texts of unfinished objectives when ready=false
    "reward_currency": 0, "reward_exp": 0, "reward_items": [RewardItem],
    "reward_options": [RewardOptionRead] } ]
```
  No gate check on this read (it shows what can be turned in; the POST checks the gate). Cheap: reuses `_objective_rows` + `held_item_counts`.
- `GET /npcs/{npc_id}/dialogue` (own character, after gate) → additive `turn_ins: List[TurnInOffer]` like `deliveries`.
- Journal (`GET /quests/active`) items gain `turn_in_mode`, `turn_in_npc_id`, `turn_in_npc_name`, `turn_in_location_id`, `turn_in_location_name`, `can_turn_in_from_journal: bool` (journal mode or NPC unavailable), `reward_options`.

**Admin warnings.** `QuestRead` and `QuestListItem` gain `warnings: List[str]`: «НПС для сдачи удалён», «НПС для сдачи мёртв — игроки сдают из журнала», «НПС для сдачи не стоит ни в одной локации», «Предыдущий квест «X» выключен — цепочка недоступна». Save of a non-existent / non-NPC `turn_in_npc_id` → 422.

### 3.3 Rule 3 — reward choice

**Data.** `quest_reward_options` (0 or 2..6 per quest): `id, quest_id FK CASCADE, sort_order, title VARCHAR(100) NULL, reward_currency INT ≥0, reward_exp INT ≥0, reward_items JSON [{item_id, quantity 1..1000}] (≤5 entries)`. Each option must give something (422 «Вариант награды пуст»); exactly 1 option → 422 «Вариантов должно быть хотя бы два». Ranges as the base reward (gold/xp ≤ 1 000 000, admin-only anyway). Items must exist.

**Admin save.** `reward_options: Optional[List[RewardOptionWrite]]` with optional `id` — diff by id (update in place / insert / delete missing), like objectives. None on PUT = unchanged.

**Turn-in.** Quest has options:
- `reward_option_id` missing → **400** «Выберите награду».
- Not an option of this quest (edited meanwhile) → **400** «Варианты награды изменились — выберите снова».
- In the completion commit: gold = `reward_currency + option.reward_currency` (one ledger op, **same** key `quest_reward:cq:{cq_id}`), XP = base + option (one `add_experience`, XP-book multiplier applies to the sum), grants = base items + option items (`create_reward_grants` with the merged list — existing pending/retry/exactly-once machinery). Plus `UPDATE character_quests SET reward_option_id = :o, reward_snapshot = :snap WHERE id = :cq` in the same commit.
- `reward_snapshot` JSON (also written for quests **without** options): `{"currency": total_gold, "exp": awarded_exp, "items": [{item_id, quantity}], "option": {"id", "title"} | null}` — the history shows what was really given.
- Anti-double: the conditional `active → completed` UPDATE (FEAT-181) is the single claim; a second/concurrent turn-in (other option, other tab) gets 404 «Активный квест не найден» and nothing is paid; the ledger key and grant operation keys protect replays.
- `cumulative_stats.total_gold_earned` gets the total gold.
- Response `QuestCompleteResponse` + `chosen_option: Optional[RewardOptionRead]`.

### 3.4 Rule 4 — new objective types

**Data.** `quest_objectives.params JSON NULL` — per-type, whitelisted keys (unknown key → 422). Changing `params` of an existing objective in the admin resets that objective's progress (same rule as type/target change in `_sync_quest_objectives`).

| objective_type (UI label) | target_id | params | event (emitter) | match rule | increment |
|---|---|---|---|---|---|
| `rp_post` «Отыграть пост» | location, optional (NULL = any) | `min_chars` 300..20000 (default 300), `intent` ∈ GATED_POST_TYPES or NULL (= any post, with or without intent), `intent_target_id` optional (only with `intent`; e.g. NPC of `npc_dialogue`, mob of `combat`) | `rp_post` (locations: `create_new_post`, `move_and_post`) `target_id = location_id`, `meta = {chars, intents: [{action_type, targets}]}` | location; `meta.chars ≥ min_chars`; intent present in `meta.intents`; target in that intent's targets | 1 |
| `craft_item` «Скрафтить предмет» | item, optional | `profession_id` optional | `craft_item` (inventory: craft route + refining route) `target_id = result item`, `meta = {profession_id, recipe_id, kind: craft|refine}` | item; profession | result quantity |
| `gather_resource` «Собрать ресурс (добыча)» | item, optional | `skill_slug` ∈ mining/herbalism/woodcutting/foraging, optional | `gather_resource` (locations: `finalize_due_sessions` after a successful award) `target_id = item`, `meta = {skill_slug, location_id}` | item; skill | units actually added (`result_quantity`) |
| `complete_dungeon` «Пройти подземелье» | dungeon, optional | — | `complete_dungeon` (dungeon-service boss chest) `target_id = dungeon_id`, `meta = {location_id}` | dungeon | 1 |
| kill types `kill_mob`, `kill_mob_any`, `kill_mob_tier`, `defeat_npc`, `defeat_any` (existing) | unchanged | **new optional** `location_id` **or** `region_id` (not both) | unchanged + battle-service adds `meta.location_id` | existing rule **and** location equal / location's region equal (no `meta.location_id` → a filtered objective does not match) | unchanged |
| `escort_caravan` «Сопроводить караван» | NULL | `from_region_id`, `to_region_id` optional | `escort_caravan` (character-service pass step 6, per delivered escort row) `meta = {from_region_id, to_region_id, contraband}` | regions | 1 |
| `deliver_cargo` «Довезти груз (свой корабль)» | NULL | `to_region_id` optional | `deliver_cargo` (character-service `charge_freight` owner branch) `character_id = ship owner`, `meta = {to_region_id, port_location_id}` | region | 1 |

- Existence checks in `validate_quest_objective_targets`: locations (`Locations`), regions (`Regions`), dungeons (`dungeons`), items, professions (`professions`), NPC/mob targets of `intent_target_id` are **not** checked (any id of the intent's target space; documented).
- Region resolution for kill filters: `econ_ledger.resolve_location` once per distinct location per batch (dict cache inside `_advance_matching_objectives`'s caller).
- Matcher implementation: `_quest_event_types` gets the 6 new direct events; `_objective_matches(objective_type, obj_target_id, obj_params, target_id, meta, region_of)` — params-aware; the SELECT in `_advance_matching_objectives` adds `qo.params`. Unknown/new events from old callers are unaffected.
- Old `write_post_in_location` etc. stay (no migration of existing objectives).

**Per-event source keys (batch contract extension, backward compatible).** `QuestAutoProgressRequest` gains `source_key: Optional[constr(max_length=128)]`. Processing: batch-level key as today (whole-batch duplicate → `{"duplicate": true}`); then for every event with its own key `INSERT IGNORE` (MySQL) / `INSERT OR IGNORE` (SQLite) into `quest_event_receipts` in the same transaction — rowcount 0 → that event is skipped. Response gains `skipped: int`. Keys **must not rest on AUTO_INCREMENT ids alone** (FEAT-218 review rule) — add a timestamp of the row:

| Emitter | When | Key |
|---|---|---|
| locations `rp_post` | after the post commit, in-process (`_emit_quest_events` own session, background task) | none (one call per created post) |
| locations `gather_resource` | after the finalizer committed the session result | `gather:{session_id}:{started_at YYYYMMDDHHMMSS}` |
| inventory `craft_item` | `BackgroundTasks` after `db.commit()` (sync `httpx.Client`, timeout 5 s, internal token, log status only) | none |
| dungeon `complete_dungeon` | after the boss-chest commit, one batch for all members | per event `dungeon:{session_id}:{session created_at}:{character_id}` |
| battle `kill_mob…` | unchanged batch key `battle:{id}` | unchanged |
| character `escort_caravan` | `reward_one` (both branches) after its commit — queued via the after-commit hook | `escort:{escort_row_id}:{hired_at stamp}` |
| character `deliver_cargo` | `charge_freight` owner branch, queued, sent after the pass transaction commits | `cargo:{caravan_id}:{created_at stamp}` |

**character-service hook.** `location_events.py` gets a generic `note_quest_event(db, event: dict)` that appends to `session.info["feat219_quest_events"]`; the existing `after_commit` dispatcher sends arrivals **and** queued events in one batch (chunks of 500); rollback clears both. No new thread pool.

**RP posts in locations.** The four separate `_auto_progress_quest` background tasks of each post route are replaced by **one** in-process batch (`write_posts`, `write_post_in_location`, `write_chars`, `write_chars_in_location`, `rp_post`) via a new helper `_emit_quest_events(character_id, events, source_key=None)` (own session, errors swallowed — same contract as `_auto_progress_quest`). Fewer sessions, same semantics.

### 3.5 Rule 5 — notifications and history

**Transitions.** `_advance_matching_objectives` already knows when `SQL_ADVANCE_PROGRESS` flips an objective (rowcount 1 + new count ≥ target). It returns `character_quest_id`, `quest_id`, `objective description`, `just_completed: bool`. All progress paths feed a collector: batch route, `_auto_progress_quest`/`_emit_quest_events`, deliver route, admin custom tick.

**After commit** — new module `quest_notify.py` (locations-service):
1. For each touched `character_quest_id` with a fresh completion: readiness = same rule as `check_quest_completable` (stored done + collect held). Ready → `UPDATE character_quests SET ready_notified_at = NOW() WHERE id = :cq AND ready_notified_at IS NULL AND status = 'active'`; rowcount 1 → **«Задание «{title}» можно сдать»** (+ « у {npc} ({location})» in NPC mode). Exactly once even with concurrent batches.
2. Otherwise per freshly completed objective: **«Цель выполнена: {objective} — «{title}»»** (several objectives of one quest in one batch → one message listing them).
3. After a successful turn-in, if this was the character's **first** completion of the quest: dependents from `quest_prerequisites WHERE required_quest_id = :qid` (active quests only) are evaluated with the requirement evaluator; for each now fully unlocked and not active/completed → **«Доступно новое задание «{title}» — {npc} ({location})»**.
- `_sync_quest_objectives` (admin edit adding/resetting objectives) sets `ready_notified_at = NULL` for active rows of the quest.
- Delivery: `rabbitmq_publisher.publish_notification(user_id, message, category="progress", ws_type="quest_update", ws_data={character_id, quest_id, kind: objective_done|ready|unlocked})` — the publisher gets optional `category`/`ws_type`/`ws_data` params (defaults keep today's behaviour). `user_id` from `characters.user_id` (one query per batch). NPCs (no user) skipped. Publishing runs in the executor after commit, never inside a transaction; failures logged.
- Limitation (documented): a quest whose last missing piece is a `collect` item that simply arrives in the bag gets no «можно сдать» push (collect is live, inventory emits nothing) — the journal shows it ready.

**History.** `GET /locations/quests/completed?character_id=&page=1&page_size=20` (`require_private_access`; `page ≥ 1`, `page_size 1..50`):
```json
{ "total": 3, "page": 1, "page_size": 20,
  "items": [ { "id": 55, "quest_id": 9, "title": "Ремесло дороги", "description": "…", "quest_type": "standard",
               "npc_id": 40, "npc_name": "…", "accepted_at": "…", "completed_at": "…",
               "rewards": { "currency": 120, "exp": 0,
                            "items": [ { "item_id": 3, "quantity": 1, "item_name": "…", "item_image": "…" } ],
                            "option": { "id": 7, "title": "Кошель марок" } } } ] }
```
`rewards` = `reward_snapshot`; legacy rows (NULL) → the quest's current base rewards, `option: null`. Ordered `completed_at DESC, id DESC`. Repeatables appear once per completion. Deleted quests vanish (FK CASCADE — accepted).

### 3.6 DB changes — locations-service `065_quest_mechanics_a` (revises `064_quest_progress_repair`)

Every step checks the schema first (inspector) so a half-applied run can be repeated; mind the MySQL FK-index gotcha (an FK column needs its own index).
```sql
ALTER TABLE quests ADD COLUMN turn_in_mode VARCHAR(10) NOT NULL DEFAULT 'journal',
                   ADD COLUMN turn_in_npc_id INT NULL;
ALTER TABLE quest_objectives ADD COLUMN params JSON NULL;
ALTER TABLE character_quests ADD COLUMN reward_option_id BIGINT NULL,
                             ADD COLUMN reward_snapshot JSON NULL,
                             ADD COLUMN ready_notified_at DATETIME NULL,
                             ADD INDEX ix_cq_char_status_done (character_id, status, completed_at);
CREATE TABLE quest_prerequisites (
  quest_id BIGINT NOT NULL,           -- FK quests.id ON DELETE CASCADE
  required_quest_id BIGINT NOT NULL,  -- FK quests.id ON DELETE RESTRICT
  PRIMARY KEY (quest_id, required_quest_id),
  KEY ix_qp_required (required_quest_id)
);
CREATE TABLE quest_reward_options (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  quest_id BIGINT NOT NULL,           -- FK quests.id ON DELETE CASCADE, indexed
  sort_order INT NOT NULL DEFAULT 0,
  title VARCHAR(100) NULL,
  reward_currency INT NOT NULL DEFAULT 0,
  reward_exp INT NOT NULL DEFAULT 0,
  reward_items JSON NULL,
  KEY ix_qro_quest (quest_id)
);
```
`reward_option_id` has **no FK** (history survives option deletion; the snapshot carries the title). Downgrade: drop tables / columns / index (lossy for chains and choices — documented). No data backfill (all new columns nullable / defaulted). Models: `Quest.turn_in_mode/turn_in_npc_id`, relationships `prerequisites`, `reward_options` (cascade on the quest side for options only), `QuestObjective.params`, `CharacterQuest.reward_option_id/reward_snapshot/ready_notified_at`. Revision id `065_quest_mechanics_a` (21 chars).

No migrations in other services; no new permission (quest admin stays `get_admin_user`).

### 3.7 API contracts (all locations-service paths under `/locations`, Pydantic v1)

**Changed — admin (`get_admin_user`)**
- `QuestCreate` / `QuestUpdate` + `prerequisite_quest_ids: Optional[conlist(int, max_items=10)]`, `turn_in_mode: Optional[Literal-like str 'journal'|'npc']` (Create default `journal`), `turn_in_npc_id: Optional[int]` (must be NULL for `journal`), `reward_options: Optional[List[RewardOptionWrite]]`.
- `RewardOptionWrite {id?: int, title?: constr(max_length=100), sort_order: int = 0, reward_currency: conint(ge=0, le=1000000) = 0, reward_exp: conint(ge=0, le=1000000) = 0, reward_items: List[{item_id: int, quantity: conint(ge=1, le=1000)}] (max 5)}`; `RewardOptionRead` = same + `id`, items enriched with `item_name`, `item_image`.
- `QuestObjectiveCreate` + `params: Optional[dict]`; whitelist extended with `rp_post, craft_item, gather_resource, complete_dungeon, escort_caravan, deliver_cargo`; target rules: optional for `rp_post, craft_item, gather_resource, complete_dungeon`; must be NULL for `escort_caravan, deliver_cargo`; per-type param validator (keys, ranges, `location_id` xor `region_id` on kill types, `intent_target_id` requires `intent`).
- `QuestRead` + `prerequisite_quest_ids`, `turn_in_mode`, `turn_in_npc_id`, `reward_options`, `warnings`; `QuestObjectiveRead` + `params`; `QuestListItem` + `warnings`.
- `DELETE /admin/quests/{id}` + 409 when it is a prerequisite.

**Changed — player**
- `GET /npcs/{npc_id}/quests` items + `requirements`, `turn_in_mode`, `turn_in_npc_id`, `turn_in_npc_name`, `reward_options`; higher-level quests now listed (locked).
- `POST /quests/{id}/accept` — requirement failure 403 «Нужно: …» (level was 400).
- `POST /quests/{id}/complete` request + `npc_id?`, `reward_option_id?`; response + `chosen_option?`; new errors 409 (wrong place), 400 (choice missing/stale), 403 (gate).
- `GET /quests/active` items + `turn_in_mode`, `turn_in_npc_id`, `turn_in_npc_name`, `turn_in_location_id`, `turn_in_location_name`, `can_turn_in_from_journal`, `reward_options`; objectives + `params` (for UI hints).
- `GET /npcs/{npc_id}/dialogue` + `turn_ins: List[TurnInOffer] = []` (own character only).

**New — player**
- `GET /npcs/{npc_id}/turn-ins?character_id=` → `List[TurnInOffer]` (private access).
- `GET /quests/completed?character_id=&page=&page_size=` → `CompletedQuestPage` (private access).
- `GET /regions/lookup` → `[{id, name}]` (public, like `/districts/lookup`; for the admin region picker).

**Changed — internal (`X-Internal-Token`)**
- `QuestAutoProgressRequest` + `source_key: Optional[constr(min_length=1, max_length=128)]`; `QuestProgressBatchResponse` + `skipped: int = 0`. New event types accepted: `rp_post, craft_item, gather_resource, complete_dungeon, escort_caravan, deliver_cargo`.

**Notification payload** (RabbitMQ `general_notifications`, consumer unchanged):
```json
{ "target_type": "user", "target_value": 7, "message": "Задание «Ремесло дороги» можно сдать у НПС «Хранитель тропы» (Перекрёсток)",
  "category": "progress", "ws_type": "quest_update",
  "ws_data": { "character_id": 12, "quest_id": 9, "kind": "ready" } }
```

### 3.8 Security
- **AuthN/Z:** new player reads (`turn-ins`, `completed`) — `visibility.require_private_access` (owner or staff); completion — JWT + ownership + activity lock (unchanged) + NPC gate/tier for NPC turn-in, checked server-side (the client never decides where a quest may be turned in). `regions/lookup` public (names only, like districts). Admin — `get_admin_user`. Internal batch — `verify_internal_token`, path under `/locations/quests/internal/` (nginx 403 in both configs, unchanged).
- **Rate limiting (DevSecOps):** add `quests/[0-9]+/complete` to the existing `npc_action_limit` location regex (20 r/m, burst 10) in `nginx.conf` **and** `nginx.prod.conf`. GET reads are cheap and paginated — no limit.
- **Input validation:** whitelisted objective types/params keys, bounded numbers (`min_chars` ≤ 20000, counts ≤ 100000, rewards ≤ 1 000 000, ≤ 10 prerequisites, ≤ 6 options × 5 items), existence checks, cycle check, `source_key` ≤ 128, batch ≤ 500, `page_size` ≤ 50. All SQL parameterised; dynamic `IN` lists via `_in_params`.
- **Leaks:** locked texts never name a faction quest; turn-in offers only for the caller's own character; history only via private access; errors Russian without internals; emitters log status codes only.
- **Notifications** only to the character's own `user_id`.

### 3.9 Anti-abuse / concurrency
| Risk | Guard |
|---|---|
| Double turn-in / two options picked in two tabs | FEAT-181 conditional `active → completed`; choice written in the same commit; second request → 404, nothing paid |
| Duplicate gold / items on retry | unchanged ledger key `quest_reward:cq:{cq_id}`; option items go through `quest_reward_grants` + inventory `operation_key` |
| Turn-in from afar for NPC-mode quests | server checks `npc_id` == resolved NPC + `npc_dialogue` gate (proves presence) + tier |
| Replayed caravan pass / dungeon callback / gather finalize | per-event `source_key` receipts (stable, timestamped) |
| Battle replay | unchanged `battle:{id}` |
| Farming `rp_post` with junk text | counts only posts that passed the normal post validation (min 300 chars, intent symbol cost, location presence); `min_chars` per objective; posts are moderated content |
| Farming crafts (craft → sell → craft) | intended gameplay cost (materials consumed); `target_count` bounded |
| Duplicate «можно сдать» pushes | `ready_notified_at` conditional UPDATE |
| Taking a chained quest by calling `/accept` directly | requirements evaluated server-side in `accept_quest` (also the dialogue `give_quest` path) |
| Chain cycles / deleting a link | cycle check on save; delete 409 + FK RESTRICT |

### 3.10 Frontend components (TypeScript, Tailwind + design-system classes, no `React.FC`, 360px+, every API error shown in Russian)
- **`AdminNpcsPage/QuestEditor.tsx`** (already Tailwind/TS): new section «Требования» — prerequisite quests via `EntityListPicker kind="quest"` (excluding itself), existing level/reputation/fame fields grouped here; section «Сдача» — radio «Из журнала» / «У НПС» + optional NPC picker («по умолчанию — квестодатель»); section «Награда на выбор» — list of options (title, gold, xp, item rows; add/remove; hint «игрок выберет один вариант; 0 или от 2 до 6 вариантов»); objective types + labels + one-line «как засчитывается» hints for the 6 new types, and a params block per type (location/region picker for kill types, `min_chars` + intent select + optional intent target for `rp_post`, profession select for `craft_item` (`GET /inventory/professions`), skill select for `gather_resource`, dungeon picker, region pickers for escort/cargo); `warnings` shown as a yellow banner in the editor and as a badge in the quest list. If the file must be split for size, extract `QuestRewardOptionsEditor.tsx` and `ObjectiveParamsEditor.tsx` (same folder).
- **`Admin/DungeonsPage/editor/pickers.tsx`** — new kinds `region` (`/locations/regions/lookup`, cached like districts) and `dungeon` (`/dungeons/admin/dungeons`, cached).
- **`pages/LocationPage/NpcQuestsModal.tsx`** — locked quests: lock icon, «Нужно: …» from `requirements` (met ones crossed/greyed), accept disabled; turn-in mode hint («Сдавать: у НПС …»); reward options preview; new block «Сдать задание» from `GET /npcs/{id}/turn-ins` with «Сдать» (ready) or «Не готово: …».
- **`pages/LocationPage/NpcDialogueModal.tsx`** — «Сдать: «Title»» buttons from `turn_ins` (like deliveries).
- **New `components/CommonComponents/QuestRewardChoiceModal.tsx`** — modal (`modal-overlay`/`modal-content`) listing options as selectable cards (gold/xp/item chips with image), confirm «Получить»; used by journal, NPC quest board and dialogue. Shared turn-in helper `components/ProfilePage/QuestsTab/turnIn.ts` (`turnInQuest({questId, characterId, npcId?, optionId?})` + Russian error mapping).
- **`ProfilePage/QuestsTab/*`** — tabs «Активные» / «Выполненные»; history list `QuestHistoryList.tsx` (new) with pagination («Показать ещё»), completion date, rewards received incl. chosen option; `QuestDetail` — NPC-mode quests show «Сдать у НПС «X» (локация Y)» with a link to the location instead of the turn-in button unless `can_turn_in_from_journal`; choice modal before completion when `reward_options` non-empty; `questModel.ts` types + labels for new objective types.
- **`hooks/useWebSocket.ts`** — `bellLink('quest_update')` → the profile quests tab (route the dev finds in `ProfilePage`); dispatch `window` event `quest-updated` so an open QuestsTab re-fetches.
- Shared types: `types/quests.ts` (new) for `TurnInOffer`, `RewardOption`, `QuestRequirement`, `CompletedQuest`.

### 3.11 Data flow
```
Event (battle | craft | gather | dungeon | escort | cargo | post)
  emitter ──(batch, per-event source_key)──> locations batch route / in-process _emit_quest_events
  → receipts (batch key, per-event keys) → matcher (params, location/region) → SQL_ADVANCE_PROGRESS → commit
  → quest_notify (after commit): ready_notified_at claim / objective done → RabbitMQ general_notifications
  → notification-service → bell + WS {type: quest_update} → frontend popup + journal refresh

NPC board: GET /npcs/{npc}/quests (requirements, locks) + GET /npcs/{npc}/turn-ins
Accept:    POST /quests/{id}/accept → faction → NPC tier → requirements (403 «Нужно: …»)
Turn-in:   POST /quests/{id}/complete {character_id, npc_id?, reward_option_id?}
           → completable → turn-in place (npc gate) → choice → collect take → completion+gold+xp+grants+snapshot (1 commit)
           → items / reputation / fame / faction / stats → complete_quest event → unlock notifications
History:   GET /quests/completed (paginated, reward_snapshot)
```

### 3.12 Test plan (QA)
locations-service (SQLite fixtures + the existing MySQL-real-session pattern where SQL semantics matter):
- Requirements: each kind met/unmet; combined `locked_reason` text; higher-level quest listed locked (not hidden); faction quest title masked; accept 403 for every unmet kind (incl. dialogue `give_quest`); taken quest stays when reputation later drops.
- Admin: prerequisites save/clear/None-unchanged; self-ref, unknown id, cycle (A→B→A, A→B→C→A) → 422; delete prerequisite → 409; options diff by id; 1 option → 422; empty option → 422; params whitelist per type; `turn_in_npc_id` invalid → 422; warnings (dead/deleted/no-location NPC, inactive prerequisite).
- Turn-in: journal mode unchanged; NPC mode from journal → 409; wrong `npc_id` → 409; without gate → 403; with gate → OK; unavailable NPC → journal fallback; `turn-ins` endpoint (ready / missing texts, other character → 403); dialogue embeds `turn_ins`.
- Choice: missing → 400; stale → 400; totals of gold (ledger amount), XP (with multiplier), grants (base + option items); `reward_snapshot`; concurrent two-option turn-in → exactly one success, one payout (real-session test, pattern of `test_quest_complete_real_session.py`); failed option item → pending grant retry without duplicates.
- Engine: every new event × objective type matrix incl. params filters (`min_chars`, intent, intent target, profession, skill, dungeon, regions), kill `location_id`/`region_id` filters (incl. missing `meta.location_id`), per-event `source_key` dedup (same key twice in one batch and across batches) + batch key + `skipped`, increments (craft qty, gather qty).
- Notifications: objective done message; ready exactly once (two batches) incl. NPC-mode text; unlock on first completion only; publisher mocked; NPC characters skipped; `ready_notified_at` reset on admin objective edit.
- History: pagination, ordering, snapshot vs legacy NULL, other character → 403.
- Migration `065`: upgrade on an empty and on a half-applied schema (idempotent checks), downgrade.
- Security: SQL-injection-like strings in params/titles stored verbatim, unauthenticated / foreign character requests rejected.
Other services:
- battle-service: events carry `meta.location_id` (`test_cumulative_stats.py` pattern).
- inventory-service: craft + refine emit one batch after commit with item/qty/profession; failed craft emits nothing; HTTP failure does not break the craft.
- dungeon-service: boss chest emits one batch with one event per member and stable per-event keys; treasure chest emits nothing.
- character-service: `reward_one` (normal + contraband) queues `escort_caravan` with key; `charge_freight` owner branch queues `deliver_cargo`; rollback drops queued events; existing `location_events` tests still pass (dispatch recorder).

### 3.13 Open questions (non-blocking; recommended defaults used in the design)
1. Prerequisites — all-of («нужны все указанные квесты»). Any-of chains come with stage-B conditions. **Default: all-of.**
2. Higher-level quests — shown locked at any level difference (user decision «с замком»). **Default: show all.**
3. Turn-in NPC dead/deleted — players turn in from the journal instead (no stuck quests) + admin warning. **Default: fallback to journal.**
4. Quest notifications use the existing «Прогресс» notification category (players can mute it) rather than a new «Задания» category. **Default: reuse «Прогресс».**
5. Refining (переработка) counts for «Скрафтить предмет». **Default: yes.**
6. Smuggling escorts (контрабанда) count for «Сопроводить караван». **Default: yes.**
7. «Довезти груз» = a player captain delivering caravan cargo on his own ship (FEAT-217); escorts of land/sea caravans = «Сопроводить караван». **Default: two separate objective types.**
8. Reward options give gold / XP / items only (no reputation/fame variants). **Default: yes.**

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Parallel-work rule for locations-service: tasks #1–#3 touch the same `crud.py` / `main.py` / `schemas.py`. #2 and #3 may run in parallel **after #1**, each in its own sections (#2: player quest routes & `quest_requirements.py`; #3: engine/batch/post hooks/gathering/`quest_notify.py`); use Edit only — never Write — on shared files, re-read before editing. All developers: **no git commit / push / stash / reset / checkout**; run `python -m py_compile` (backend) / `npx tsc --noEmit` + `npm run build` (frontend) inside Docker (no node on host).

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | locations-service foundation: migration `065_quest_mechanics_a` (idempotent, §3.6), models, all schema changes of §3.7 (admin + objective params + reward options + internal `source_key`), admin CRUD: prerequisites (validation, cycle check, delete 409), turn-in mode/NPC validation, reward options diff-by-id, objective params validation + existence checks (`validate_quest_objective_targets`), params change resets progress in `_sync_quest_objectives`, admin `warnings`, `GET /regions/lookup` | Backend Developer | DONE | `locations-service/app/alembic/versions/065_quest_mechanics_a.py`, `app/models.py`, `app/schemas.py`, `app/crud.py` (admin quest section), `app/main.py` (admin quest routes, regions lookup) | — | `alembic upgrade head` OK on local MySQL twice (idempotent) and `downgrade -1` OK; admin GET/POST/PUT round-trips new fields; 422/409 cases of §3.1–3.4 return Russian texts; py_compile OK |
| 2 | locations-service player side: `quest_requirements.py` evaluator (§3.1, reusable), NPC list locks (remove level filter, `requirements`, texts), accept 403 «Нужно: …»; turn-in resolution + `/complete` extension (npc_id, reward_option_id, gate, choice, totals, `reward_snapshot`, `chosen_option`), `GET /npcs/{id}/turn-ins`, `turn_ins` in dialogue GET, journal fields (§3.2), `GET /quests/completed` history; update `docs/services/locations-service.md` (quest section) | Backend Developer | DONE | `app/quest_requirements.py` (new), `app/crud.py` (player quest section), `app/main.py` (NPC quests, accept, complete, dialogue GET, new routes), `app/schemas.py`, `docs/services/locations-service.md` | #1 | All §3.1–3.3 + §3.5 history contracts behave as specified via curl locally; existing completion behaviour for journal quests unchanged; py_compile OK |
| 3 | locations-service engine + notifications: new event types and params-aware matcher incl. kill `location_id`/`region_id` filters (§3.4), per-event `source_key` + `skipped`, `_emit_quest_events` replacing the 4 post-route tasks (+ `rp_post` with intents/chars) in `create_new_post` and `move_and_post`, `gather_resource` emit in `finalize_due_sessions`, transitions collector + `quest_notify.py` (objective done / ready with `ready_notified_at` / unlock after turn-in) + publisher `category`/`ws_type`/`ws_data` params; `ready_notified_at` reset on admin objective edit | Backend Developer | DONE | `app/crud.py` (engine section, gathering finalize), `app/main.py` (batch route, post routes, deliver route, admin custom tick hook), `app/quest_notify.py` (new), `app/rabbitmq_publisher.py`, `app/schemas.py` | #1 | Batch route accepts all new events; duplicate per-event keys skipped; a post with intent progresses `rp_post`; a finished gather progresses `gather_resource`; notifications published once per transition (verified with RabbitMQ/bell locally); py_compile OK |
| 4 | Emitters in battle / inventory / dungeon services (§3.4): battle-service adds `meta.location_id`; inventory-service `craft_item` batch after commit for craft + refining (BackgroundTasks, sync httpx, internal token, status-only logging); dungeon-service `complete_dungeon` batch for all members after the boss-chest commit with per-event keys | Backend Developer | DONE | `battle-service/app/main.py`, `inventory-service/app/main.py` (craft + refine routes; small helper module if cleaner), `dungeon-service/app/gameplay.py`, `dungeon-service/app/http_clients.py` | — (contract in §3.7; end-to-end needs #3) | Payloads match §3.4 exactly; failures never break craft / chest / battle end; py_compile OK |
| 5 | character-service emitters: `location_events.note_quest_event` + shared after-commit dispatch (arrivals + queued events, rollback clears); `escort_caravan` from `caravan_escort_crud.reward_one` (both branches), `deliver_cargo` from `sea_cargo.charge_freight` owner branch, stable keys (§3.4) | Backend Developer | DONE | `character-service/app/location_events.py`, `app/caravan_escort_crud.py`, `app/sea_cargo.py` | — (end-to-end needs #3) | Existing location_events tests green; events queued only after commit with the specified keys; py_compile OK |
| 6 | nginx: add `quests/[0-9]+/complete` to the `npc_action_limit` location regex in both configs | DevSecOps | DONE | `docker/api-gateway/nginx.conf`, `docker/api-gateway/nginx.prod.conf` | — | `nginx -t` OK in the gateway container; 21+ rapid POSTs to `/locations/quests/1/complete` get 503/429 from nginx |
| 7 | Admin frontend: QuestEditor sections «Требования» / «Сдача» / «Награда на выбор», 6 new objective types with params editors and hints, `warnings` banner + list badge; pickers `region` and `dungeon` kinds (§3.10) | Frontend Developer | DONE | `components/AdminNpcsPage/QuestEditor.tsx` (+ optional `QuestRewardOptionsEditor.tsx`, `ObjectiveParamsEditor.tsx`), `components/Admin/DungeonsPage/editor/pickers.tsx`, `types/quests.ts` (new) | #1 | Admin can create/edit a quest using every new field; 422 messages shown; 360px usable; `npx tsc --noEmit` + `npm run build` OK |
| 8 | Player frontend: NPC board locks + «Сдать задание» block, dialogue `turn_ins`, `QuestRewardChoiceModal`, shared `turnIn.ts`, journal tabs «Активные/Выполненные» with paginated history, NPC-mode hints in QuestDetail, labels for new objective types, WS `quest_update` (bell link + journal refresh) (§3.10) | Frontend Developer | DONE | `pages/LocationPage/NpcQuestsModal.tsx`, `NpcDialogueModal.tsx`, `NpcProfileModal.tsx` (wiring only if needed), `CommonComponents/QuestRewardChoiceModal.tsx` (new), `ProfilePage/QuestsTab/{QuestsTab,QuestDetail,questModel,turnIn,QuestHistoryList}.ts(x)`, `hooks/useWebSocket.ts`, `types/quests.ts` | #2, #3, #7 (shared types) | Locked quests show «Нужно: …»; NPC turn-in + choice works from board and dialogue; history paginates; quest notifications pop up and refresh the journal; all errors visible; 360px; tsc + build OK |
| 9 | QA — locations-service tests per §3.12 (requirements, admin validation, turn-in, choice incl. concurrent real-session test, engine matrix + keys, notifications, history, migration, security); update old assertions of level/reputation/fame gate texts | QA Test | DONE | `services/locations-service/app/tests/test_quest_requirements.py`, `test_quest_turn_in.py`, `test_quest_reward_choice.py`, `test_quest_new_objectives.py`, `test_quest_notify.py`, `test_quest_history.py` (+ fixes in existing gate tests) | #1, #2, #3 | `pytest` green in the locations-service container; new code paths covered |
| 10 | QA — emitter tests in battle-service, inventory-service, dungeon-service, character-service per §3.12 | QA Test | DONE | `battle-service/app/tests/test_cumulative_stats.py` (extend), `inventory-service/app/tests/test_quest_craft_events.py`, `dungeon-service/app/tests/test_quest_dungeon_events.py`, `character-service/app/tests/test_quest_caravan_events.py` | #4, #5 | `pytest` green in each container |
| 11 | Demo quest chain (local only, via the admin API, Russian, uses the §3.13 defaults): chain «Тропа Скитальца» — see «Demo chain» below; record created ids + a short how-to-verify in §6 log | Backend Developer | DONE | none in the repo (API calls only; a throwaway script may live in the scratchpad) | #1, #2, #3 | All 4 quests exist and load in the admin editor without warnings; quest 4 shows locked for the test character; quest 2 is turned in at NPC B with a choice; history shows all completed ones |
| 12 | Review: code + contracts (Pydantic ↔ TS), security checklist, re-run py_compile / pytest (all touched services) / tsc / build, **live verification** in Chrome on localhost with the demo chain: lock display, accept refused while locked, objective progress via real actions (post with intent, craft, gather, dungeon or an internal batch call from inside the docker network for escort/cargo), notifications in the bell, NPC turn-in in dialogue with choice, journal NPC-mode hint, history tab, zero console errors, 360px check | Reviewer | DONE (PASS) | all | #1–#11 | Checklist passed, live verification documented in §5 |

### Demo chain «Тропа Скитальца» (task #11)
Pick two existing local NPCs in neighbouring locations (A = quest giver, B = second NPC) and a local dungeon (memory: dungeon 2 is the test dungeon) and a profession recipe the test character can craft. Setting: player characters are «Скитальцы» — members of the Wanderers organisation; texts in Russian, short.
1. **«Знак Скитальца»** (A, journal turn-in) — objectives: `rp_post` in A's location, intent `npc_dialogue` with A, `min_chars` 500 («Принести клятву Скитальцев перед наставником»); `kill_mob_any` ×2 with `region_id` = A's region («Очистить дорогу от тварей края»). Reward: 50 марок, 100 опыта.
2. **«Ремесло дороги»** (A; requires #1, `min_level` 2; turn-in **at NPC B**) — `craft_item` any ×1 («Изготовить что-нибудь полезное в пути»), `gather_resource` `herbalism` ×3 («Собрать травы для походной аптечки»). Reward choice (3 options): «Кошель марок» 120 марок / «Опыт странствий» 200 опыта / «Снаряжение» one existing item.
3. **«Испытание глубин»** (B; requires #2; turn-in at A) — `complete_dungeon` (test dungeon) ×1, `kill_mob` of one mob template with `location_id` = the dungeon's location (or skip the filter if dungeon battles carry no location — note it). Reward: 150 марок.
4. **«Караванная клятва»** (A; requires #2 **and** `min_fame_tier` one step above the test character's tier — the visible lock) — `escort_caravan` ×1 («Сопроводить караван Скитальцев»). Reward choice: 2 options. To finish it in review, raise the test character's fame locally (admin) after checking the lock.
Verification of escort/cargo live is done by an internal batch call from inside the docker network (`X-Internal-Token`) if no caravan departs during review.

#### Demo chain — as created locally (2026-12-14, LOCAL DB only)

Script (idempotent, matches quests by title, keeps objective/option ids on re-run): scratchpad `demo_chain_219.py` (session-specific; `python demo_chain_219.py [--dry-run]`, admin creds from env `CHALDEA_ADMIN_LOGIN` / `CHALDEA_ADMIN_PASSWORD`, defaults = local dev admin; hard-wired to `http://localhost`). All 4 quests load in the admin with `warnings: []`.

World used: NPC **A = Петя (33)**, Холм Эха (loc 197, district 14 «Шаэридский Лес», region 9 «Мэттанхейм»); NPC **B = Дастин Дурлэ (63)**, Лагерь Теней (loc 453; path 197 → 196 → 451 → 453). Neither has a dialogue tree, so NPC turn-ins go through the NPC quest board block «Сдать задание» (`GET /npcs/{id}/turn-ins`); the gate is an `npc_dialogue` intent post with that NPC. Test characters: Аэлис 761 (lvl 3, fame 10, mining), Ашари 763 (lvl 30, fame 5, Кузнец rank 1, mining), Годрик 764 (lvl 1 — sees quest 2 locked by level).

Deviations from the spec above (local reality): no herb nodes near 197 → `gather_resource` uses **mining** on «Токсичная жила» (node 1 at 197, item 13 «Эссенция огня», 5 per gather); the only blacksmith recipe needed an item nobody has → a helper recipe **id 5 «Походный точильный камень Скитальца»** (Кузнец rank 1, `auto_learn_rank 1`, 2× Эссенция огня → 1× Обычный точильный камень) was created via `POST /inventory/admin/recipes`, so quest 2's gather feeds its craft; quest 4 requires **#2 and #3** (all-of) and quest 3 gives `fame_reward 50`, so the fame lock lifts naturally after quest 3 and the «Доступно новое задание» unlock push fires (no admin fame edit needed); a classic `visit_location` objective was added to quest 1.

| # | Quest (id) | Giver | Requirements | Turn-in | Objectives (id: type) | Reward |
|---|---|---|---|---|---|---|
| 1 | «Знак Скитальца» (990017) | Петя 33 | — | journal | 990032 `rp_post` loc 197, intent `npc_dialogue` → 33, `min_chars 500`; 990033 `kill_mob_any` ×2 `region_id 9`; 990034 `visit_location` 453 (classic) | 50 марок, 100 опыта, rep 10, fame 5 |
| 2 | «Ремесло дороги» (990018) | Петя 33 | quest 990017, `min_level 2` | **at NPC B** Дастин 63 | 990035 `gather_resource` item 13 ×3 `skill_slug mining`; 990036 `craft_item` any ×1 | 50 опыта, rep 10, fame 5 + **choice**: 9 «Кошель марок» 120 / 10 «Опыт странствий» 200 опыта / 11 «Снаряжение Скитальца» Броня Скитальца (39) ×1 |
| 3 | «Испытание глубин» (990019) | Дастин 63 | quest 990018 | **at NPC A** Петя 33 | 990037 `complete_dungeon` dungeon 2 ×1; 990038 `kill_mob` Бакэзори (49) ×2 `location_id 197` | 150 марок, 150 опыта, rep 15, **fame 50** |
| 4 | «Караванная клятва» (990020) | Петя 33 | quests 990018 + 990019, `min_fame_tier familiar` («Знакомое имя», 50) | journal | 990039 `escort_caravan` ×1 | 100 опыта, rep 20, fame 10 + **choice**: 12 «Плата караванщиков» 300 / 13 «Зелья в дорогу» Зелье здоровья (малое) ×5 |

Verified right after creation: board of Петя for 761 — #1 open, #2 «Нужно: задание «Знак Скитальца»», #4 «Нужно: задание «Ремесло дороги»; задание «Испытание глубин»; слава: Знакомое имя»; for 764 #2 also «уровень 2»; board of Дастин — #3 «Нужно: задание «Ремесло дороги»»; `POST /quests/990018/accept` (761) and `/990020/accept` (763) → 403 with those texts; recipe 5 auto-learned by 763. No quest was accepted (clean state for review).

How to walk it locally (best with **Ашари 763**: Кузнец + damage 1000; 761 must first choose Кузнец via `POST /inventory/professions/761/choose` to do the craft):
1. **#1** — at Холм Эха accept from Петя; write a post ≥ 500 chars with intent «Диалог с НПС» → Петя (`rp_post`); win 2 fights vs any mobs at 197 (Дикий Волк / Бакэзори / Иттан-момэн — region 9 filter); move 197 → 196 → 451 → 453 (`visit_location`); turn in from the journal.
2. **#2** — back at 197 accept; start mining on «Токсичная жила» (one finished gather = 5 units ≥ 3); craft «Походный точильный камень Скитальца» (2 essences); go to 453, intent post «Диалог с НПС» → Дастин, open his quests → «Сдать задание» → pick one of 3 rewards. Turning in from the journal must answer 409.
3. **#3** — accept from Дастин; run dungeon 2 to the boss chest (restart recipe in memory note `reference_dungeon_test_run`; dungeon battles carry `location_id 197`, so the Бакэзори in rooms 19/29/32 count for 990038, as do the ones on the hill); go to 197, intent post → Петя, «Сдать задание» at Петя. After the turn-in fame ≥ 50 and the bell shows «Доступно новое задание «Караванная клятва»».
4. **#4** — accept from Петя; hire as a guard of a departing caravan (8 `in_transit` locally; the escort pays out on arrival) — or, to skip waiting, send the event from inside the docker network:
   `docker exec locations-service python -c "import os,httpx;print(httpx.post('http://localhost:8006/locations/quests/internal/auto-progress/batch',headers={'X-Internal-Token':os.environ['INTERNAL_SERVICE_TOKEN']},json={'events':[{'event_type':'escort_caravan','character_id':763,'meta':{'from_region_id':9,'to_region_id':10,'contraband':False}}]}).json())"`
   then turn in from the journal with a reward choice. «Выполненные» shows all four with the chosen options.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS (three small defects fixed by the reviewer, see table)

#### Checks
- [x] Types match (Pydantic ↔ TS): `RewardOptionRead`/`RewardOption`, `TurnInOffer`, `QuestRequirementRead`, `CompletedQuestPage`/`CompletedQuestRewards`, `ActiveQuestRead` turn-in fields ↔ `QuestTurnInPlace`, `QuestCompleteRequest` (`npc_id`, `reward_option_id`) ↔ `turnIn.ts`, admin `QuestCreate/QuestUpdate/QuestRead` (`prerequisite_quest_ids`, `turn_in_mode`, `turn_in_npc_id`, `reward_options` with `id` diff, objective `params`, `warnings`) ↔ `QuestEditor.tsx` payload/reader. Admin save keeps option ids (live: 9/10/11 unchanged after a no-op save).
- [x] API contracts consistent BE ↔ FE ↔ tests; deviations from §4 demo notes (mining instead of herbalism, helper recipe 5, quest 4 = #2 + #3 + fame) are data-only.
- [x] `quest_update` WS: `ws_type=quest_update`, `category=progress`, `ws_data {character_id, quest_id, kind}` ↔ `useWebSocket.ts` (bell link `/profile?tab=quests` + `quest-updated` window event) — live pushes received.
- [x] Cross-service: battle (`meta.location_id`, key `battle:{id}` unchanged), inventory (`craft_item` after commit, craft + refine, no key), dungeon (`complete_dungeon` per member, key `dungeon:{session}:{created_at}:{char}` built before / sent after the boss-chest commit), character (`escort_caravan` key `escort:{id}:{joined_at}`, `deliver_cargo` key `cargo:{id}:{created_at}` via the after-commit hook) → `POST /locations/quests/internal/auto-progress/batch`; `source_key` ≤ 128, batch ≤ 500; all emitters best effort, status-only logging. Old callers compatible (new fields optional). **Deploy order:** one commit, no ordering hazard — locations accepts the new fields/events; emitters sending to an old locations would get 422 only for unknown event types and just log it.
- [x] Migration `065_quest_mechanics_a` on a throwaway copy of the local DB: `downgrade 064` → `upgrade head` → `upgrade head` (no-op) → `downgrade -1` → `upgrade head`, all OK; FKs (`fk_qp_required` RESTRICT, `fk_qp_quest` CASCADE) and `ix_cq_char_status_done` present. Head pins (`test_customs_posts.py`, `test_pirate_havens.py`, parity test) = `065_quest_mechanics_a`. Live DB stays at head.
- [x] No stubs / TODO.
- [x] `python -m py_compile` — all changed/new .py files OK.
- [x] `npx tsc --noEmit` (frontend container) — 0 errors (also after the reviewer fix).
- [x] `npm run build` (frontend container, separate outDir) — OK (only the usual chunk-size warning).
- [x] `docker compose config` (dev, dev+prod) — OK.
- [x] `pytest` — locations 4046 passed / 8 skipped (0 xfail after the fix below, `--asyncio-mode=auto`); inventory 2620 / 1 skipped; battle 2438 / 10 skipped; dungeon 935 collected, exit 0 (934 passed / 1 skipped; this suite prints no summary line); character 11485 / 2 skipped (18 min); battle-pass 182; user 810 / 5 skipped.
- [x] Security: new player reads `turn-ins`, `completed` use `require_private_access`; `/complete` = JWT + ownership + activity lock + server-side turn-in place check (409) + `npc_dialogue` gate (403) + choice validation (400), all **before** the collect take; `regions/lookup` public names only; internal batch under `/internal/` + `X-Internal-Token`; nginx `npc_action_limit` regex covers `quests/[0-9]+/complete` in **both** `nginx.conf` and `nginx.prod.conf` (live gateway config contains it); double reward — conditional `active→completed` claim, one ledger key, grants exactly-once (live: repeated turn-in → 404, nothing paid; concurrent two-option turn-in covered by the real-session test); parameterised SQL, `_in_params` for IN lists; Russian errors; emitters log status/exception type only.
- [x] Frontend rules: all new/changed files `.tsx/.ts`, Tailwind + design-system classes (`modal-*` via `ModalShell`, `rounded-card`, `gold`, `site-*` tokens), no `React.FC`, no SCSS, every request has a visible Russian error (toast / `ErrorState`); 360px: NPC board, reward-choice modal and «Выполненные» checked in a 360px frame — no horizontal overflow (`scrollWidth 341 = clientWidth`).
- [x] User-facing strings in Russian.

#### Issues Found
| # | File:line | Description | Severity | Assigned To | Status |
|---|-----------|-------------|----------|-------------|--------|
| 1 | `services/locations-service/app/crud.py` (`quest_requirement_results`) | Prerequisite titles were read once per quest of an NPC list (QA strict-xfail finding, §3.1 «one read per kind»). Fixed: one `ctx.quest_infos(all prerequisite ids)` before the loop; xfail removed from `tests/test_quest_requirements.py::TestEvaluatorCaching::test_prerequisite_titles_read_once_for_a_whole_list` (now passes). | LOW | Reviewer | FIXED |
| 2 | `services/frontend/app-chaldea/src/components/CommonComponents/Header/NotificationBell.tsx:18,200` | Every bell entry with a link was labelled «Открыть бой» (pre-existing), which FEAT-219 made visibly wrong for quest pushes (`/profile?tab=quests`). Fixed: `bellLinkLabel(link)` — «Открыть бой» for `/battle…` links, «Открыть журнал» for the quest journal, «Открыть» otherwise. Logic-only, no style change. | LOW | Reviewer | FIXED |
| 3 | `services/character-service/app/caravan_escort_crud.py:938` | `regions =[...]` — whitespace lost in the FEAT-219 edit. | Cosmetic | Reviewer | FIXED |

Notes (non-blocking):
- `turn_ins` inside `GET /npcs/{id}/dialogue` / `NpcDialogueModal` buttons were not exercised live — neither demo NPC has a dialogue tree (turn-ins went through the board block «Сдать задание», which is the designed path for tree-less NPCs). Covered by `test_quest_turn_in.py`.
- During the run character-service logged `POST /characters/internal/evaluate-titles` 500 for non-existent characters 1/2, called by character-attributes-service — an artifact of running other services' test suites inside the live containers, not of the feature (all live-flow requests were 2xx/expected 4xx).

#### Live Verification Results (Chrome, localhost, admin user → Ашари 763)
- Admin `/admin/npcs?npc=33&tab=quests`: «Ремесло дороги» and «Знак Скитальца» open in QuestEditor with «Требования для взятия» (prerequisite chip), «Сдача задания» (у НПС → Дастин Дурлэ #63), «Награда на выбор» (3/6 options incl. item), objective params (rp_post: location, min length, intent «Диалог с НПС», target Петя; kill «Только в регионе» Мэттанхейм; gather «Горное дело»; craft profession select). No-op save → 200, ids and params unchanged, `warnings: []` for all 4 quests.
- Board of Петя: quest 2 «Нужно: ✓уровень 2 (crossed) ✗задание «Знак Скитальца»» + «Пока нельзя взять»; quest 4 three red lines; `POST /quests/990018/accept` → 403 «Нужно: задание «Знак Скитальца»».
- Quest 1 accepted in the UI; real actions: intent post «Диалог с НПС» → Петя (`rp_post` 1/1); two real PvE fights vs Дикий Волк at 197 through the battle UI (`kill_mob_any` region 9 → 2/2); `move_and_post` 197→196→451→453 (`visit_location` 1/1). Bell rows: «Цель выполнена: …» ×2, «Задание «Знак Скитальца» можно сдать» (exactly once). Turned in from the journal → toast + live WS popup «Доступно новое задание «Ремесло дороги» — Петя (Холм Эха)».
- Quest 2: accepted on the board; real mining on «Токсичная жила» (session `complete_at` fast-forwarded in the local DB to skip the 10-min wait; the normal lazy finalize then ran) → `gather_resource` 3/3; real craft of recipe 5 via `/inventory/crafting/763/craft` → `craft_item` 1/1. Journal shows «Сдать у НПС «Дастин Дурлэ» (Лагерь Теней)» + «Перейти в локацию» and the 3 options, no turn-in button; journal `POST /complete` → 409 «Сдать задание можно только у НПС «Дастин Дурлэ» (Лагерь Теней)», with `npc_id` but no gate → 403. At 453 after an intent post: board block «Сдать задание» → «Сдать» → choice modal → «Кошель марок» → toast «… Выбрано: «Кошель марок»», balance 29 576 → 29 696, board refreshed and unlock push for «Испытание глубин»; repeated turn-in → 404.
- Quest 3: accepted (in a 360px frame); dungeon completion + Бакэзори kills sent through the **internal batch route** from inside the docker network (no surface Бакэзори, full dungeon run too long): kills at loc 453 / without location → `updated 0` (filter works), `complete_dungeon` twice with the same key → `skipped 1`, replay → `skipped 2`. Turned in at Петя on the board (no options) → fame tier «Знакомое имя» push + «Доступно новое задание «Караванная клятва»».
- Quest 4: accepted; `escort_caravan` via internal batch; turned in from the journal in a 360px frame, option «Зелья в дорогу» (item grant delivered, no pending grants).
- «Выполненные»: 4 entries newest first with dates, rewards really received and «Выбрана награда: «…»».
- Console errors: NONE. Network: all `/locations/*` 2xx except the intended 400/403/404/409 probes; gateway/locations/inventory/battle/notification logs: no 5xx.
- **State left:** demo chain intact (990017–990020, options 9–13); Ашари 763 reset — her 4 `character_quests` rows deleted (progress/grants cascade), fame back to 5, review receipts removed, she stands at Холм Эха (197); board of Петя again shows #1 open, #2 / #4 locked. Gold/XP/items/reputation she earned during the run were left (local only).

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
[LOG] 2026-12-13 — PM: фича создана; пользователь утвердил механики 1–9 и порядок этапов A/B/C; этап A — цепочки/требования, сдача у НПС, выбор награды, новые цели, уведомления/история; запускаю архитектора (анализ — из FEAT-218)
[LOG] 2026-12-13 — Architect: проведён анализ текущего кода (после 0091a82) и спроектирован этап A: требования/цепочки, сдача у НПС, выбор награды, 6 новых типов целей + фильтр места для убийств, уведомления и история; миграция locations 065_quest_mechanics_a; 12 задач (5 backend, 1 DevSecOps, 2 frontend, 2 QA, демо-цепочка, ревью); 8 открытых вопросов с ответами по умолчанию в §3.13
[LOG] 2026-12-13 — Backend Dev: задача #1 завершена — миграция locations 065_quest_mechanics_a (идемпотентная; upgrade → downgrade -1 → upgrade и повторный прогон поверх применённой схемы на локальном MySQL прошли), модели (turn_in_mode/turn_in_npc_id, params, reward_option_id/reward_snapshot/ready_notified_at, quest_prerequisites, quest_reward_options), схемы §3.7 (админка, params целей, варианты награды, source_key/skipped во внутреннем контракте), админ-CRUD: цепочки с проверкой цикла и 409 при удалении звена, сдача у НПС с проверкой, варианты награды диффом по id, проверка params и существования локаций/регионов/подземелий/предметов/профессий, сброс прогресса при смене params, warnings в админке, GET /regions/lookup; пины head в тестах обновлены, фикстуры старых тестов квестов (factions / reputation / rework_qa) дополнены новыми таблицами и заглушками; py_compile OK, полный набор locations-service — 3757 passed, 8 skipped; админ-API проверено вживую (create/get/put/delete, все 422/409); документация обновлена
[LOG] 2026-12-13 — Backend Dev: задача #4 завершена — battle-service кладёт место боя в meta.location_id всех событий убийств (бой без локации — payload прежний); inventory-service: новый модуль quest_events.py, craft_item после коммита крафта и переработки (BackgroundTasks, sync httpx 5 с, internal-токен, ошибки — WARNING, крафт не ломается; в тестах отправка заглушена autouse-фикстурой); dungeon-service: complete_dungeon на каждого участника после коммита сундука босса с ключами dungeon:{сессия}:{created_at}:{персонаж}, сокровищница ничего не шлёт; тесты: TestBattleLocationMeta, test_quest_craft_events.py (10), test_quest_dungeon_events.py (7); полные прогоны battle 2431 passed, inventory 2604 passed, dungeon 924 passed; доки трёх сервисов обновлены
[LOG] 2026-12-13 — Backend Dev: задача #5 завершена — character-service шлёт события квестов после коммита: `location_events.note_quest_event` (общий батч с прибытиями, откат выбрасывает), `escort_caravan` из `reward_one` (обычная охрана и контрабанда, ключ `escort:{id}:{joined_at}`), `deliver_cargo` капитану своего корабля при выгрузке (`charge_freight`, ключ `cargo:{id}:{created_at}`, регион = регион порта высадки); 8 новых тестов, подмножества караваны/охрана/море/свои корабли 679 passed, полный прогон 11467 passed, 2 skipped
[LOG] 2026-12-13 — DevSecOps: задача #6 завершена — `quests/[0-9]+/complete` добавлен в лимит `npc_action_limit` в nginx.conf и nginx.prod.conf; dev: nginx -t OK + reload, 25 быстрых POST → 11×401, 14×429; prod-конфиг: nginx -t OK во временном контейнере
[LOG] 2026-12-13 — Backend Dev: задача #2 завершена — новый модуль quest_requirements.py (переиспользуемый вычислитель требований: уровень, предыдущие квесты «нужны все», репутация в крае квестодателя, слава; ленивый кэш на персонажа; квест фракции в тексте — «предыдущее задание»); список квестов НПС показывает квесты выше уровня с замком, `requirements` + «Нужно: …», место сдачи и варианты награды; взятие (и give_quest в диалоге) — 403 «Нужно: …» (уровень был 400; ступень НПС — прежний текст); сдача у НПС (`npc_id`, 409 не там / 403 без поста-намерения, проверка до изъятия предметов; мёртвый/удалённый/не стоящий НПС → сдача из журнала), выбор награды (400 без выбора / устаревший id; золото, опыт и предметы варианта в том же коммите и с тем же ключом леджера; reward_snapshot; chosen_option), GET /npcs/{id}/turn-ins, turn_ins в диалоге, поля сдачи в журнале, история GET /quests/completed; старые тесты обновлены (тексты гейтов, фикстуры без новых таблиц, _FakeQuest); полный набор locations-service зелёный; живая проверка на локальном MySQL пройдена (замки, 403, 409, 403 без гейта, 400 выбор, сдача с вариантом, повтор 404, история с пагинацией); документация обновлена
[LOG] 2026-12-13 — Frontend Dev: задача #7 завершена — редактор квестов: блок «Требования для взятия» (мин. уровень, ступень репутации в крае, ступень славы, предыдущие квесты через поиск с исключением самого квеста, до 10), блок «Сдача задания» (из журнала / только у НПС + необязательный выбор НПС, по умолчанию квестодатель; для журнала НПС сбрасывается), «Награда на выбор» (0 или 2–6 вариантов: название, деньги, опыт, до 5 предметов; новый файл QuestRewardOptionsEditor.tsx), 6 новых типов задач с подсказками и параметрами (ObjectiveParamsEditor.tsx: фильтр локации/региона для убийств, мин. длина поста + намерение + цель намерения, профессия крафта, профессия добычи, регионы для каравана/груза), выбор подземелья и региона (новые виды region/dungeon в pickers.tsx), предупреждения сервера — жёлтая плашка в редакторе, значок в списке и всплывающее сообщение после сохранения; ошибки 422 (списком и строкой) и 409 при удалении звена цепочки показываются по-русски с указанием задачи/варианта; общие типы в types/quests.ts; tsc --noEmit и npm run build в контейнере frontend — OK
[LOG] 2026-12-13 — Backend Dev: задача #3 завершена — движок квестов понимает 6 новых событий (rp_post, craft_item, gather_resource, complete_dungeon, escort_caravan, deliver_cargo) и params целей, включая фильтр локации/региона у убийств (регион по meta.location_id, кэш на пачку; без локации фильтрованная цель не засчитывается); ключи отдельных событий в пачке (INSERT IGNORE в quest_event_receipts, повтор → skipped); посты в create_new_post / move_and_post — одна пачка _emit_quest_events (счётчики + rp_post с намерениями и длиной); добыча шлёт gather_resource после коммита finalize_due_sessions (ключ gather:{сессия}:{started_at}); новый модуль quest_notify.py — «Цель выполнена», «Задание можно сдать» ровно один раз через ready_notified_at (с НПС и локацией в режиме сдачи у НПС), «Доступно новое задание» после первой сдачи (через quest_requirements + гейт фракции); источники: пачка, посты, talk_to/complete_quest, сдача deliver, отметка «Особое»; publisher получил category/ws_type/ws_data (progress / quest_update); правка целей в админке сбрасывает ready_notified_at. Тесты: новый test_quest_new_objectives.py (38), в conftest автозаглушка уведомлений и _emit_quest_events (маркеры real_quest_notify / real_quest_emit), 5 старых проверок обновлены под skipped/новые поля. py_compile OK; полный прогон 3721 passed, 74 failed — все падения в зоне задачи #2, которая идёт параллельно (тексты «Нужно: …», _FakeQuest без turn_in_mode, фикстуры без quest_reward_options/quest_prerequisites). Вживую на локальном MySQL: временный квест у персонажа 763 со всеми 7 типами целей, 3 пачки через внутренний маршрут → {updated 5, skipped 1}, {updated 5, skipped 1}, повтор {updated 0, skipped 3}, все цели засчитаны верно; в колокольчик user 4 пришло «Цели выполнены: …» и ровно одно «Задание «SMOKE-219» можно сдать» (category progress); временные данные удалены. Доки locations-service обновлены
[LOG] 2026-12-14 — Frontend Dev: задача #8 завершена — доска заданий НПС: закрытые квесты с замком и списком «Нужно:» (выполненные пункты серые и зачёркнуты, невыполненные красные; кнопка «Пока нельзя взять», причины фракции/репутации показываются как раньше), подсказка «Сдавать: у НПС …», превью наград на выбор, новый блок «Сдать задание» из GET /npcs/{id}/turn-ins («Сдать» или «Не готово: …»); в диалоге — кнопки «Сдать: «…»» из turn_ins; общий хук useQuestTurnIn + turnIn.ts (одна точка сдачи, npc_id и reward_option_id, все 400/403/404/409 показываются текстом сервера, после ошибки список перезагружается) и окно выбора награды QuestRewardChoiceModal (обязательная награда + карточки вариантов, «Получить»); журнал: вкладки «Активные/Выполненные», история с пагинацией «Показать ещё» и полученными наградами (включая выбранный вариант), для квестов со сдачей у НПС кнопка «Сдать» скрыта и показано «Сдать у НПС «X» (локация)» со ссылкой, подсказки для 6 новых типов целей, варианты награды в деталях; кнопка «Задания» у НПС появляется и когда ему только сдают квесты; WebSocket quest_update — ссылка колокольчика /profile?tab=quests (профиль теперь понимает ?tab=) + событие quest-updated, по которому открытый журнал перечитывается. tsc --noEmit и npm run build в контейнере frontend — OK; на локалке открыт профиль ?tab=quests и вкладка «Выполненные» без ошибок в консоли, контракты /npcs/33/quests и /turn-ins проверены на демо-цепочке, все изменённые модули грузятся в Vite
[LOG] 2026-12-14 — Backend Dev: задача #11 завершена — на локалке через админ-API создана демо-цепочка «Тропа Скитальца»: 990017 «Знак Скитальца» (Петя 33, сдача из журнала: rp_post с намерением «Диалог с НПС» ≥500 знаков, kill_mob_any ×2 в регионе 9, классический visit_location в Лагерь Теней), 990018 «Ремесло дороги» (после №1 и уровень 2, сдача у Дастина Дурлэ 63: gather_resource горное дело ×3, craft_item; выбор из 3 наград), 990019 «Испытание глубин» (Дастин, после №2, сдача у Пети: complete_dungeon подземелье 2, kill_mob Бакэзори ×2 с фильтром локации 197; слава +50), 990020 «Караванная клятва» (Петя, после №2 и №3 + слава «Знакомое имя», escort_caravan; выбор из 2 наград); вспомогательный рецепт кузнеца id 5 (2 Эссенции огня → точильный камень, автоизучение), т.к. трав у 197 нет и единственный рецепт требовал недоступный предмет. Все квесты без warnings; замки и 403 «Нужно: …» проверены вживую (761 и 764), квесты не брались. Скрипт идемпотентный (scratchpad demo_chain_219.py, повторный прогон обновляет те же id); как пройти — подраздел «Demo chain — as created locally» в §4
[LOG] 2026-12-14 — QA Test: задача #9 завершена — тесты locations-service: новые test_quest_requirements.py (46: вычислитель требований по всем видам, «нужны все», репутация в крае квестодателя, слава, маскировка квеста фракции, порядок замков фракция → НПС → «Нужно: …», доска НПС с квестами выше уровня, 403 при взятии и через give_quest, взятый квест не отбирается), test_quest_turn_in.py (47: сдача у НПС 409/403/откат в журнал для мёртвого/удалённого/не стоящего НПС, проверки до изъятия предметов, предложения сдачи, выбор награды 400/итоги золота-опыта-предметов/множитель книги/снимок/повтор 404, параллельная сдача двумя сессиями — одна выплата, история с пагинацией и границами, приватность, 403 чужому персонажу), test_quest_admin_mechanics.py (103: цепочки, циклы, удаление звена 409, 0/1/2–6 вариантов, дифф по id, белый список params, локация+регион, сброс прогресса при смене params, предупреждения, строки-инъекции, 401/403 админ-маршрутов) + общий фикстурный модуль quest219_sqlite.py; test_quest_new_objectives.py расширен на 55 (матрица движка, фильтры убийств, ключи событий, маршрут пачки и internal-токен 401/503, уведомления, паритет копий констант схем, миграция 065 — повторный upgrade/downgrade и полупримененная схема). Итого 251 новый тест. Найдено: одно отклонение от §3.1 (LOW, производительность) — заголовки предыдущих квестов читаются отдельным запросом на каждый квест списка НПС, а не одним; закреплено strict xfail (test_prerequisite_titles_read_once_for_a_whole_list). Полный прогон locations-service в контейнере зелёный
[LOG] 2026-12-14 — QA Test: задача #10 завершена — дописаны тесты эмиттеров: battle-service +7 (место боя у всех победителей вкл. павших, бой без локации — прежний payload, ключ battle:{id} и нарезка не меняются, проигравшие без событий, пустой токен, значения-инъекции передаются как есть) в test_quest_battle_events.py; inventory-service +16 (удвоения переработки в increment, остаток не считается, два крафта — две пачки без source_key, отказы крафта/переработки и сбой коммита — ничего не шлют, чужой персонаж / без авторизации — ничего, падение транспорта не ломает переработку, реальная отправка через BackgroundTasks с токеном, пустой токен, в лог только тип исключения); dungeon-service +10 (все участники вкл. павших, ключи стабильны при повторе и содержат штамп created_at, отправка строго после коммита, сбой коммита / повторное открытие / босс жив — ничего, локация данжа в meta, сбой транспорта не ломает сундук, пустой токен, лог без секретов); character-service +18 (форматы ключей escort/cargo, обрезка штампа, нормализация и копия события, инъекции как есть, note_quest_event не падает, нарезка по 500, charge_freight: нулевой фрахт у своего корабля шлёт, линейный корабль / уже оплаченный фрахт — ничего, откат выбрасывает, фолбэк региона, ошибка поиска региона глотается, повтор — тот же ключ; охрана: сбой после захвата откатывает событие, повтор шлёт тот же ключ; не доставленная охрана — ничего; линейный корабль в полном рейсе — без deliver_cargo; нулевой фрахт в полном рейсе своего корабля — одно событие). Полные прогоны: battle 2438 passed / 10 skipped, inventory 2620 passed / 1 skipped, dungeon 934 passed / 1 skipped, character 11485 passed / 2 skipped. Багов не найдено, xfail нет
[LOG] 2026-12-13 05:15 — Reviewer: задача #12 завершена, результат PASS. Контракты, эмиттеры, миграция 065 (up/down/up на копии БД), безопасность, правила фронтенда, py_compile/tsc/build и тесты всех затронутых сервисов — ок. Живая проверка в Chrome: редактор квестов и вся демо-цепочка за Ашари 763 (блокировки, принятие, цели реальными действиями, сдача у НПС с выбором награды, колокольчик, «Выполненные», открытие задания 4, 360px), ошибок в консоли нет, 5xx нет. Исправлено самостоятельно: одно чтение названий заданий-требований на весь список (LOW, xfail снят), подпись ссылок в колокольчике («Открыть бой» → «Открыть журнал» для заданий, LOW), пробел в caravan_escort_crud.py. Состояние заданий Ашари сброшено, демо-цепочка оставлена.
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Требования к квестам: цепочки (предыдущие квесты), уровень, репутация в крае, слава. Недоступные квесты видны у НПС с замком и списком «Нужно: …»; взять их нельзя (403).
- Сдача у НПС: квест можно настроить «сдавать только у НПС X»; сдача на доске НПС и в диалоге, из журнала — 409 с подсказкой где сдать. Если НПС погиб/удалён — сдача из журнала.
- Награда на выбор (2–6 вариантов: деньги/опыт/предметы) — окно выбора при сдаче; снимок полученной награды хранится в истории.
- 6 новых типов целей: пост с намерением (rp_post), ремесло, сбор, подземелье, сопровождение каравана, доставка груза; фильтр по локации/региону для убийств. Каждое событие засчитывается ровно один раз.
- Уведомления в колокольчик (категория «Прогресс») + живое обновление журнала: «Цель выполнена», «Задание можно сдать» (один раз), «Доступно новое задание».
- Журнал: вкладка «Выполненные» с историей и выбранными наградами.
- Админка квестов: требования, место сдачи, варианты награды, параметры новых целей, предупреждения.
- Демо-цепочка «Тропа Скитальца» (4 квеста, только локально) пройдена ревьюером целиком.
- Тесты: +251 в locations, +51 в остальных сервисах; все полные прогоны зелёные.

### Что изменилось от первоначального плана
- Ревьюер сам поправил 3 мелочи (лишние запросы в списке квестов НПС, подпись ссылки в колокольчике «Открыть журнал», пробел).
- Сбор в демо-цепочке — руда (рядом с 197 нет трав); для крафта создан локальный рецепт кузнеца id 5.

### Оставшиеся риски / follow-up задачи
- «Можно сдать» не приходит, если последним недостающим был предмет для «Собрать», просто упавший в сумку (кнопка в журнале при этом есть).
- Демо-цепочка существует только локально; на проде квестов нет — переносить по желанию пользователя.
- Сдача через дерево диалога проверена тестами, вживую — нет (у демо-НПС нет диалогов).
