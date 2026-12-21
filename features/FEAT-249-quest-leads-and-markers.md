# FEAT-249: Зацепки и метки заданий

## Meta

| Field | Value |
|-------|-------|
| **Status** | REVIEW |
| **Created** | 2026-12-19 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Игроку трудно находить сюжетные и мировые задания. Сейчас нет меток на жителях, профиль жителя закрыт до поста «Диалог с НПС», журнал показывает только взятые задания, а ИИ-жители знают лишь свои задания. Делаем, чтобы персонаж узнавал о работе постепенно и «запоминал за игрока»: метки в локации и журнал «Зацепки». Это интерактив, а не простой список.

### Модель знания (на персонажа и задание)
неизвестно → **слышал** (запись в «Зацепках») → **знает** («!» на жителе) → **взял** (обычный журнал).
Метка «!» не спойлерит: она горит только у жителя, о котором персонаж уже что-то узнал.

### Бизнес-правила
- Касается только неповторяемых сюжетных/мировых/личных заданий. Ежедневные, еженедельные, ротации досок и повторяемые курьеры не дают ни меток, ни зацепок.
- **«!» (золотой)** на карточке жителя в списке локации — у жителя есть задание, которое персонаж может взять прямо сейчас (все условия выполнены) И о котором персонаж знает. Несколько заданий — один значок. Только внутри локаций, НЕ на картах.
- **«?»** — у жителя можно сдать задание персонажа. Видно всегда.
- Метки видны до поста «Диалог с НПС» (сам пост для разговора остаётся обязательным).
- Тайные фракционные задания — только для членов фракции. Задания с «Скрыть, где берут» зацепок не дают.
- **Зацепки на закрытые задания пишутся** (не хватает уровня/условий): «Барон ищет людей, но мне, похоже, рано» — игрок видит, к чему расти. «!» на таком жителе нет.

### Журнал «Зацепки»
- Отдельная вкладка рядом с заданиями, оформлена как записная книжка персонажа.
- Записи от первого лица, род по полу персонажа: «Была в Порту Эйдора. Видела там Ричарда ан Аталлэ — похоже, у него есть дело для кого-то вроде меня».
- Группировка по краям, внутри по локациям. Иконка источника: глаз (видел сам), ухо (слух), конверт (письмо), свиток (подсказали после задания), находка.
- Название задания в записи не пишется — только кто, где и намёк.
- Взял задание → запись зачёркнута «→ взялась». Задание ушло (мировое закрыто, житель погиб) → выцветает «опоздала». Закрепить / скрыть; старые невзятые сами уходят в архив через N дней.

### Источники зацепок
1. **Сам увидел** — любой пост персонажа в локации, где у жителя есть подходящее задание → «видел(а) Y», «!» загорается (для доступных).
2. **Слух от ИИ-жителя** — житель получает список настоящих зацепок: своя и соседние локации; трактирщики и стража — весь край. Упоминает своими словами, скрытый тег создаёт зацепку. Отсылать только к настоящим зацепкам, не выдумывать.
3. **Письмо** — зазывалки к первым заданиям линий (впервые вошёл в край / достиг уровня линии / закрыл другую линию). Уведомление + запись с конвертом.
   - **Решение владельца 20.12 — письма отыгрываются.** Письмо приходит **запечатанным**: уведомление «Вам письмо от <отправитель>» без текста; в записной книжке конверт «Запечатанное письмо от <отправитель>» — только печать, без текста, места и сути; текст сервер не отдаёт, пока письмо не вскрыто; зацепка остаётся «слышал» (без «!»).
   - Чтобы прочесть, игрок пишет пост с новым действием «Вскрыть письмо» (тот же выбор «+ Добавить действие», проверка на сервере). Можно в любой локации, где персонаж может писать пост (в домах — нет: там нет выбора действий). Минимум поста — 300 символов (как у навыка). Один пост — одно письмо (если писем несколько, выбрать в списке).
   - Другие игроки видят под постом плашку «вскрыл(а) письмо с печатью <отправитель>» (по полу персонажа), текст письма — никогда.
   - После поста письмо отмечено вскрытым, полный текст доступен в записной книжке (конверт открывает его), зацепка становится «знает», «!» загорается по правилам этапа 1.
   - На сервере: вскрыть можно только своё невскрытое письмо; повтор безопасен; пост и вскрытие проходят или откатываются вместе.
4. **Подсказка после задания** — поле задания «после сдачи даёт зацепки».
5. **Находка** — «Пройти мимо» сохраняет запись «В локации X мне что-то показалось».
6. **«Доступно новое задание»** — существующее оповещение тоже создаёт зацепку.

### Контент
- У задания поле «намёк» (для слухов и писем); пусто → шаблон «у Y есть дело». Для залитых краёв (~1500 заданий) строки пишут агенты.
- Письма-зазывалки только к первым заданиям линий (~150).
- В админке задания поля «намёк» и «письмо-зазывалка».

### Этапы
1. Механика: «!»/«?», состояния знания, вкладка «Зацепки», источники 1, 5, 6.
2. Слухи от ИИ (источник 2), правка контекста жителей и правила стиля.
3. Письма и подсказки после заданий (3, 4) + прогон агентов по краям.
4. Газета — потом.

### Edge Cases
- Житель умер / снят с локации — зацепка выцветает, метка пропадает.
- Мировое задание закрыто для мира — «опоздала».
- Персонаж в тюрьме — метки только у жителей внутри его тюрьмы (FEAT-248).
- Отряд: зацепки личные, у каждого персонажа свои.
- Ротация пулов (FEAT-230) — повторяемые не участвуют вообще.

### Вопросы к пользователю
- [x] Зацепки на закрытые задания → Да, видит к чему расти.
- [x] Какой пост делает жителя «знакомым» → любой пост в локации.
- [x] Радиус слухов ИИ → своя и соседние локации; трактирщики и стража — весь край.
- [x] (19.12, владелец: «по рекомендациям») 1. «Рано» — только для замков по уровню/условиям; задания, закрытые лишь предыдущими звеньями цепочки, зацепку не дают.
- [x] 2. «?» показывается и для сдачи ежедневных/еженедельных/повторяемых.
- [x] 3. Серый «?» пока задание не готово, золотой — когда готово. Приоритет: золотой «?» → «!» → серый «?».
- [x] 4. Автоархив: невзятые — через 14 дней, взятые/упущенные — через 7 дней; закреплённые не архивируются.
- [x] 5. Бэкфилла нет.
- [x] 6. Оповещение «Вы что-то заметили» тоже создаёт зацепку-находку.
- [x] 7. Роль «Трактирщик» — на этапе 2, не сейчас.
- [x] 8. Слухи — только о доступных сейчас заданиях; слух даёт «слышал» без «!»; письма и подсказки после задания дают «знает».

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Scope: **locations-service** (all backend work) and the **frontend**. No other service changes for stage 1. character-service owns `characters` (NPC rows, `sex`, `npc_status`, `current_location_id`), which locations-service already reads with raw SQL. Paths below are relative to `services/locations-service/app/` (backend) and `services/frontend/app-chaldea/src/` (frontend).

### 2.1 Quest data relevant to leads
- `models.Quest`:
  - `source_type`: `npc` | `board` | `item` | `place` | `personal`.
  - `quest_type`: `standard` | `daily` | `weekly` | `repeatable` (`crud.QUEST_TYPES`). **"Non-repeatable" is exactly `quest_type = 'standard'`.** Pools (FEAT-230) and repeatable couriers only use daily/weekly/repeatable, so this one filter removes all of them.
  - Other fields used here: `npc_id` (giver), `board_id`, `place_location_id`, `is_active`, `is_world` + `world_closed_at`, `faction_id` / `min_faction_rank_id`, `hide_source_hint` (FEAT-245), `turn_in_mode` / `turn_in_npc_id`.
  - `quests.id` is **BIGINT**, so an FK column must be BIGINT.
- The `characters` columns this feature reads:
  - `sex` is ENUM(`male`, `female`, `genderless`), default `genderless`.
  - `npc_status` is ENUM(`alive`, `dead`).
  - `is_npc`, `npc_role`, `current_location_id`.
- There is **no tavern-keeper role.** The `npc_role` list in `constants/npc.ts` has `guard`, but nothing like `innkeeper` (stage 2 needs it; see Open questions).
- The region of a location is resolved by `reputation_read.location_region(session, location_id)` (district → region, or the location's own `region_id`).
- Neighbours are in the `LocationNeighbors` table.

### 2.2 Gate logic (single source of truth)
- `crud._quest_cards(session, quests, character_id, now, *, npc_gate_text, board_fields, gm_offer, bypass_requirements, apply_pools)` (crud.py ~9566). It is batched: one read per kind for the whole list. It covers:
  - player status: active > completed-blocked > failed_final > cooldown > available;
  - level, prereqs, reputation, fame and take-conditions requirements (`quest_requirement_results`);
  - the party-leader virtual requirement;
  - faction gates: **secret-faction quests are dropped** unless the character holds them;
  - gone world quests (`quest_world.gone_quest_ids`): dropped unless held;
  - pool rotation.
  - Output per card: `player_status`, `locked_reason`, `requirements[]`.
- The per-NPC reputation gate is applied by the caller (`get_available_quests_for_npc`) through `reputation_read.npc_gate_failure(session, character_id, npc_id)` and passed in as `npc_gate_text`.
- `quest_sources.requirements_met(card)` is the existing "takeable now" verdict (FEAT-223 D9). It ignores a lock caused only by the party-leader requirement. **Reuse it for «!».**
- `_quest_cards` does some per-quest work too: `fail_conditions` texts, reward/item info and titles. That is acceptable for a handful of quests and too heavy for hundreds per request.

### 2.3 NPC list / capabilities
- The NPC list comes from `GET /locations/{id}/client/details` (`npcs`). `LocationPage.tsx` (~287) refreshes it from character-service `GET /characters/npcs/by_location`. **Neither payload carries per-character data.**
- `NpcCard` (`components/pages/LocationPage/PlayersSection.tsx` ~209) renders the avatar (with a role icon at bottom-right), the name and the role pill. Clicking requires a «Диалог с НПС» gate (`talkableNpcIds`).
- `npc_capabilities._has_quests` is true for ANY card (completed or locked included). It is not usable as a marker.
- Turn-ins:
  - `crud.get_npc_turn_in_offers(session, character_id, npc_id)` (crud.py ~9258) is single-NPC: SQL on `COALESCE(turn_in_npc_id, npc_id)`, then `resolve_turn_ins`, then `_turn_in_offers` (readiness).
  - `resolve_turn_ins` is already batched.
  - **A batched multi-NPC variant must be added.**

### 2.4 Post creation (source 1 hook point)
- `main.create_new_post` (main.py 1444) creates the post, gates, purposes and quest objectives (several commits).
- It then schedules BackgroundTasks in this order: XP award, `_try_spawn_mob` (HTTP, 10 s timeout), cumulative stats (HTTP), `_emit_quest_events`, and the AI reply.
- Background tasks run **after the response, one after another**, so a task added last can be delayed by seconds behind the HTTP tasks.
- The established pattern for best-effort side work is an **own session** via `database.async_session()` with errors swallowed (`_emit_quest_events`).
- For non-staff, the character's presence in the location is already verified. Staff can post anywhere.
- `create_post_as_npc` (2425) and `crud.create_post(..., count_as_written=False)` (AI replies) must NOT create leads.

### 2.5 Finds (source 5)
- `quest_sources.dismiss_discovery(session, character_id, location_id, quest_id)` (~405):
  - validates with the D9 predicate (`visible_discoveries`);
  - upserts `character_quest_discoveries.dismissed_at`;
  - **commits.**
- The lead can be written in the same transaction (one more statement). The route is `POST /locations/{location_id}/discoveries/{quest_id}/dismiss`. Frontend: `DiscoveriesPanel.tsx` → `api/questSources.ts dismissDiscovery`.

### 2.6 Unlock notification (source 6)
- `quest_notify.build_unlock_messages(session, character_id, quest_id)` (~283) runs in its own session from `notify_unlocks`, after a first completion. For dependents of the completed quest it:
  - filters out taken quests, item/personal sources, rotated-out quests, faction hidden/closed quests, inactive boards, and quests with unmet requirements or take conditions;
  - builds `unlocked` messages;
  - for place quests where the character stands, builds `discovered` messages and **commits** the discovery claims.
- `build_discovery_messages` (arrival hook) also emits `discovered`.
- `_publish` sends over RabbitMQ with `ws_type=quest_update`. The frontend turns that into the window event `QUEST_UPDATED_EVENT` (`types/quests.ts` ~328, `hooks/useWebSocket.ts` ~156/618).
- **There is no WS-only (no bell entry) publish**: `rabbitmq_publisher.publish_notification` always creates a notification.

### 2.7 Accept paths
- Every accept path (NPC, board, item, place, GM assignment, party) goes through `crud._new_character_quest` (crud.py ~10006).
- "Taken" is fully derivable from `character_quests` (any row for the character and quest), so no write hook is required.

### 2.8 Prisoners (FEAT-248)
- `main._prison_locations(db, character_id)` (375) and `check_not_locked_for_quest` (384).
- `activity_lock.get_activity_lock(...)["reason"] == REASON_JAIL` identifies a prisoner.

### 2.9 AI context (stages 2–3)
- `npc_ai_context.build(...)` holds only the NPC's own quests (`_offerable_quests` → `get_available_quests_for_npc`). It reads `characters.sex` (`SQL_CHARACTER`, `PLAYER_SEX_LABELS`).
- `npc_ai.py` (~407) parses `[задание N]` into `offered_quest_id` on the reply row (`npc_ai_replies`).

### 2.10 Frontend journal
- `components/ProfilePage/QuestsTab/QuestsTab.tsx` has a `VIEWS` pill row (`active` / `done` / `failed`) and renders each view as a `PanelShell`.
- Design system §18: PanelShell / PanelToolbar / PanelScrollArea / FilterChips / LoadingState / ErrorState / EmptyState.
- Design system §16: parchment surfaces (`book-page`, `lore-heading`, `lore-body`, `lore-divider`, `lore-badge*`, `font-lore`, `text-ink*`).

### 2.11 Migrations and head-pinned tests
- The locations alembic head is **`085_npc_ai_custom_style`** (FEAT-248 added no migration).
- Files that pin the head and **must be re-pinned** to the new id:
  - `tests/test_courier_quests.py:778`: `revisions - downs == {"085_npc_ai_custom_style"}`
  - `tests/test_customs_posts.py:39`: `HEAD_REVISION = "085_npc_ai_custom_style"`
  - `tests/test_pirate_havens.py:48`: `HEAD_REVISION = "085_npc_ai_custom_style"`
  - `tests/test_quest_fail_party_foundation.py:88`: `revs - downs == {"085_npc_ai_custom_style"}`
  - `tests/test_quest_new_objectives.py:936`: asserts the `HEAD_REVISION = "085_npc_ai_custom_style"` string inside the two files above
  - `tests/test_quest_riddles_qa.py:916`: `script.get_heads() == ["085_npc_ai_custom_style"]`
  - `tests/test_quest_shadow.py:386`: `revisions - downs == {"085_npc_ai_custom_style"}`
- These do not pin the head and need no change:
  - `test_npc_ai_admin.py:342-346` loads the 085 file by path;
  - `test_quest_new_objectives.py:868` only checks there is a single head;
  - `test_quest_stage_admin.py:103` is generic.
- MySQL gotchas (memory): every FK needs a backing index with the FK column first, and the revision id must be ≤ 32 chars.

### 2.12 Cleanup precedent
`character_quest_discoveries` has no cleanup when a character is deleted (character-service owns deletion). Leads will behave the same way; see risks.

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Knowledge model and storage

**One table `quest_leads`, one row per (character, quest).** Only what cannot be derived is stored:
- the knowledge level;
- where and from whom the character learned it (memory);
- the player's own flags.

Everything else is **derived at read time** from live data:
- "taken": from `character_quests`;
- "missed": from the quest, world and NPC state;
- "can take now / рано": the gates;
- "archived": by age.

Reasons:
- NPC death and unplacing happen in character-service, and world closure, admin deactivation and GM actions happen in many places. Write hooks for "missed" would be scattered and leaky.
- A derived state self-heals: an NPC that comes back revives the lead.

| Concept | Stored / derived | Rule |
|---|---|---|
| unknown | — | no row |
| **heard** («слышал») | stored `knowledge='heard'` | journal entry, **no «!»** |
| **knows** («знает») | stored `knowledge='knows'` | journal entry, and «!» on the giver while the quest is takeable now |
| **taken** («взял») | derived | the character has any `character_quests` row for the quest with status `active` or `completed` (also failed / failed_final). Journal: struck through, «→ взялась/взялся» |
| **missed** («опоздала») | derived | any of: the quest is inactive; it is gone for the world (`world_closed_at` or `quest_world.gone_quest_ids`); for an NPC quest, the giver is dead, not an NPC, or has `current_location_id IS NULL`; for a board quest, the board is inactive or missing. Journal: faded, «опоздала/опоздал». Not "missed" if taken |
| hidden-by-faction | derived | `_quest_cards` drops the quest (secret faction, not a member): the entry is **not listed** at all (no leak, no "missed") |
| early («рано») | derived | not taken, not missed, and the card's `player_status='available'` but not takeable (`requirements_met` is false, or the NPC reputation gate fails) |
| ready (can take now) | derived | `player_status='available'` and `requirements_met(card)` and no NPC reputation gate failure |
| archived | derived | not pinned, and either: open (not taken or missed) with `updated_at` older than **14 days**; or taken / missed for longer than **7 days** (taken: `MAX(accepted_at)`; missed: `COALESCE(world_closed_at, updated_at)`) |
| hidden by the player | stored `hidden_at` | shown only in the «Скрытые» view; restorable |
| pinned | stored `pinned` | never archived; sorted first in its location |

- **Knowledge only goes up** (heard → knows), never down.
- **Hiding or archiving a lead does not remove the «!».** Knowledge stays; the journal view is cosmetic.

**Why "knows" is stored rather than "having a lead":** the brief separates rumours (stage 2: heard, a journal entry but no «!») from first-hand knowledge. One column now avoids a migration later.

**DDL** (migration `086_quest_leads`, 14 chars, down_revision `085_npc_ai_custom_style`):
```sql
CREATE TABLE quest_leads (
  character_id    INT          NOT NULL,          -- characters.id (character-service), no FK (same as character_quest_discoveries)
  quest_id        BIGINT       NOT NULL,
  npc_id          INT          NULL,              -- giver at the time the lead was written (memory text); NULL for board/place
  location_id     BIGINT       NULL,              -- where the character learned/saw it (memory); no FK, tolerated if deleted
  source          VARCHAR(16)  NOT NULL,          -- seen | find | unlock | rumour (st.2) | letter (st.3) | after_quest (st.3)
  knowledge       VARCHAR(8)   NOT NULL,          -- heard | knows
  source_npc_id   INT          NULL,              -- st.2: who told the rumour
  source_quest_id BIGINT       NULL,              -- st.3: the quest whose turn-in gave the hint
  pinned          TINYINT(1)   NOT NULL DEFAULT 0,
  hidden_at       DATETIME     NULL,
  created_at      DATETIME     NOT NULL,
  updated_at      DATETIME     NOT NULL,          -- last knowledge upgrade / source change (archive clock)
  PRIMARY KEY (character_id, quest_id),
  KEY ix_quest_leads_quest (quest_id),            -- backs the FK (column first), created BEFORE the FK
  CONSTRAINT fk_quest_leads_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE CASCADE
);
```
- Constants live in `quest_leads.py`: `LEAD_SOURCES`, `KNOWLEDGE_HEARD/KNOWS`, `ARCHIVE_OPEN_DAYS = 14`, `ARCHIVE_CLOSED_DAYS = 7`.
- The upgrade checks the schema first, so a half-applied run can be repeated (house style). The downgrade drops the table.
- The stage 2/3 columns (`source_npc_id`, `source_quest_id`) are included now, so the shape of stage 1 never changes.
- Quest-side content fields («намёк», «письмо») go into the quests table in later stages (additive, §3.10).
- Rollback is safe: the table is new, and nothing else reads it.

**Upsert (dialect-neutral, house pattern from `claim_discovery_notifications`):** `INSERT IGNORE` / `INSERT OR IGNORE` the row, then:
```sql
UPDATE quest_leads
SET knowledge = 'knows', source = :src, npc_id = :npc, location_id = :loc, updated_at = :now
WHERE character_id = :c AND quest_id = :q AND knowledge = 'heard' AND :k = 'knows'
```
The upgrade replaces the memory with the first-hand one. The function `quest_leads.upsert_leads(session, character_id, rows)` never commits; the caller commits.

### 3.2 Eligibility predicate (single function, used by every source)

`quest_leads.eligible_quests(session, character_id, quests, *, include_early: bool) -> Dict[qid, LeadVerdict(ready: bool, early: bool)]`

1. **SQL prefilter** (part of every candidate query):
   - `is_active = 1`, `quest_type = 'standard'`, `hide_source_hint = 0`, `world_closed_at IS NULL`;
   - `source_type IN ('npc', 'board', 'place')`. Never `item` or `personal`, matching the `NEVER_ANNOUNCED` rule;
   - plus `quest_world.gone_filter()`.
2. **Not held or finished:** no `character_quests` row with status `active` or `completed` (one query).
3. **Same gates as the NPC list:**
   - `crud._quest_cards(session, quests, character_id, now, apply_pools=False)`. A quest missing from the output is faction-hidden or dead-target, so it gets no lead;
   - NPC reputation gate per distinct giver via `reputation_read.npc_gate_failure`, only for NPCs whose cards are otherwise available;
   - `ready = player_status == 'available' and quest_sources.requirements_met(card) and npc_gate is None`;
   - `early = player_status == 'available' and not ready`.
   - Cards with any other status (cooldown, failed_final, completed) are not eligible.
4. **Prerequisite rule (default, owner to confirm, see Q1):** when `include_early` is set, a quest whose only failing requirements are unmet prerequisite quests (`kind == prereq`) is **not** eligible. This stops «рано» leads from exposing the length of an NPC's chain. Later links reach the player through source 6 («Доступно новое задание») when they unlock.
5. Player characters only: skip `is_npc` or user-less characters.

**No duplication of gate logic:** the predicate *calls* `_quest_cards` and `requirements_met`, and adds only the lead-specific SQL prefilter. `_quest_cards` is **not refactored** (it is a hot, widely used function; zero-regression choice). Its extra per-card work is acceptable because candidate sets are small (§3.8).

### 3.3 Markers («!» / «?»)

**A separate batched endpoint, not extra fields on the NPC list.** The NPC list comes from two places (`client/details` in locations-service, and `npcs/by_location` in character-service), is cached per location, and is shared between characters. Markers are per character and change on quest events. One extra request per page load, refetched on events, keeps both lists untouched.

`GET /locations/{location_id}/npc-markers?character_id=N`, computed by `quest_leads.npc_markers(session, character_id, location_id, prison: Optional[set])`:
1. If `prison` is set (the character is jailed) and `location_id ∉ prison`, return `[]` (FEAT-248).
2. NPCs here: `SELECT id FROM characters WHERE is_npc = 1 AND npc_status = 'alive' AND current_location_id = :loc`.
3. **«!»:**
   - Find known quests: `SELECT q.* FROM quest_leads l JOIN quests q ON q.id = l.quest_id WHERE l.character_id = :c AND l.knowledge = 'knows' AND q.source_type = 'npc' AND q.npc_id IN (:npcs)`, plus the §3.2 SQL prefilter.
   - If there are none, skip the rest of this step (the common case costs one query).
   - Otherwise run §3.2 steps 2–3. An NPC gets `offer = true` if any of its quests is `ready`. Several quests still mean one badge.
4. **«?»:**
   - New `crud.npc_turn_in_marks(session, character_id, npc_ids) -> {npc_id: 'ready' | 'pending'}`. It is the batched twin of `get_npc_turn_in_offers`: the same SQL with `COALESCE(q.turn_in_npc_id, q.npc_id) IN (...)`, then `resolve_turn_ins` (effective mode `npc` only), then readiness from `_turn_in_offers` on the matched rows.
   - **All quest types** (see Q2), because it is the character's own taken quest.
   - `ready` if any offer at that NPC is ready, else `pending`.
   - `get_npc_turn_in_offers` stays unchanged.
5. Response: only NPCs with a marker.

The frontend picks **one badge per NPC**, by priority: ready «?» (gold) > «!» (gold) > pending «?» (dim). See Q3.

### 3.4 Lead text

Lead text is **rendered server-side at read time**, in the new module `quest_leads_text.py` (pure functions with no DB access, unit-testable). It is not stored, so wording can change at any time, and stage 2 (AI context) can reuse it.
- Inputs: `source`, `status` (ready / early / taken / missed), kind (npc / board / place), character sex (`male` / `female` / `genderless`), NPC sex, NPC name, location name, board name, and later the `quest.lead_hint` (stage 2/3).
- **Never the quest title, description or objectives.**
- Gendered forms: a `{male, female, neutral}` triple per template. `genderless` or unknown uses the **neutral** variant, written to avoid gendered past-tense verbs ("Мне довелось…"). NPC pronouns (него / неё / этого жителя) follow the NPC's sex.
- **Declension limitation:** names are stored in the nominative only, so templates must use names only in nominative-safe constructions (a dash, a colon, or the name at the start of a clause). For example:
  - female, seen, ready: «Порт Эйдора. Ричард ан Аталлэ — похоже, у него есть дело для кого-то вроде меня.»
  - early: «Порт Эйдора. Ричард ан Аталлэ ищет людей, но мне, похоже, рано.»
  - find: «Порт Эйдора — мне там что-то показалось.»
  - unlock: «Весть: Ричард ан Аталлэ (Порт Эйдора) ждёт меня с новым делом.»
  - board: «Порт Эйдора, доска «Объявления» — там висит что-то для меня.»
- Status suffix, a separate field `status_note` that the UI styles: «→ взялась» / «→ взялся» / «→ взято» (neutral), and «опоздала» / «опоздал» / «опоздание».
- The location name is the **current** location of the memory (`location_id`). If the NPC moved, the memory still says where it was seen.

### 3.5 Lead lifecycle summary
- **Created by** source 1 (seen), source 5 (find), source 6 (unlock / discovered). Stage 2 adds rumour; stage 3 adds letter and after_quest.
- **Taken**, **missed** and **archived** are derived (§3.1). No hooks in accept, world-close or NPC-death code.
- A quest deleted by an admin cascades and removes its leads.
- **Pin / hide:** the player's own flags via PATCH.
- **No cron or sweep job.**

### 3.6 Source hooks (all best-effort; a lead never fails gameplay)

**Source 1, a player post: `quest_leads.record_seen(character_id, location_id)`, own session.**
- **Where:** at the end of `main.create_new_post`, after all the request's commits and before `return`. It is **awaited inline**, wrapped in `asyncio.wait_for(..., timeout=LEAD_HOOK_TIMEOUT_S = 1.5)` with `except Exception` (timeout included), which logs a warning and continues.
- **Why inline and not a BackgroundTask:** background tasks run after the response, queued behind two HTTP tasks (spawn up to 10 s, stats). The frontend refetches markers right after the post response, so a background lead would light the «!» only on the next refresh.
- **Why it is cheap:** one indexed pre-check query; in the steady state (everything here already known) it returns nothing in about a millisecond. The query:
  ```sql
  SELECT q.id FROM characters c
  JOIN characters n ON n.is_npc = 1 AND n.npc_status = 'alive'
                   AND n.current_location_id = c.current_location_id
  JOIN quests q ON q.npc_id = n.id AND <§3.2 prefilter> AND q.source_type = 'npc'
  LEFT JOIN quest_leads l ON l.character_id = c.id AND l.quest_id = q.id AND l.knowledge = 'knows'
  WHERE c.id = :cid AND c.current_location_id = :loc AND c.is_npc = 0 AND l.quest_id IS NULL
  ```
  The character must actually stand in L (staff posting elsewhere create nothing).
- Only when there are candidates does it run the §3.2 predicate (`include_early=True`). Ready and early quests are upserted as `knowledge='knows'`, `source='seen'`, with the giver `npc_id` and `location_id = L`, then committed.
- **Only `create_new_post`.** Never `posts/as-npc` and never AI replies.

**Source 5, «Пройти мимо»:** in `quest_sources.dismiss_discovery`, after the D9 check and before its commit, upsert `(quest_id, npc_id=NULL, location_id=L, source='find', knowledge='knows')` in the same transaction. The quest already passed the D9 predicate, which implies the §3.2 gates except `standard`/`hide_source_hint`, so apply the SQL prefilter. A failure of the lead statement is caught and logged, and the dismiss still succeeds: the lead write is wrapped in a SAVEPOINT (`session.begin_nested()`).

**Source 6, the unlock notification:**
- In `quest_notify.build_unlock_messages`, every quest that ends up in an `unlocked` message gets an upsert: `source='unlock'`, `knowledge='knows'`, `npc_id` = the giver (NULL for board), `location_id` = the giver's or board's location (`_npc_place` / `_board_place` already read it).
- Every quest in a `discovered` message (both in `build_unlock_messages` and in `build_discovery_messages`) gets `source='find'`, `knowledge='knows'`, `location_id` = the place. See Q6.
- One commit before the messages are returned. The lead writes sit in try/except, so the notifications still go out.
- Personal and item quests are never announced, so they never get a lead.

**Not a lead source:** accepting a quest, the NPC quest modal, the AI `[задание N]` offer. The AI offer becomes `seen` / `knows` in stage 2.

### 3.7 API contracts (locations-service, Pydantic v1)

Every player endpoint uses `Depends(get_current_user_via_http)` (401 without a token) and `verify_character_ownership(session, character_id, user.id)` (403 «Персонаж вам не принадлежит», house text). Every `character_id` is `int` (FastAPI returns 422 on garbage). No raw string interpolation; all SQL is parameterised. No new nginx route is needed: everything sits under `/locations/`. Standard nginx rate limits apply.

**1. `GET /locations/{location_id}/npc-markers?character_id={int}`**, response `schemas.NpcMarkersResponse`:
```json
{ "location_id": 12, "markers": [ { "npc_id": 501, "offer": true, "turn_in": "ready" } ] }
```
- `turn_in` is `"ready" | "pending" | null`. Only NPCs with `offer` or `turn_in` are listed.
- An unknown location returns 404 «Локация не найдена» (reuse `quest_sources.MSG_LOCATION_NOT_FOUND`).
- A jailed character outside their prison gets `markers: []`.

**2. `GET /locations/quest-leads?character_id={int}&view={active|archive|hidden}`** (`view` is a `Literal`; anything else is 422), response `schemas.QuestLeadsResponse`:
```json
{
  "character_id": 7,
  "view": "active",
  "counts": { "active": 5, "archive": 2, "hidden": 1 },
  "regions": [
    { "region_id": 3, "region_name": "Хопфенау",
      "locations": [
        { "location_id": 12, "location_name": "Порт Эйдора",
          "entries": [
            { "quest_id": 1047, "kind": "npc", "npc_id": 501, "npc_name": "Ричард ан Аталлэ", "npc_avatar": "https://…",
              "source": "seen", "knowledge": "knows", "status": "ready",
              "text": "Порт Эйдора. Ричард ан Аталлэ — похоже, у него есть дело для кого-то вроде меня.",
              "status_note": null, "pinned": false, "hidden": false,
              "created_at": "2026-12-19T10:00:00Z", "updated_at": "2026-12-19T10:00:00Z" } ] } ] }
  ]
}
```
- `status` is `ready | early | taken | missed`; `kind` is `npc | board | place`.
- **No quest title.** `quest_id` is exposed only as the row key for pin/hide (an id reveals nothing).
- Grouping is region → location (by the lead's memory `location_id`). Leads with no region go into a group with `region_id: null`, `region_name: "Прочие места"`. Region order: the one with the newest lead first. Within a location: pinned first, then `updated_at` desc.
- **Cost bound:** every view evaluates the gates for its non-taken, non-missed leads in **one** `_quest_cards` batch, capped at `LEADS_MAX_ROWS = 300` newest rows per view. `counts` comes from a cheap pass (derived taken / missed / archive / hidden) that needs no gate evaluation.

**3. `PATCH /locations/quest-leads/{quest_id}`**, body `schemas.QuestLeadUpdate {character_id: int, pinned: Optional[bool], hidden: Optional[bool]}`:
- At least one field is required: 422 «Нечего менять».
- `hidden=true` sets `hidden_at = now`; `false` clears it. Pinning also clears `hidden_at`.
- Response `{quest_id, pinned, hidden}`.
- 404 «Зацепка не найдена» if the row (character, quest) does not exist. The same answer for someone else's quest (no oracle).

**4. Admin, `GET /locations/admin/quest-leads/{character_id}`**:
- Permission `require_permission("quests:progress")` (existing, so **no new permission or RBAC migration**).
- Returns all three views at once, plus `quest_title` on each entry, for moderators' debugging.
- Backend only in stage 1 (cheap). An admin UI is not part of stage 1 (curl/devtools suffice); see §3.10.

**Unchanged contracts:** the discovery dismiss route (still `{"detail": "Вы прошли мимо"}`), post creation (same response), the notification payloads, `client/details`, and character-service `npcs/by_location`.

### 3.8 Performance
- **Markers:**
  - 2 queries in the common case: NPCs here, then known leads (PK prefix `character_id`).
  - Plus one `_quest_cards` batch only when known quests exist at this location (typically 1–5 quests, about 20 queries).
  - The turn-in query plus `_turn_in_offers`, only when the character holds quests handed in here.
  - Called on page load, after own posts and on `quest_update`. Debounce on the frontend (§3.9).
- **Post hook:** one pre-check query per post (it uses `characters.current_location_id` and `quests.npc_id`, both already used as filters elsewhere). The full predicate runs at most once per newly-seen batch, then the pre-check returns empty. Capped by the 1.5 s timeout.
- **Journal:** one gate batch over at most 300 rows; opened rarely.
- **Unlock / dismiss:** one or two extra statements.
- **Growth:** at most (characters × standard quests). With about 1500 quests and hundreds of characters this is far below 1M rows, and the PK serves every read.

### 3.9 Frontend design
- **Types and API:** new `src/types/questLeads.ts` and `src/api/questLeads.ts`, with `fetchNpcMarkers`, `fetchQuestLeads` and `updateQuestLead` (axios, `BASE_URL`, house style as in `api/questSources.ts`).
- **`LocationPage.tsx`:**
  - `npcMarkers: Record<number, NpcMarker>` state.
  - Fetch on location load when the character exists, on `QUEST_UPDATED_EVENT` (debounced 500 ms), and right after the player's own post succeeds.
  - On failure: `toast.error('Не удалось загрузить метки заданий')` once per location visit. Markers stay empty and the page keeps working.
  - Pass the markers to `PlayersSection`.
- **`PlayersSection.tsx`:**
  - `NpcCard` gets an optional `marker` prop. Badge: absolute, top-left of the avatar (the role icon sits bottom-right), `w-6 h-6 sm:w-7 sm:h-7 rounded-full bg-black/80 border flex items-center justify-center font-bold leading-none`.
    - ready «?» and «!»: `border-gold text-gold` with a soft gold glow (`shadow-[0_0_8px_rgba(…)]`, or a design-system token if one exists);
    - pending «?»: `border-white/30 text-white/50`.
    - `title` / `aria-label`: «Есть задание для вас» / «Можно сдать задание» / «Здесь сдаётся ваше задание».
  - The «НПС» tab pill gets a small gold dot when any NPC has a gold badge, so players notice it from the default «Игроки» tab.
  - The click behaviour (dialogue gate) is unchanged.
- **`QuestsTab.tsx`:** a 4th entry in `VIEWS`, `{ key: 'leads', label: 'Зацепки' }`. Its view renders a new `QuestLeadsPanel.tsx` in the same folder:
  - A `PanelShell` titled «Зацепки» with the lucide `NotebookPen` icon and `PANEL_DESKTOP_HEIGHT_CLASS lg:col-span-2`.
  - `PanelToolbar` + `FilterChips`: «Актуальные (n) / Архив (n) / Скрытые (n)».
  - Inside the `PanelScrollArea`, **one** `book-page rounded-card shadow-page p-4 sm:p-6` sheet (the notebook):
    - each region is a `lore-heading text-lg`, followed by `lore-divider`;
    - each location is a `font-lore text-ink-muted text-sm` subheading;
    - each entry is a row: a source icon in ink (Eye = seen, Ear = rumour, Mail = letter, ScrollText = after_quest, Search = find, BellRing = unlock), then `lore-body` text, then badges.
  - Entry styling: `early` gets a `lore-badge lore-badge-warn` «рано»; `taken` gets `line-through` plus a `lore-badge-ok` note; `missed` gets `opacity-50` plus a `lore-badge-danger` note.
  - Pin / hide / restore are icon buttons (`Pin`, `EyeOff`, `Eye`) with `aria-label`s and ≥ 36 px touch targets. On mobile they wrap under the text (`flex-wrap`).
  - States: `LoadingState`, `ErrorState` with retry, and `EmptyState` («Записей пока нет — загляните в локации, поговорите с жителями»).
  - A PATCH failure shows `toast.error` with the server `detail` or «Не удалось обновить зацепку».
  - The panel reloads on `QUEST_UPDATED_EVENT`.
  - No dark-UI chips on the parchment (§16 rule).
- **Rules:** TypeScript only, no `React.FC`, Tailwind only (no new SCSS), works at 360 px, Russian UI text.

### 3.10 Stages 2–3 design (no stage-1 rework needed)

**Stage 2: AI rumours (source 2)**
- **Data:**
  - `quests.lead_hint VARCHAR(300) NULL` («намёк»), used by rumours and letters. Empty means the template «у {npc} есть дело».
  - `npc_ai_replies.rumour_quest_id BIGINT NULL` (like `offered_quest_id`).
  - Both come in one migration `087_quest_lead_hint`.
  - The admin quest editor gets a «Намёк (для слухов и писем)» textarea, max 300 characters.
- **Candidates:** `quest_leads.rumour_candidates(session, character_id, speaker_npc)`:
  - Quests passing §3.2 (`include_early=False`: ready ones only, so the NPC never points to something unreachable). See Q8.
  - The character has no `knows` lead for them, and they are not given by the speaker itself (the speaker's own quests are already in the context).
  - **Radius:** givers in the speaker's location plus `LocationNeighbors` of it. If the speaker's `npc_role ∈ RUMOUR_REGION_ROLES = {'guard', 'innkeeper'}`, every location of the region (`reputation_read.location_region`).
  - Order: same location first, then neighbours, then region; newest quests first. Cap `RUMOUR_MAX = 3` per prompt.
- **Prompt:**
  - `npc_ai_context` gets a block «Слухи, которые ты можешь пересказать своими словами», numbered: the giver's name, the location, and `lead_hint` or the template.
  - **The quest title is never in the prompt**, so the model cannot leak it.
  - Style rule (`npc_ai_prompts`): mention at most one rumour, only when it fits the conversation, never invent people or places, and end with the hidden tag `[слух N]`.
- **Parsing:** `npc_ai.py` strips `[слух N]` exactly like `[задание N]` and maps N to a quest via the context. After the reply commit it upserts `source='rumour'`, `knowledge='heard'`, `source_npc_id` = the speaker, `npc_id` = the giver, `location_id` = the giver's location.
- The `[задание N]` offer of the NPC's own quest upserts `source='seen'`, `knowledge='knows'` (the NPC told it face to face).
- **Role:** add `innkeeper` («Трактирщик», icon 🍺) to `constants/npc.ts`, and to the NPC role allow-list in character-service if one exists (character-service schemas list `npc_role: Optional[str]`; check for validation). See Q7.

**Stage 3: letters (source 3) and after-quest hints (source 4)**
- **Data** (migration `088_quest_lead_letters`):
  - `quests.lead_letter TEXT NULL` («письмо-зазывалка»).
  - `quests.lead_letter_trigger JSON NULL`: `{kind: 'enter_region', region_id}`, `{kind: 'reach_level', level}` or `{kind: 'complete_quest', quest_id}`. Validated on save, one trigger per quest.
  - `quest_after_leads (quest_id BIGINT, lead_quest_id BIGINT, PRIMARY KEY (quest_id, lead_quest_id), KEY ix_qal_lead (lead_quest_id), two FKs ON DELETE CASCADE)`: «после сдачи даёт зацепки».
  - `quest_letters_sent (character_id INT, quest_id BIGINT, sent_at DATETIME, read_at DATETIME NULL, PRIMARY KEY (character_id, quest_id))`. This makes sending exactly-once via INSERT IGNORE + rowcount, the same claim pattern as `notified_at`.
- **Letter triggers:**
  - `enter_region`: in the arrival batch (where `notify_discoveries` is scheduled).
  - `complete_quest`: in `notify_unlocks` (after the first completion).
  - `reach_level`: locations-service sees no level-up event, so it is checked **lazily** on arrival and when the journal is opened. Cheap: one query over quests with a `reach_level` trigger ≤ the character's level and no `quest_letters_sent` row.
- **A sent letter:**
  - the claim row;
  - a lead with `source='letter'`, `knowledge='knows'`, `location_id` = the giver's location;
  - a notification «Вам письмо: …» (`category='progress'`, `ws_type='quest_update'`, `kind='letter'`).
  - The journal entry's envelope icon opens the letter text (`GET /locations/quest-leads/{quest_id}/letter`, which sets `read_at`).
- **After-quest hints:** on turn-in (next to `notify_unlocks`), every `lead_quest_id` of the completed quest that passes §3.2 (`include_early=True`) gets `source='after_quest'`, `knowledge='knows'`, `source_quest_id` = the completed quest.
- **Admin:** quest editor fields «Письмо-зазывалка» + trigger, and «После сдачи даёт зацепки» (a multi-select of quests). An optional admin «Зацепки персонажа» panel in `AdminNpcsPage/QuestProgressPanel` if moderators ask.
- **Content run:** agents write `lead_hint` (about 1500 quests) and `lead_letter` (about 150 line starts) per region (a data task, no code).

**Stage 4 (newspaper):** out of scope; the leads table is not involved.

### 3.11 Data flow (stage 1)
```
Player post ─► POST /locations/posts/ ─► (post committed) ─► record_seen (inline, ≤1.5s, own session)
                                                              └► pre-check SQL ─► §3.2 predicate (_quest_cards) ─► upsert knows/seen ─► commit
Frontend (after post OK / quest_update / page load) ─► GET /locations/{L}/npc-markers ─► leads(knows) ⋈ quests ⋈ NPCs here
                                                       ─► _quest_cards + npc gate ─► «!»;  npc_turn_in_marks ─► «?»
«Пройти мимо» ─► POST /{L}/discoveries/{q}/dismiss ─► dismissed_at + upsert find/knows ─► commit
Turn-in (first completion) ─► notify_unlocks ─► build_unlock_messages ─► upsert unlock|find/knows ─► commit ─► RabbitMQ quest_update
Journal «Зацепки» ─► GET /locations/quest-leads?view= ─► leads + derived status + quest_leads_text ─► grouped JSON
Pin/hide ─► PATCH /locations/quest-leads/{q}
```
No new cross-service HTTP calls. RabbitMQ payloads are unchanged.

### 3.12 Backfill
**Recommendation: none.** Existing characters start with zero leads. Source 1 lights a location's «!» on the character's first post there, and active players post constantly.
- An optional one-shot backfill (distinct `(character_id, location_id)` from `posts` over the last 30 days → `record_seen`) is possible as a management script, but it would bulk-create «рано» entries for everything seen in the past (noise).
- See Q5.

### 3.13 Risks
- **The inline post hook.** Mitigated by the cheap pre-check, the timeout, the swallowed errors and the own session (it cannot roll back the post). The tests assert that the post still returns 200 when the hook raises or times out.
- **Text quality with nominative-only names** (§3.4). Acceptable for stage 1. Optional admin fields for declined forms are a future idea.
- **Orphan rows after character deletion.** The same as `character_quest_discoveries`. Low impact; tracked as a minor note, no ISSUES entry needed unless the reviewer disagrees.
- **Head re-pin.** Seven test files (§2.11) must move to `086_quest_leads` in the same commit as the migration, or CI fails.
- **The tab is not wired to `QUEST_UPDATED_EVENT` by default.** Markers would go stale until reload, so the frontend task must wire the listener.

### 3.14 Open questions for the owner (with recommendations; implementation follows the recommendation unless the owner says otherwise)

**Resolved 2026-12-19: the owner accepted every recommendation below as-is** (Q1 no «рано» for prereq-only locks; Q2 «?» for all quest types; Q3 grey/gold «?» with priority gold ? > ! > grey ?; Q4 14 / 7 days, pinned never archived; Q5 no backfill; Q6 the discovered push writes a find lead; Q7 innkeeper role in stage 2; Q8 rumours only for takeable quests, rumour = heard, letters / after-quest = knows).

1. **«Рано» leads for chain quests.** Should a quest that is locked only by unmet previous quests give a «рано» lead when the character sees its giver? *Recommendation: no.* It would reveal how long an NPC's chain is («Барон ищет людей, рано» × 10). Level, reputation, fame and faction-rank locks do give «рано».
2. **«?» for daily/weekly/repeatable.** The brief says repeatables give «no markers». Should «?» (hand-in of a quest the player *already took*) show for them too? *Recommendation: yes.* It is about the player's own task, and hiding it would confuse.
3. **«?» before the quest is ready.** *Recommendation:* a dim grey «?» while in progress and a gold «?» when ready. Priority on one card: gold «?» > «!» > grey «?».
4. **N days for auto-archive.** *Recommendation:* 14 days for untaken leads, 7 days after taken / missed. Pinned leads are never archived.
5. **Backfill.** *Recommendation:* none (§3.12).
6. **«Вы что-то заметили» (the discovery push) also writes a «находка» lead**, not only «Пройти мимо». *Recommendation: yes*, for consistency.
7. **Stage 2 tavern keepers.** There is no «Трактирщик» NPC role today. *Recommendation:* add the role `innkeeper` in stage 2. Lore admins then assign it to tavern NPCs.
8. **Stage 2 rumours.** Should rumours also mention quests the player is not ready for yet? *Recommendation: no*, only quests the player can take now. Rumours give «слышал» (no «!» until the player sees the NPC), and letters and after-quest hints give «знает» (they name the person directly).

### 3.15 Stage-1 additions requested by the owner (source 7, notifications, unread)

**Source 7 «подсказка из условия».** Trigger: a real view of a locked card whose requirement list has an unmet `quest_completed` line. This covers the NPC list `GET /locations/npcs/{id}/quests`, the location boards `GET /locations/{id}/boards` and a board `GET /locations/boards/{id}/quests`. The required quest X is taken from `quest_prerequisites`, from `take_conditions` (via `hint_quest_ids`) and from the board `access_conditions`. One `heard` / `source='hint'` row is written per X, with `location_id` = where the card was seen, `source_npc_id` = who showed it and `source_quest_id` = the locked quest.
- **Hook:** `main._record_hint_leads`. It runs for the owner only (staff viewing another character writes nothing), does a pure pre-check with no DB when nothing is locked, uses its own session and `wait_for` 1.5 s, and swallows errors.
- **Exclusions:**
  - the row already exists (no duplicate, no downgrade);
  - faction quests (the title is masked and there is no «Где взять»);
  - repeatables; inactive or world-closed quests; quests held or finished;
  - place / item / personal quests (place is skipped on purpose: it would reveal where the find is);
  - chain-only locks (Q1, the shared predicate).
- **Variants A and B are decided at read time** by FEAT-245 `RequirementContext.source_hints`:
  - **A:** filed at the giver's current location or the board's location; points at it; never the title.
  - **B:** used for `hide_source_hint`, or a dead / unplaced giver. Filed where the card was seen; **names X by title** (the only source allowed to); the giver is not revealed; badge «не знаю где».
- **Upgrade:** a later post near the real giver, or an unlock push, upgrades the row to `knows` with `change_kind='where'`. `hide_source_hint` quests pass `record_seen_in`, `record_notified`, the markers and the journal only when a lead row already exists (`PREFILTER_BASE_SQL` vs `PREFILTER_SQL`).

**Unread state.**
- `quest_leads.changed_at` + `change_kind` (`new|knows|where|ready|missed`) are set by every write or upgrade. `change_kind` comes first in the SET, because MySQL evaluates assignments left to right and the CASE must see the old `source`.
- `ready` comes from `record_notified` for an already-known quest. `missed` comes from `mark_missed` on the world close (`close_turn_in`, `_close_target_gone`; a SAVEPOINT; only for characters without a `character_quests` row). Taking a quest writes no stamp.
- New table `quest_lead_reads(character_id PK, seen_at)`, folded into the unreleased migration 086 with schema-checked `add_column` / `create_table`. Unread = `changed_at > seen_at` among non-hidden rows.
- Journal entries gain `hint`, `unread`, `change_kind`, `change_note`; locations, regions and `counts` gain `unread`.
- New endpoints, both JWT + owner: `GET /locations/quest-leads/unread` → `{character_id, unread}` and `POST /locations/quest-leads/read` `{character_id}`.

**Notification (`quest_lead_notify.py`).**
- Writers call `schedule([cid])`, which opens one in-process window per character (60 s; single uvicorn worker).
- When the window fires, `send` counts the stamps inside the window **from the DB**, so a rolled-back write sends nothing.
- It publishes «В записной книжке N новых записей и M обновлений» with Russian plurals, category `leads` (new configurable category in notification-service, JSON prefs, no migration), WS `quest_update` with `kind:'leads'`. The bell opens `/profile?tab=quests&view=leads`.
- **Limitations:**
  - a restart drops an open window;
  - «missed» fires only on the world close (no cron for a dead NPC or a deactivated quest);
  - «рано → доступно» only via the unlock push (no level-up hook).

**Frontend.**
- The «Зацепки (N)» pill counter is refreshed on mount and on `QUEST_UPDATED_EVENT`. `?view=leads` opens the tab.
- In the notebook:
  - a block «Новое с прошлого раза» at the top;
  - a gold corner tag «новое» / «обновлено» plus the change line;
  - collapsible regions showing «· N новых» even when collapsed;
  - a «Только новое» filter and an «Отметить всё прочитанным» button.
- Opening the notebook marks it read on the server after 1.5 s (`MARK_READ_DELAY_MS`), so a profile that remounts while loading does not swallow the highlights. The highlights stay in component state until the player leaves the tab.
- Hint icons: ClipboardList for A, FileQuestion for B.

### 3.16 Stage 2 as built (deltas from §3.10, owner-approved 2026-12-19)

- **No migration.** `quests.lead_hint` moves to stage 3 (the gist reads `getattr(q, 'lead_hint', None)`, so stage 3 only adds the column). `npc_ai_replies.rumour_quest_id` is not added: the lead row itself (`source='rumour'`, `source_npc_id`) is the record.
- **Tag** is `[зацепка N]` (not `[слух N]`), and **N is the quest id**, which the `<слухи>` block prints. `split_rumour_tag` strips every occurrence wherever it stands and keeps the first id. `split_tags` then strips `[задание N]` from the last line, so the two tags may come in either order. `validate` runs on the cleaned text, and its bracket message names both tags. The id is valid only if it is in THIS reply's list (`NpcAiContext.rumour_for`); anything else is ignored.
- **Cap and order.** `RUMOUR_MAX = 5` (not 3). The order is: not heard yet, then the distance (here 0 / neighbour 1 / region 2), then the quest id. One rumour per giver: the giver's first ready quest. At most `RUMOUR_EVAL_MAX = 60` candidates per reply, in `_quest_cards` batches of 20.
- **Radius.** For guards and innkeepers, `region_location_ids(session, region_id)` does two reads (`Locations`, `Districts`) plus an in-memory parent walk, mirroring `SQL_RESOLVE_LOCATION`. It avoids a recursive query per location.
- **Scope.** Only NPC quests are rumours. Boards and finds are excluded: a find's spot must not be told. A prisoner gets no rumours, because nothing outside the prison is takeable. A refused character (the NPC's reputation gate) gets no block entries and no lead.
- **Gist.** `rumour_gist(title, description, hint)` takes the hint, or else the description's first sentence. It strips HTML, cuts out the title (word-bounded, case-insensitive), drops empty quotes and clips at 160 characters. Fewer than 12 characters left gives ''. The line reads «… ищет помощи. Суть, своими словами: …». In the live check the model called the old «: gist» line a quest name, so the RULES now say the «Суть» is a retelling, not a name.
- **RULES** (the non-editable block, because the prod style text overrides STYLE): `<слухи>` is added to the known blocks. The NPC may send the player to people or work only from `<слухи>` and its own quests, and must never invent other workers or jobs. At most one rumour per post, only when the talk is about work, news or the surroundings. The «Суть» is not a title. The `[зацепка N]` line closes the post. The purpose hint `quests` allows one rumour from the block.
- **Lead write.** `npc_ai._record_rumour_lead` runs after the reply is published, in its own session and best-effort. It calls `quest_leads.record_rumour`: a prefilter re-check, then `upsert_leads(heard, rumour, source_npc_id = teller)`. It never changes an existing row. Then `quest_lead_notify.schedule`.
- **Journal text.** New pools `rumour` / `rumour_early` (8 + 8, m/f/neutral). They name the teller (`{who}`, the teller's current location `{where}`) and the giver (`{npc}`, `{loc}`). Teller verbs are in the present tense. The record is filed under the giver's location.
- **«Рано» by lock kind (stage-1 leftover).** `gate_details` → `GateDetail(status, lock)`. `lock_kind(card, npc_gate)` returns:
  - `faction` when the lock text is not the requirements' (the faction gate comes first);
  - `reputation` for the NPC gate or a `reputation_tier` requirement;
  - `fame`, then `level`, else `other` (chain kinds and the party leader are ignored).
  `level` or unknown keeps the old experience-worded pools. The other kinds render as `EARLY_HEADS[record kind]` (4 each, lock-neutral) + `EARLY_WHY[lock]` (8 each). `gate_statuses` stays a thin wrapper for the old callers.
- **Innkeeper.** There is no allow-list anywhere (character-service `npc_role` is `String(50)`, and the admin forms take free strings). The role was added to `ROLE_LABELS` («трактирщик»), to frontend `NPC_ROLES` / `NPC_ROLE_ICONS` (🍺), to `RUMOUR_REGION_ROLES` and to the «seen» role flavour in the lead texts. The reputation kill weight falls back to `*` (−150, like the peaceful roles); no seed row is needed.
- **Not done (by design):** the §3.10 idea «`[задание N]` writes seen/knows». The player's own post in that location already wrote `knows` through source 1.

### 3.17 Stage 3 as built (letters and after-quest hints, migration 090)

- **Migration `090_quest_lead_letters`** (down `089_quest_escorts`): `quests.lead_hint` TEXT, `lead_letter` TEXT, `lead_letter_trigger` JSON (all NULL); `quest_after_leads(quest_id, lead_quest_id)` PK both, `ix_qal_lead`, FKs `fk_qal_quest` / `fk_qal_lead` CASCADE; `quest_letters_sent(character_id, quest_id)` PK, `seal_name`, `sent_at`, `opened_at`, `opened_post_id`, `ix_qls_quest`, `ix_qls_post`, `fk_qls_quest` CASCADE. Schema-checked and idempotent; indexes are declared with the tables (before the FKs).
- **Module `quest_letters.py`.** Content validation and storage; sending; reading; opening.
- **Who gets a letter.** Only NPC / board, standard, source not hidden; `eligible_quests(include_early=True)` (identity locks = never, chain-only excluded, «рано» allowed); not held.
- **Triggers.** `enter_region` / `reach_level` / `complete_quest`. They are checked lazily on arrival (`notify_discoveries`), after a turn-in (`notify_unlocks`) and when the notebook opens (`GET /quest-leads`). A letter that is not eligible yet is not claimed and may go out later.
- **Exactly once.** `INSERT IGNORE` into `quest_letters_sent` with rowcount as the claim. The seal (NPC name, or the board customer / name) is a snapshot at sending.
- **Sealed.** The lead is `heard` / `letter`; the journal entry is «Запечатанное письмо от X» with no NPC, place, gist or note, grouped as «Письма» → «Запечатанные». Notification kind `letter`, «Вам письмо от X».
- **Opening.** Post body field `open_letter_quest_id` on `/posts/` and `/{loc}/move_and_post`.
  - `check_sealed`: 400 «Запечатанное письмо не найдено» / 409 «Это письмо уже вскрыто», before anything is spent.
  - It adds 300 to the post's symbol budget (the same rule as a skill).
  - `crud.create_post(before_commit=…)` runs `UPDATE … WHERE opened_at IS NULL` inside the post's transaction (lost race = 409, the post is rolled back).
  - The lead upgrade to `knows` runs in a SAVEPOINT (its failure never fails the post).
  - `letter_marks` are added on the post response and both feeds.
- **After-quest hints.** `quest_after_leads` writes `knows` / `after_quest` / `source_quest_id` after the turn-in (include_early), then schedules the batched notice.
- **Routes.**
  - `GET /locations/quest-letters`, `GET /locations/quest-leads/{id}/letter` (owner-only; text null while sealed).
  - `PUT /locations/admin/quests/lead-content` (staff, ≤200 items, one transaction, errors «Задание #N: …»).
  - The quest create/update/read gain `lead_hint`, `lead_letter`, `lead_letter_trigger`, `after_lead_quest_ids`.

## 4. Tasks (filled by Architect — in English)

Stage 1 only. Stages 2–3 get their own task breakdown when they start (the design is in §3.10). **No task may commit or push** (the user commits at the end).

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 | Migration `086_quest_leads` (DDL §3.1, schema-checked idempotent upgrade, the FK index created before the FK, downgrade drops the table) + `models.QuestLead`. Re-pin the head in the 7 test files listed in §2.11 to `086_quest_leads`. | Backend Developer | DONE | `app/alembic/versions/086_quest_leads.py`, `app/models.py`, `app/tests/test_courier_quests.py`, `test_customs_posts.py`, `test_pirate_havens.py`, `test_quest_fail_party_foundation.py`, `test_quest_new_objectives.py`, `test_quest_riddles_qa.py`, `test_quest_shadow.py` | — | revision id ≤ 32 chars; single head = `086_quest_leads`; `alembic upgrade head` succeeds in the dev container and runs again cleanly; `py_compile` OK; the existing head tests pass |
| 2 | Core module `quest_leads.py`: constants, `upsert_leads` (INSERT IGNORE + upgrade UPDATE, no commit), `eligible_quests` (§3.2, reusing `_quest_cards`, `requirements_met`, `npc_gate_failure`; the prereq-only rule per Q1), `record_seen` (§3.6 pre-check + predicate + commit, own session), `npc_markers` (§3.3), the journal builder with derived statuses / archive / grouping (§3.1, §3.7), and pin/hide. New `crud.npc_turn_in_marks` (batched twin of `get_npc_turn_in_offers`, which stays unchanged). Pure text module `quest_leads_text.py` (§3.4: gendered triples, NPC pronouns, nominative-safe templates, status notes, never the title). | Backend Developer | DONE | `app/quest_leads.py` (new), `app/quest_leads_text.py` (new), `app/crud.py` | 1 | no gate logic copied (only calls the existing helpers); `_quest_cards` is unchanged; `py_compile` OK |
| 3 | Hooks: source 1 inline in `main.create_new_post` (after all commits, `asyncio.wait_for` 1.5 s, swallow + log; not in `posts/as-npc` or AI replies); source 5 in `quest_sources.dismiss_discovery` (a SAVEPOINT, the same commit, a failure does not break the dismiss); source 6 in `quest_notify.build_unlock_messages` + `build_discovery_messages` (unlock → `unlock`, discovered → `find`; commit before return; try/except so notifications still go out). | Backend Developer | DONE | `app/main.py`, `app/quest_sources.py`, `app/quest_notify.py` | 2 | the post / dismiss / notification responses and payloads are unchanged; a post still returns 200 when the hook raises or times out; `py_compile` OK |
| 4 | Endpoints + schemas (§3.7): `GET /locations/{location_id}/npc-markers` (prisoner rule via `_prison_locations`), `GET /locations/quest-leads`, `PATCH /locations/quest-leads/{quest_id}`, `GET /locations/admin/quest-leads/{character_id}` (`quests:progress`). Auth + ownership on the player routes, Russian errors. Register the routes so `/locations/quest-leads` does not collide with `/{location_id}/…` patterns (declare them before the catch-all routes). Update `docs/services/locations-service.md` (table, endpoints, hooks). | Backend Developer | DONE | `app/main.py`, `app/schemas.py`, `docs/services/locations-service.md` | 2 | the contracts match §3.7 exactly; 401 / 403 / 404 / 422 behave as specified; the response never contains a quest title (except the admin route); `py_compile` OK; manual curl in the dev stack returns the expected JSON |
| 5 | Frontend markers: `types/questLeads.ts`, `api/questLeads.ts`; `LocationPage.tsx` markers state + fetch (on load, after own post, on `QUEST_UPDATED_EVENT` debounced) + a toast on error; the `PlayersSection.tsx` `NpcCard` badge (priority gold «?» > «!» > grey «?», tooltips / aria) + a gold dot on the «НПС» tab. Tailwind only, no `React.FC`, works at 360 px. | Frontend Developer | DONE | `src/types/questLeads.ts` (new), `src/api/questLeads.ts` (new), `src/components/pages/LocationPage/LocationPage.tsx`, `src/components/pages/LocationPage/PlayersSection.tsx` | 4 | `npx tsc --noEmit` and `npm run build` pass (inside Docker); badges show correctly at 360 px and on desktop; an API error is shown to the player |
| 6 | Frontend journal «Зацепки»: a 4th `VIEWS` pill in `QuestsTab.tsx`; new `QuestLeadsPanel.tsx` (PanelShell + FilterChips views with counts; one `book-page` notebook sheet; region / location grouping; source icons; early / taken / missed styling with `lore-badge*`; pin / hide / restore with ≥ 36 px targets; Loading / Error(retry) / Empty states; PATCH errors in a toast; reload on `QUEST_UPDATED_EVENT`). | Frontend Developer | DONE | `src/components/ProfilePage/QuestsTab/QuestsTab.tsx`, `src/components/ProfilePage/QuestsTab/QuestLeadsPanel.tsx` (new) | 4, 5 (shares types/api) | `tsc` and `build` pass; works at 360 px (no horizontal overflow, buttons wrap); follows design-system §16 and §18; no dark-UI chips on the parchment |
| 7 | Backend tests (pytest, house fixtures): **migration** (revision ≤ 32, down_revision, FK backing index before the FK, single head); **eligibility** (repeatable / daily / weekly excluded; `hide_source_hint` excluded; secret faction excluded for a non-member and included for a member; world-closed / dead-target excluded; held or completed excluded; level-locked → early lead; prereq-only lock → no lead; item / personal never); **source 1** (a post creates `knows`/`seen` leads; the second post is a no-op; NPC posts and AI replies create none; the post returns 200 when the hook raises or times out; staff posting outside their location creates none); **source 5** (dismiss creates `find`; the dismiss still works when the lead write fails); **source 6** (unlock → `unlock` lead; discovered → `find` lead; notifications still sent when the lead write fails); **markers** («!» only for `knows` + ready; none for `heard` or early; one badge for several quests; «?» ready / pending incl. daily; jailed outside the prison → []; inside the prison → markers; 401 / 403 / 404); **journal** (derived taken / missed for a dead NPC, an unplaced NPC, world closed, an inactive quest; a faction-hidden quest is not listed; archive after 14 / 7 days, pinned never archived; the hidden view; gendered text male / female / genderless; **the title never in any text or field**; grouping and order); **PATCH** (pin / hide / restore; 404 for a foreign or missing lead; 422 for an empty body or a bad `view`); **admin** route permission (403 without `quests:progress`); **security** (a SQL-injection string in query params → 422 / no effect; a foreign character → 403). | QA Test | DONE | `app/tests/test_quest_leads.py` (new), `app/tests/test_quest_leads_routes.py` (new), `app/tests/test_quest_leads_text.py` (new) | 1, 2, 3, 4 | all new tests pass in the locations-service container; the full locations-service suite stays green (incl. the re-pinned head tests); each locations test finishes under the CI 30 s per-test limit |
| 7a | Owner additions (§3.15): varied texts; source 7 «подсказка из условия» (A/B); unread state (`changed_at`/`change_kind`, `quest_lead_reads`, unread/read endpoints); batched `leads` notification; frontend counter / highlights / filters; notification-service category `leads`. Tests in `test_quest_leads_hints.py`, `test_quest_leads_text.py`, migration tests, notification-service preference tests. | Backend + Frontend Developer, QA Test | DONE | `app/quest_leads.py`, `app/quest_leads_text.py`, `app/quest_lead_notify.py` (new), `app/quest_world.py`, `app/quest_sources.py`, `app/quest_notify.py`, `app/main.py`, `app/schemas.py`, `app/models.py`, `086_quest_leads.py`, notification-service `notification_categories.py`, frontend `QuestLeadsPanel.tsx`, `QuestsTab.tsx`, `useWebSocket.ts`, `NotificationsTab.tsx`, `notificationSlice.ts`, `types/questLeads.ts`, `api/questLeads.ts` | 1–7 | as in the owner's brief; all tests green; tsc / build pass; live check |
| 8 | Review: code vs §3 (no duplicated gate logic, `_quest_cards` untouched, hooks best-effort, no title leak); run `py_compile`, pytest, `tsc`, `build`; live check in the dev stack: post in a location with an NPC quest → «!» appears, «?» on the hand-in NPC, «Пройти мимо» → a find lead, the «Зацепки» tab at 360 px and on desktop, pin / hide; zero console errors. | Reviewer | DONE (PASS) | — | 1–7 | PASS only with the automated checks plus the live verification recorded in section 5 |


**Stage 2 tasks (2026-12-19).** No task may commit or push.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 9 | Rumour candidates + gist + record (`rumour_candidates`, `region_location_ids`, `rumour_gist`, `record_rumour`); `lock_kind` / `gate_details`; journal renders rumours + lock-kind «рано» | Backend Developer | DONE | `app/quest_leads.py` | — | shared gates reused, no copy; `py_compile` OK |
| 10 | Texts: rumour pools 8+8, `EARLY_HEADS` / `EARLY_WHY`, innkeeper flavour; `lead_text` / `hint_text` take `lock_kind` / teller | Backend Developer | DONE | `app/quest_leads_text.py` | — | ≥ 8 wordings, gendered, never the title |
| 11 | AI pipeline: `<слухи>` block, `[зацепка N]` parse/validate/strip, lead write + notification, RULES / purpose hint / `ROLE_LABELS` | Backend Developer | DONE | `app/npc_ai.py`, `app/npc_ai_context.py`, `app/npc_ai_prompts.py` | 9 | rule in the non-editable RULES; invalid id ignored; a failure never breaks the reply |
| 12 | Innkeeper role in the frontend constants | Frontend Developer | DONE | `src/constants/npc.ts` | — | `tsc` + `build` pass |
| 13 | Tests | QA Test | DONE | `tests/test_quest_leads_rumours.py`, `tests/test_npc_ai_rumours.py`, `tests/test_quest_leads_post.py` (guard narrowed), character-service `tests/test_npc_subrace_preset.py` | 9–12 | full suites green |

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-19 — verdict: PASS

**Scope read:** the whole diff (locations-service `quest_leads.py`, `quest_leads_text.py`, `quest_lead_notify.py`, `086_quest_leads.py`, hooks in `main.py` / `quest_sources.py` / `quest_notify.py` / `quest_world.py`, `crud.npc_turn_in_marks`, schemas, test re-pins; notification-service category; frontend `LocationPage`, `PlayersSection`, `QuestsTab`, `QuestLeadsPanel`, `useWebSocket`, `NotificationsTab`, `notificationSlice`, `types/api questLeads`).

**Findings and checks**
- Migration: revision `086_quest_leads` (15 chars ≤ 32), down `085_npc_ai_custom_style`, FK index created with the table before the FK, schema-checked steps, downgrade drops both tables. Seven head pins moved to 086. Live DB is at 086.
- Gate logic is not duplicated: `eligible_quests` / `gate_statuses` call `_quest_cards`, `requirements_met`, `npc_gate_failure`; `_quest_cards` untouched. Chain-only locks produce no lead (verified live: 990019 with prereq 990018 gives `chain`, no row).
- Repeatables: the «!» and every lead source filter `quest_type = 'standard'`; «?» covers all types (Q2), as agreed.
- Faction: secret-faction quests are dropped by `_quest_cards`; source 7 skips all faction quests; the journal hides a lead whose faction gate became hidden.
- `hide_source_hint`: no lead unless a row already exists (source 7 B → upgrade path), consistent in seen / notified / markers / journal.
- Title: only in source-7 variant B and the admin route; markers, notification text, every other template are title-free (tests + live).
- Prisoner (FEAT-248): markers are `[]` outside the prison set; hooks only fire where the character actually stands.
- Security: every player route uses JWT + `verify_character_ownership`; admin route `require_permission("quests:progress")`; all SQL parameterised (f-strings only interpolate module constants and `_in_params` placeholders); lead text is rendered by React as text (no `dangerouslySetInnerHTML`) — no XSS.
- Performance: post hook = one indexed pre-check, bounded by 1.5 s `wait_for`; markers = 2 queries in the common case + one `_quest_cards` batch only for known quests here. No N+1 except `npc_gate_failure` per distinct giver and `location_region` per distinct journal location (both bounded, acceptable).
- notification-service: new configurable category `leads` (String(20) column, JSON prefs — no migration); 2 tests added; consumer filtering verified by tests.
- Frontend rules: TS only, no `React.FC`, Tailwind only (no SCSS touched), design-system classes (`book-page`, `lore-*`, `chip-outline`, PanelShell/FilterChips/…), 36 px touch targets, Russian texts. WS: `quest_update` with `kind: 'leads'` dispatches `QUEST_UPDATED_EVENT` (notebook + counter + markers refresh) and the bell links to `/profile?tab=quests&view=leads`.

**Fixed during review**
1. **Same-NPC source-7 text** (the known rough edge «Петя: … подсказали, кому: Петя (Холм Эха)»): new pools `_HINT_A_SAME` / `_HINT_A_SAME_EARLY` (8 + 8 wordings, m/f/neutral, NPC referred back with «у него / неё / этого жителя же»), `hint_text(..., same_giver, npc_sex)`, chosen in `_journal_views` when `source_npc_id == giver`. Live: «Холм Эха, Петя: «сперва помоги с делом попроще» — и это дело у него же.» Tests: +8 in `test_quest_leads_text.py` (name once, no target, no title, pronoun by NPC sex, ignored for B / without a seen NPC; pools ≥ 8, gender mirror rules).
2. **`QuestsTab`: `?view=leads` while the profile is already open** — the view was read only in the `useState` initializer, so a bell click on an open profile did not switch to «Зацепки». Added a sync effect on the `view` query param (verified live via history change).
3. **`QuestsTab`: the unread counter swallowed errors silently** (CLAUDE.md «Frontend Error Display»). Now one toast «Не удалось проверить новые зацепки» per failure streak.

#### Automated Check Results
- [x] `py_compile` (all changed locations-service files, migration, notification_categories) — PASS
- [x] `pytest` locations-service (`--asyncio-mode=auto`, as in CI) — PASS (6453 passed, 9 skipped, 0 failed; 27 min). Text tests alone: 189 passed (181 + 8 new).
- [x] `pytest` notification-service — PASS (351 passed)
- [x] `npx tsc --noEmit` (frontend container) — PASS (0 errors)
- [x] `npm run build` (`vite build`, to a temp outDir in the container) — PASS
- [x] Live verification — PASS

#### Live Verification Results (localhost, Аэлис 761, Холм Эха 197, NPC Петя 33)
- Source 7: with a temporary prereq 990026 → 990053 (both Петя's), viewing Петя's list wrote one `heard/hint` row (A, same-NPC text); a second view — no duplicate (≈100–130 ms per list request).
- Post via the UI → «!» on Петя and a gold dot on the «НПС» pill right after «Пост отправлен»; the hint row upgraded to `knows` (`where`, «теперь ясно, куда идти»); faction-locked 9116 got an «рано» entry; markers endpoint `offer: true`.
- «?»: temporarily set 990017 (active) to hand in at Петя → grey «?» (pending, no dot); objectives temporarily completed → gold «?» + dot, refreshed by `quest-updated` without a reload.
- Notification: one «В записной книжке 1 новая запись и 1 обновление», category `leads`, ~60 s after the first write.
- «Зацепки» tab: counter «Зацепки 2», «Новое с прошлого раза» with «обновлено / новое» tags, region «Мэттанхейм · 2 новые», auto mark-read (unread → 0), pin/unpin PATCH OK; 401 without token, 404 for an unknown location; admin route 200.
- 360 px (iframe at 341 px content width): NPC card badge and the notebook fit, `scrollWidth == clientWidth` (no horizontal scroll). Desktop layout OK.
- Console errors: NONE.
- Local DB restored: temp prereq / turn-in / objective progress reverted; the test post, lead rows, read row and the notification deleted (only the post's XP/stat side effects on Аэлис remain).

**Remaining risks (not blockers)**
- «рано» wordings speak of experience/level («набраться опыта», «окрепну») even when the lock is a faction rank or reputation — slightly misleading; consider lock-specific pools in stage 2.
- The NPC list of a location includes mobs (`is_npc = 1`), so the markers / seen queries carry ~200 ids in `IN (...)` at Холм Эха — fine today; filter `npc_role <> 'mob'` if locations grow.
- The post hook re-evaluates «forever unavailable» candidates (chain-only, cooldown, final failure) on every post in that location (bounded by 1.5 s; typically a few ms).
- Cancelling the hook at the 1.5 s timeout mid-query relies on SQLAlchemy invalidating the aiomysql connection.
- Notification window lives in process memory (restart loses it); orphan rows on character deletion (same as discoveries).

### Review #2 (stage 2 «слухи от ИИ-жителей») — 2026-12-19 — verdict: PASS

No code changes were needed on review. One unrelated flaky test was added to `docs/ISSUES.md` (LOW, `test_houses.py::test_bath_rights_and_a_failed_recovery`).

**Code review findings**
- **Eligibility reuses stage 1, no copy.** `rumour_candidates` = SQL candidate query (`PREFILTER_SQL` incl. `hide_source_hint = 0`, `quest_type = 'standard'` → repeatables out; `q.npc_id <> :speaker`; `knows` rows and held/completed `character_quests` out) → `load_lead_quests` (gone filter) → `eligible_quests(include_early=False)` → `gate_details` → `_quest_cards` + `requirements_met` + `npc_gate_failure`. Secret faction quests drop out of `_quest_cards`; rank/membership locks are `early` → not a rumour. Radius: here + `LocationNeighbors`; `RUMOUR_REGION_ROLES = {guard, innkeeper}` adds the region via `region_location_ids` (2 reads + in-memory walk). Cap 5, one per giver, eval capped at 60. Prisoners and refused characters get none. Tests cover each exclusion (`TestRumourEligibility`, 17 cases).
- **Title leaks.** `rumour_gist` strips the title (word-bounded, case-insensitive) and returns '' if it survives; lead texts have no `{title}` slot except source-7 variant B (by design). The block reads «ищет помощи. Суть, своими словами: …» and RULES say «Строка «Суть» — пересказ, а не название». Live run below: the model retold the gist as speech, no title, no «задание называется».
- **Tags.** `split_rumour_tag` strips every `[зацепка N]` anywhere (also inline), keeps the first id; then `split_quest_tag` (last line) — either order works; `validate` runs on the cleaned text. `ctx.rumour_for` accepts only ids from this reply's list and nothing when `refused`. A player who injects `[зацепка N]` into a post can at most get a `heard` lead for a rumour that was already in the list (no marker, no knowledge upgrade) — harmless. `upsert_leads` never downgrades and a repeated `heard` is a no-op; `record_rumour` re-checks the prefilter.
- **Prompt placement.** The rumour rule sits in non-editable `RULES` (the admin `style_text` replaces only STYLE); `<слухи>` goes into the per-reply user text (static prompt cache untouched), ≤ 5 short lines.
- **Cost.** Measured on dev (Аэлис 761 / Петя 33): `rumour_candidates` = 23 SQL statements, 0.13 s cold / 0.05 s warm; as innkeeper (whole region) 26 statements. The per-giver `npc_gate_failure` is 1 query per distinct giver per chunk (≤ 20) — bounded, no unbounded N+1. It runs once per AI reply in the background task, next to a multi-second model call.
- **Innkeeper.** No allow-list anywhere: character-service `npc_role` is a free `String(50)` with no validator (new test proves the PUT stores it); frontend `NPC_ROLES` feeds both the admin NPC forms and `ReputationRolesTab`; `NPC_ROLE_ICONS` 🍺; `ROLE_LABELS` «трактирщик»; reputation kill weight falls back to `ROLE_FALLBACK` (−150) in both services' identical `reputation_core`; `npc_purposes` / `npc_capabilities` need no entry (no special capability).
- **«Рано» by lock kind.** `lock_kind` is correct because `gate_details` calls `_quest_cards` without `npc_gate_text`, so a `locked_reason` other than the requirements' text can only be the faction gate. Heads are gender-split (м/ж/neutral), reasons are first-person neutral. No «монет»/«медяков»/«Chaldea»/«Халдея» in any pool (the tests assert this).
- **Frontend (`constants/npc.ts`).** Data-only change: no styles, no `React.FC`, TS file — CLAUDE.md rules not affected.

**Minor, not blocking**
- A membership-only faction lock («Только для членов фракции») uses the same `faction` reasons as a rank lock, so a few of them say «нужен чин повыше». In the live run the journal said «Тут нужно стоять во фракции повыше» for a members-only quest.
- The candidate query has no `npc_role <> 'mob'` filter. No mob owns a quest today (0 rows).
- The model may add colour around the rumour (live: «Скажи, что от меня»). The lead is written from the id, not from the text.

#### Automated Check Results
- [x] `py_compile` (5 app modules + 3 test files in locations-service, 1 test file in character-service) — PASS
- [x] `pytest` locations-service, full suite, `--asyncio-mode=auto` — PASS: **6576 passed, 9 skipped**. A first `-x` run stopped on `test_houses.py::test_bath_rights_and_a_failed_recovery`, which passes alone and in the full rerun; this is unrelated flakiness, logged in ISSUES.md.
- [x] `pytest` character-service, full suite, `--asyncio-mode=auto` — PASS: **11688 passed, 2 skipped**
- [x] `npx tsc --noEmit` (frontend container) — PASS
- [x] `npm run build` (frontend container) — PASS
- [x] Live verification — PASS

#### Live Verification Results (localhost, Аэлис 761 → Петя 33 at Холм Эха 197, model `claude-haiku-5-5`)
- Temporary setup: `LocationNeighbors` row 197→453 (Лагерь Теней); quest 990053 moved to Дастин Дурлэ (63) with a meaningful description. Before the move, 990019 (chain-locked), 990026 and 990020 (chain), and 9116 (faction) were correctly not rumours.
- `<слухи>` built: one line, `[зацепка 990053] Дастин Дурлэ — Лагерь Теней (по соседству) …`, gist without the title.
- One `npc_dialogue` post (purpose `chat`, asked about news/work): 1 reply + 1 memory rewrite = 2 model calls, $0.0019, no retry. The reply retold the wolves/shepherds rumour, named Дастин and Лагерь Теней, **no title, no tag left in the post**.
- `quest_leads`: 990053 `heard` / `rumour`, `source_npc_id = 33`, filed under 453. Journal text: «Холм Эха. Петя советует наведаться: Лагерь Теней, Дастин Дурлэ — там есть работа.» The post hook also wrote 9116 `seen` early with the faction reason.
- Notifications: «Петя отвечает вам в «Холм Эха»» (world) and, ~50 s later, «В записной книжке 2 новые записи» (category `leads`).
- Console errors on `/location/197`: none.
- Revert done by exact ids: posts 999522/999523, `npc_ai_replies` 11, `post_npc_purposes` 7, `action_gates` 257, both `quest_leads` rows, notifications 1560/1561, `character_logs` 885, XP 1219→1212, `total_posts` 19→18, `npc_ai_spend` back to $0.007349 / 10 calls, memory row 1 restored from a dump, quest 990053 npc/description restored, neighbour row 13101 deleted. A re-query showed every counter back to its pre-test value.

### Review #3 (stage 3 «письма и подсказки после сдачи») — 2026-12-20 — verdict: PASS

**Scope read:** the whole uncommitted diff: migration `090_quest_lead_letters`, `quest_letters.py` (new), hooks in `main.py` (`/posts/`, `/{loc}/move_and_post`, `GET /quest-leads`, new routes), `crud.create_post(before_commit=…)`, feeds `letter_marks`, `quest_notify` (`notify_unlocks` / `notify_discoveries` / `publish_messages`), `quest_leads` journal (sealed group, gist, letter info), `quest_leads_text`, schemas, test re-pins; frontend `QuestLetterModal`, `QuestLeadContentSection`, `QuestEditor`, `QuestLeadsPanel`, `PostActionsPicker`, `PostCreateForm`, `PostCard`, `LocationPage`, `useWebSocket`, `types/api questLeads`.

**Findings**
- Migration: revision 22 chars, down `089_quest_escorts`, single head (`alembic heads` = `090_quest_lead_letters`, live DB at head). Backing indexes are declared with the tables before the FKs (`ix_qal_lead`, `ix_qls_quest`), schema-checked steps, downgrade drops both tables and the three columns. Every head-pinned test moved to 090; `test_quest_escort` keeps its own revision assert and its head assert moved to 090.
- Exactly-once: `INSERT IGNORE` claim + `rowcount == 1`, lead + notification only for the winner, one commit per check. Triggers: arrivals (`notify_discoveries`), turn-in (`notify_unlocks` → `after_completion`), notebook open (lazy `reach_level` / current region). Eligibility reuses `eligible_quests(include_early=True)` — identity locks are `never` (no letter), chain-only / held / faction-hidden excluded, «рано» allowed. An ineligible letter is not claimed.
- Sealed text never leaves the server before opening: `letters_of` has no text, `letter_view` returns `text: null` while sealed, the journal entry of a sealed letter has no NPC / place / gist / status note and sits in «Письма → Запечатанные», the notification is «Вам письмо от X», `letter_marks` carry only the seal + plate, `lead_letter` is read nowhere else (rumour context uses `lead_hint` only); `QuestRead` with `lead_letter` is served only by staff routes. Owner-only via `verify_character_ownership`; a letter the character has not got → 404.
- Opening: `check_sealed` (400 / 409) before anything is spent; `open_in_post` runs `UPDATE … WHERE opened_at IS NULL` inside the post transaction (lost race → 409, post rolled back, skill cost refunded); lead upgrade in a SAVEPOINT. Same on `move_and_post`. Note for the owner: the +300 is counted inside the general 300 minimum (`max(300, Σ)`), exactly like a skill — a post with only «Вскрыть письмо» needs 300 characters, letter + skill 600.
- Bulk `PUT /locations/admin/quests/lead-content`: `get_admin_user` (admin + moderator), the same dependency as `POST/PUT /admin/quests`; ≤ 200 items, unique ids, length limits (hint 300 / letter 4000 / after ≤ 10), one transaction (`get_db` never commits on error). Verified live: an invalid 2nd item → 422 «Задание #990069: …», the 1st item unchanged.
- XSS: the letter text is stored as is and rendered by React as a text node (`whitespace-pre-line`), no `dangerouslySetInnerHTML` in the new code. Live: a `<script>` / `<img onerror>` letter displayed as plain text, no dialog.
- Frontend: Tailwind only, no `React.FC`, `.tsx`, design-system classes (`book-page`, `lore-*`, `chip-outline`, `input-underline`), wrapping chips / `break-words` / `max-w-full` for 360 px (the Chrome window could not be resized in this session — mobile checked by code only). Errors: letters fetch → toast, modal → `ErrorState` with retry, editor validation toasts — all Russian. Bell click on kind `letter` → «Зацепки».
- **Fixed by reviewer (small):** after opening, the unread note of the letter entry was drawn from the `knows` pool and could say «увидела своими глазами». Added a `letter` change-note pool («прочитала письмо» / «вскрыла печать» / «письмо прочитано», gendered) used by the journal for an opened letter's `knows` change (`quest_leads.py`, `quest_leads_text.py`); tests: the pool joins the change-note variety test, `test_open_in_a_post` asserts the note, the verb list of the mirror test gained «прочитал / вскрыл».
- Minor, not fixed: the sealed-letter JSON still carries `status` (ready / early) — the UI does not show it; the fallback seal reads «печатью «неизвестного отправителя»». Acceptable.

**Checks**
- `py_compile` of every changed backend file — OK.
- Full locations-service suite (`--asyncio-mode=auto`, in the container): 7109 passed, 9 skipped, 0 failed (35 min; run on the developer's code, the reviewer fix was then re-checked by the affected files).
- After the reviewer fix: `test_quest_leads_text.py`, `test_quest_letters*.py`, `test_quest_leads.py`, `test_quest_leads_hints.py` — all green (261 + 427 incl. the fixed ones).
- Frontend (container): `npx tsc --noEmit` — 0 errors; `vite build` to a temp outDir — built OK (dist untouched).

#### Live Verification Results (localhost, Аэлис 761, admin user)
- Temporary quest 999957 (Дастин Дурлэ 63, Лагерь Теней 453) created through `POST /admin/quests` with a letter + `reach_level 1`.
- Opening «Зацепки» sent the letter: `quest_letters_sent` row, lead `heard/letter`, notification «Вам письмо от Дастин Дурлэ»; the notebook showed «Письма → Запечатанные — Запечатанное письмо от Дастин Дурлэ» + «запечатано»; the modal showed only the seal and how to open it; `GET …/letter` → `text: null`.
- Post at Холм Эха 197 with the «Вскрыть письмо — печать «Дастин Дурлэ»» chip (300 симв.) → `opened_post_id` set, lead `knows/letter`; under the post the plate «вскрыла письмо с печатью «Дастин Дурлэ»». Anonymous `GET /locations/197/client/details` and `/posts/latest` contain the plate, never the letter text.
- The letter then read in the notebook modal (text shown as plain text); `GET /locations/453/npc-markers` → «!» on NPC 63.
- After-quest: temporary quest 999958 set as «после сдачи даёт зацепки» of the completed 990093 (bulk endpoint); `quest_notify.notify_unlocks(761, 990093)` (the turn-in hook) wrote `knows / after_quest / source_quest_id 990093`.
- Console errors: none.
- Cleanup: quests 999957 / 999958 deleted via the admin API (cascade removed letters, after-leads, their leads), post 999526 deleted, the `seen` lead 9116 it created removed, `post_seq` back to 11, notifications 1645 / 1646 deleted. Not reverted: the post's regular XP award (Аэлис went 5 → 6, normal post XP, not part of this feature). Tab closed.

## 6. Logging (all agents — in Russian)

[LOG] 2026-12-19 — PM: фича создана, бриф согласован с владельцем.
[LOG] 2026-12-19 — Analyst/Architect: анализ кода завершён, спроектированы все три этапа; для этапа 1 расписано 8 задач и 4 API-контракта, новая таблица quest_leads (миграция 086_quest_leads), 8 открытых вопросов к владельцу.
[LOG] 2026-12-19 — PM: владелец ответил на все 8 вопросов «по рекомендациям»; ответы записаны в разделе 1 и в §3.14.
[LOG] 2026-12-19 — Backend Dev: миграция 086_quest_leads и модель QuestLead; миграция применена в dev, повторный upgrade и downgrade/upgrade чистые; голова перезакреплена в 7 тестах.
[LOG] 2026-12-19 — Backend Dev: модули quest_leads.py и quest_leads_text.py; проверки доступности переиспользуют _quest_cards / requirements_met / npc_gate_failure, сами правила не копировались; добавлен crud.npc_turn_in_marks (get_npc_turn_in_offers не тронут).
[LOG] 2026-12-19 — Backend Dev: хуки источников 1/5/6 и 4 эндпоинта. ОТКЛОНЕНИЕ от дизайна: фронтенд пишет посты через move_and_post, а не /posts/, поэтому хук «пост» стоит в обоих (в move_and_post — по локации назначения); quick_move (системный пост) намеренно без хука.
[LOG] 2026-12-19 — Backend Dev: общая SQLite-фикстура quest219_sqlite.py дополнена (колонка characters.sex, таблица quest_leads); в conftest хук поста выключен по умолчанию (иначе он ходил бы в настоящую MySQL), включается маркером real_quest_leads.
[LOG] 2026-12-19 — Frontend Dev: метки «!»/«?» на карточках НПС и золотая точка на вкладке «НПС»; вкладка «Зацепки» в журнале заданий (блокнот на пергаменте, закрепить/скрыть/вернуть, ошибки — тостом); tsc и build проходят; вёрстка на 360 px поправлена по живой проверке (иконка источника в строку с текстом).
[LOG] 2026-12-19 — QA: 4 новых файла тестов — 222 теста (текст 98, ядро 74, роуты 42, хук поста 8; после доработки текстов — 277), включая безопасность (чужой персонаж 403, без токена 401, SQL-подобные строки 422, XSS-текст отдаётся как есть, название задания в ответах не встречается).
[LOG] 2026-12-19 — Backend/Frontend Dev: живая проверка на localhost (Аэлис, Холм Эха): пост → «!» на Пете за ~0,4 с, «Пройти мимо» → находка, в «Зацепках» 3 записи с верным родом, «рано» на задании не по уровню; закрепление работает; чужой персонаж 403, неверная локация 404; ошибок в консоли нет. Статус → REVIEW.
[LOG] 2026-12-19 — Backend Dev: новое требование владельца — разнообразие текстов. В quest_leads_text.py на каждую связку источник × состояние по 8 формулировок (м/ж/нейтральная форма у каждой), заметки «взялась»/«опоздала» тоже по 8; выбор стабильный — crc32(персонаж:задание:источник); для «увидел жителя» добавлены по 3 формулировки на роль (стража, торговцы, знать, мудрецы, жрецы, кузнецы, наёмники, барды) — роль берётся из той же выборки, без новых запросов. Весть «рано» теперь со своими формулировками (раньше брала текст «увидел»). Колонка characters.npc_role добавляется автофикстурой в двух файлах тестов зацепок (в общей фикстуре она ломала test_region_quests, который добавляет её сам). Тесты текста: 98 → 153 (детерминизм, разброс, род, именительный падеж, нет названия, нет «монет»/«Халдеи»).
[LOG] 2026-12-19 — QA: полный прогон locations-service выявил флейк test_quest_branches (порядок записей истории по секундам, к зацепкам не относится) — добавлен в ISSUES.md (LOW).
[LOG] 2026-12-19 — Backend Dev: источник 7 «подсказка из условия». Просмотр закрытой карточки (список жителя, доски локации, доска) с невыполненным «задание «X»» пишет «слышал» на X. Вариант A — указывает на настоящего выдающего, без названия. Вариант B (источник скрыт / выдающий погиб) — называет X по названию, «где взять — не знаю», подшит туда, где видели карточку, повышается, когда персонаж узнаёт настоящий источник. Не пишется для фракционных, повторяемых, закрытых, взятых, находок (чтобы не раскрывать место), предметных и личных заданий, а также для заданий, закрытых только цепочкой. Пишется только для своего персонажа.
[LOG] 2026-12-19 — Backend Dev: непрочитанное и уведомления. У записи есть отметка изменения (новое / знаю / узнала где / можно браться / опоздала), отдельная таблица quest_lead_reads хранит «когда открывал»; миграция 086 дополнена на месте (не выпущена). Эндпоинты unread/read с проверкой владельца. Пакетное уведомление «В записной книжке …» раз в минуту на персонажа, новая настраиваемая категория «Зацепки» в notification-service. «Опоздала» — при закрытии задания для мира. Ограничения: смерть жителя и рост уровня отдельного уведомления не дают (без крона), перезапуск сервиса теряет открытое окно.
[LOG] 2026-12-19 — Frontend Dev: счётчик «Зацепки (N)», переход из уведомления сразу во вкладку, блок «Новое с прошлого раза», ярлыки «новое»/«обновлено» со строкой изменения, сворачиваемые края с «· N новых», фильтр «Только новое», кнопка «Отметить всё прочитанным», иконки подсказки A/B и плашка «не знаю где»; категория «Зацепки» в настройках уведомлений. По живой проверке: отметка «прочитано» ставится через 1,5 с, иначе перемонтирование профиля при загрузке съедало подсветку.
[LOG] 2026-12-19 — QA: новый файл test_quest_leads_hints.py (66 тестов: A/B, название только в B, без дублей, повышение B, исключения, владелец, непрочитанное, unread/read 401/403/422, «опоздала», текст уведомления и склонения, окно, взятие не уведомляет); тесты текста 153 → 181; тесты миграции на дополненную 086; notification-service +2 теста на категорию «Зацепки» (351 зелёных).
[LOG] 2026-12-19 — Backend/Frontend Dev: живая проверка на localhost. Карточка Пети с временно добавленной предпосылкой → одна запись A (повторный просмотр без дубля, список 112 мс); с временно скрытым источником → B с названием. Через ~57 с одно уведомление «В записной книжке новая запись» (категория leads); счётчик «Зацепки 1»; подсветка, сворачивание, «Только новое» и «Отметить всё прочитанным» работают; на 360 px без горизонтальной прокрутки; ошибок в консоли нет. Временные данные из локальной БД удалены.

[LOG] 2026-12-19 — Reviewer: ревью этапа 1 — PASS. Исправлено на ревью: отдельные формулировки подсказки A, когда закрытую карточку показывает тот же житель, что выдаёт нужное задание («…и это дело у него же»; +8 тестов); переключение на «Зацепки» по ссылке из уведомления при уже открытом профиле; ошибка счётчика «Зацепки (N)» больше не глотается молча. Проверки: py_compile OK, locations-service 6453 passed / 9 skipped, notification-service 351 passed, tsc и build OK. Живая проверка на localhost (Аэлис, Холм Эха): «!» после поста, серый и золотой «?», точка на вкладке «НПС», уведомление «Зацепки», счётчик и подсветка, 360 px, ошибок в консоли нет; временные данные из локальной БД убраны. Статус REVIEW — ждёт решения владельца о пуше.

[LOG] 2026-12-19 — Backend Dev: этап 2 «слухи от ИИ-жителей». В quest_leads.py — подбор слухов (только задания других жителей, которые персонаж может взять сейчас, через общий предикат; своя и соседние локации, стража и трактирщики — весь край; до 5, сначала не слышанные и ближние, один слух на жителя; заключённым — ничего) и запись «слышал/слух» с рассказчиком. В подсказку ИИ — блок <слухи> (кто, где, суть без названия); правило «отсылать только к людям из блока, ничего не выдумывать» — в нередактируемых RULES, т. к. на проде стиль заменён админским. Тег [зацепка N] вырезается из текста, N сверяется со списком этого ответа. Миграции нет.
[LOG] 2026-12-19 — Backend Dev: хвост этапа 1 — «рано» по виду замка: уровень (прежние фразы про опыт), репутация, слава, звание фракции, прочее; у каждого 8 причин, голова записи нейтральная. Роль «Трактирщик» (innkeeper, 🍺): ни в одном сервисе нет списка допустимых ролей, character-service хранит строку — миграция не нужна.
[LOG] 2026-12-19 — QA: новые файлы test_quest_leads_rumours.py (109 тестов) и test_npc_ai_rumours.py (12); защитный тест «ИИ не пишет зацепок» сужен до «пишет только слух»; в character-service — тест на сохранение роли innkeeper.
[LOG] 2026-12-19 — Backend Dev: живая проверка на localhost (Аэлис 761, Петя 33 — временно трактирщик, задание 990053 временно у Дастина Дурлэ в Лагере Теней, тот же край). Ключ OpenRouter в dev отвечает 401 (2 вызова отклонены, $0), поэтому ответ на dev-модели Claude Haiku (1 вызов, $0.0014): Петя пересказал слух, тег вырезан, создана запись heard/rumour с рассказчиком 33, в журнале «Холм Эха. Петя советует наведаться: Лагерь Теней, Дастин Дурлэ — там есть работа.», через минуту пришло уведомление «В записной книжке новая запись» (категория leads). Модель назвала «суть» названием — формулировка блока и правило поправлены. Всё временное откатано (задание, роль, пост, ответ, запись, память, расход, уведомления).
[LOG] 2026-12-19 — Reviewer: ревью этапа 2 — PASS, правок кода не понадобилось. Проверки: py_compile OK; locations-service 6576 passed / 9 skipped; character-service 11688 passed / 2 skipped; tsc и build OK. Живая проверка на localhost (Аэлис → Петя, слух о Дастине через временную соседнюю локацию, Claude Haiku, 2 вызова): слух пересказан без названия, тег вырезан, запись heard/rumour с рассказчиком 33, уведомление «Зацепки» пришло. Всё временное удалено по точным id. Обнаружен флейк test_houses (к фиче не относится), добавлен в ISSUES.md.
[LOG] 2026-12-20 — Backend Dev: этап 3. Миграция 090 (поля задания «намёк», «письмо», условие письма; таблицы «после сдачи даёт зацепки» и «отправленные письма»). Письмо уходит один раз (INSERT IGNORE), только к заданиям жителей и досок, стандартным, с открытым источником; не уходит при замке по полу/классу/расе; при «рано» уходит. Проверка условий — при входе в локацию, после сдачи задания и при открытии записной книжки. По решению владельца письмо приходит запечатанным и вскрывается постом с действием «Вскрыть письмо» (300 символов, атомарно с постом, плашка под постом без текста). Подсказки после сдачи пишут «знает». Админ: поля в задании + пакетный PUT /locations/admin/quests/lead-content для прогона агентов. Головы миграций в тестах перепривязаны на 090.
[LOG] 2026-12-20 — Frontend Dev: в записной книжке — кнопка-конверт и окно письма (запечатанное: печать и как вскрыть; вскрытое: текст), строка «намёк» под записью; уведомление «Вам письмо» ведёт в «Зацепки»; в выборе действий поста — раздел «Письма» (одно письмо за пост); плашка «вскрыла письмо с печатью …» под постом; в редакторе задания — блок «Зацепки» (намёк, письмо, когда придёт, после сдачи даёт зацепки) с проверкой на русском. Tailwind, TS, 360 px.
[LOG] 2026-12-20 — QA: новые файлы test_quest_letters.py (61), test_quest_letters_routes.py (17), test_quest_letters_post.py (10): условия, ровно один раз (в т. ч. две сессии одновременно), замки «никогда»/«рано», запечатанное письмо, вскрытие (400/409, откат поста, плашка по полу), подсказки после сдачи, валидация, пакетный PUT (403/401, всё или ничего), владелец 401/403/404, SQLi/XSS, миграция 090 (вверх/вниз/вверх). Тест вариантов текста дополнен новыми глаголами.
[LOG] 2026-12-20 — Backend/Frontend Dev: живая проверка на localhost (Аэлис 761). В редакторе задания 9116 (Петя) заданы намёк, письмо и «достиг уровня 1» → при открытии книжки пришло «Вам письмо от Петя», конверт запечатан, API текста не отдаёт; пост с «Вскрыть письмо» → плашка «вскрыла письмо с печатью «Петя»», зацепка «знает», «!» у Пети, окно показывает текст. Подсказка 990038 → 990053 через пакетный PUT, сдача «Раненый путник (тест)» → запись «При расчёте подсказали…». Ошибок в консоли нет. Временные данные убраны; задание 990038 осталось сданным (награды выданы тестовому персонажу).
[LOG] 2026-12-20 — Reviewer: ревью этапа 3 — PASS. Полный прогон locations-service: 7109 passed, 9 skipped; tsc и сборка фронтенда чистые. Живая проверка: письмо пришло запечатанным, вскрыто постом, под постом плашка без текста, текст читается в записной книжке, «!» загорелся, подсказка после сдачи записалась; ошибок в консоли нет, тестовые данные убраны. Мелкая правка: у вскрытого письма заметка «увидела своими глазами» заменена на «прочитала письмо» (+ тесты).
[LOG] 2026-12-21 — Backend/Frontend Dev: записная книжка различает «в работе», «сделано» и «не вышло» (зачёркнуто только сделанное, в архив через 7 дней после завершения); после сдачи без новых зацепок выдающий называет одно дело поблизости. Тесты дополнены; проверка в браузере не завершена.

## 7. Completion Summary (filled by PM — in Russian)

**Этап 1 «Зацепки и метки» реализован, статус REVIEW.**

- **Что появилось у игрока.** На карточке жителя теперь видны знаки «!» (у него есть задание, о котором персонаж знает и которое уже может взять), золотой «?» (можно сдать задание) и серый «?» (задание взято, сдавать ещё рано). На вкладке «НПС» горит золотая точка. В журнале заданий есть новая вкладка «Зацепки». Это блокнот персонажа: записи от первого лица, в роде персонажа, сгруппированы по краю и локации. Записи можно закреплять, скрывать и возвращать; у вкладки есть разделы «Актуальные / Архив / Скрытые». Название задания в зацепках не раскрывается.
- **Откуда берутся зацепки.** Источников три:
  - пост персонажа в локации: житель с подходящим заданием рядом;
  - «Пройти мимо» у находки;
  - уведомления «Доступно новое задание» и «Вы что-то заметили».
  
  Статусы «взялась», «опоздала» и «рано» вычисляются при чтении и в базе не хранятся.
- **Разнообразие текста (доп. требование владельца).** На каждую связку «источник × состояние» есть по 8 формулировок, у каждой мужская, женская и нейтральная форма. Одна и та же зацепка читается всегда одинаково, соседние обычно разные. У стражи, торговцев, знати, мудрецов, жрецов, кузнецов, наёмников и бардов есть свои дополнительные фразы.
- **Подсказка из условия (доп. требование).** Если персонаж видит закрытую карточку с «Нужно: задание «X»», в книжке появляется запись про X. Если известно, где взять, запись указывает на выдающего, без названия. Если неизвестно, запись называет задание («где взять — не знаю») и обновляется, когда персонаж находит настоящий источник.
- **Уведомления и непрочитанное (доп. требование).** Раз в минуту приходит одно сообщение «В записной книжке …» (новая категория «Зацепки», её можно выключить). Клик ведёт прямо во вкладку. У вкладки есть счётчик «Зацепки (N)», в блокноте:
  - блок «Новое с прошлого раза»;
  - ярлыки «новое» / «обновлено»;
  - «· N новых» у края;
  - фильтр «Только новое» и кнопка «Отметить всё прочитанным».
- **Отклонение от дизайна.** Фронтенд пишет посты через `move_and_post`, поэтому хук «пост» стоит и там, не только в `/posts/`.
- **Проверки.**
  - Тестов зацепок 372, все зелёные.
  - Полный прогон locations-service: 6445 passed, 9 skipped, падений нет.
  - notification-service: 351 passed.
  - tsc и build фронтенда проходят.
  - Живая проверка на localhost прошла: метка «!», подсказки A и B, уведомление, счётчик и подсветка, 360 px, ошибок в консоли нет.
- **Ограничения.** «Опоздала» уведомляет только при закрытии задания для мира. «Рано → можно» уведомляет только через весть о разблокировке. Окно уведомления теряется при перезапуске сервиса.
- **Риски.**
  - Хук поста повторно проверяет «вечно недоступные» задания жителей локации. Время ограничено 1,5 с, ошибки хука пост не ломают.
  - При удалении персонажа его строки зацепок остаются.
  - Системный пост `quick_move` зацепок не создаёт.

**Этап 2 «Слухи от ИИ-жителей» — реализован, статус REVIEW.**

- **Что изменилось для игрока.**
  - Жители с ИИ теперь знают настоящие слухи о работе у других жителей. Обычный житель знает о своей и соседних локациях, стража и трактирщики — обо всём крае.
  - Если разговор заходит о работе или новостях, житель может своими словами пересказать один слух: кто и где ищет помощи, без названия задания.
  - После такого ответа в «Зацепках» появляется запись с иконкой уха, например «Холм Эха. Петя советует наведаться: Лагерь Теней, Дастин Дурлэ — там есть работа.». Метка «!» от слуха не загорается: персонаж только слышал. Приходит обычное уведомление «Зацепки».
  - Других работников житель выдумывать не должен. Это правило записано в нередактируемой части подсказки, поэтому работает и при админском стиле на проде.
- **Роль «Трактирщик»** (🍺) доступна в редакторе НПС. Миграция не нужна.
- **«Рано» по виду замка.** Записи больше не говорят «наберусь опыта», если задание закрыто репутацией, славой, званием фракции или другим условием: у каждого вида замка свои фразы.
- **Проверки.** py_compile OK. locations-service: 6576 passed, 9 skipped, падений нет. character-service: 11687 passed + новый тест (после правки файл 15/15). tsc и build проходят. Живая проверка на localhost прошла (на dev-модели Claude Haiku, потому что dev-ключ OpenRouter отвечает 401).
- **После деплоя на проде.** Назначить роль «Трактирщик» жителям таверн (список выбирает лорадмин). Проверить, что прод-ключ OpenRouter рабочий: на dev он отвечает 401.
- **Риски.** Суть слуха пока берётся из первого предложения описания: название вырезается, но описание может быть написано обращением к игроку. Поле «намёк» придёт на этапе 3. Модель может пересказать слух неточно; запись зацепки пишется по номеру из списка, а не по тексту.
