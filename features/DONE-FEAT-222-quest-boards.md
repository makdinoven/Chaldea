# FEAT-222: Доски объявлений с заданиями

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`

Серия «Источники заданий»:
- **FEAT-222 (этот файл)** — доски объявлений;
- FEAT-223 — задания из предметов и мест;
- FEAT-224 — персональные задания от ГМа.

Задания от игроков (контракты с залогом) — отдельная будущая фича, не входит.
Автогенерация поручений на доске — позже, после пилотного наполнения прода.

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Сейчас задание всегда берётся у жителя (НПС). Добавляем второй источник — **доску объявлений** в локации.
На доске висят поручения: бытовые («волки задрали овец»), заказы на чудовищ, поручения фракций и лорных
структур. Вся существующая механика заданий (требования, цепочки, этапы, развилки, сроки, провал,
групповые, награды на выбор) работает для заданий с доски так же, как для заданий от НПС.

### Бизнес-правила

**Доска**
- Доска — объект локации, не житель. В одной локации может быть **несколько досок** (например,
  «Доска старосты» и «Доска стражи»).
- У доски есть: название, короткое описание, локация, «включена/выключена», необязательные
  **условия доступа** (тот же движок требований, что у заданий: уровень, репутация, слава, выполненные
  задания и т.д. — например, доска фракции). Если доступа нет — доска видна с замком и списком «Нужно: …».
- Выключенная доска не видна игрокам.

**Задание с доски**
- У задания есть источник: **житель** (как сейчас) или **доска**.
- У задания с доски есть **заказчик** — текст-подпись на объявлении («Староста Холма Эха», «Орден
  охотников», «Жители»). Необязательно можно связать заказчика с реальным жителем.
- **Сдача** задания с доски — по настройке автора задания:
  - из журнала;
  - у конкретного жителя (заказчик или кто угодно по лору) — уже существующий режим сдачи у НПС;
  - **у доски** (новый режим) — нужно стоять в локации доски и иметь свежий пост «Изучить доску».
- Если доска выключена/удалена, а задание уже взято со сдачей у доски — сдаётся из журнала
  (как сейчас при пропавшем НПС).
- Все остальные свойства заданий (тип обычное/ежедневное/повторяемое, цепочки и уведомление
  «Доступно новое задание», требования с замком, этапы и развилки через диалоги жителей, сроки, условия
  провала, откат, групповые) работают без изменений. В уведомлениях и журнале вместо «у жителя X»
  пишется «на доске «…» в локации …».

**Намерение поста**
- Новое намерение поста **«Изучить доску»**. Пока у персонажа нет свежего поста с этим намерением в этой
  локации, доски в ней закрыты (видно подсказку, что нужно написать пост). Свежесть — по тем же правилам,
  что у «Диалога с НПС».
- Брать задания с доски и сдавать у доски — только со свежим постом. Отказ — как сейчас, из журнала.

**Оформление объявлений**
- Вид объявления задаёт автор задания (с разумным значением по умолчанию):
  - **обычное** — простая записка на гвозде;
  - **розыск** — плакат «Разыскивается» с портретом моба и суммой награды (по умолчанию для заданий,
    где главная цель — убить конкретного моба);
  - **с печатью** — восковая печать выбранного цвета (фракции, лорные структуры).
- Пометки поверх объявления выводятся автоматически: «Срочно» (есть лимит времени), «Для отряда»
  (групповое), замок (не выполнены требования), приглушено (уже взято).

### UX / Пользовательский сценарий
1. Игрок в локации видит вкладку **«Доска»** (если в локации есть хотя бы одна включённая доска).
2. Нажимает — поверх страницы открывается **модалка**: деревянная доска с приколотыми записками-пергаментами,
   слегка повёрнутыми и разного размера. Если досок несколько — переключатель досок вверху.
3. Без свежего поста «Изучить доску» модалка показывает доску, но объявления закрыты, с подсказкой написать пост.
4. Клик по записке — она «снимается» и раскрывается крупно: заказчик, текст, цели, награда (и варианты
   на выбор), метки (лимит, откат, провал окончательный, групповое, «Провал, если…»), кнопка
   **«Взять задание»** / **«Взять для отряда»** / «Пока нельзя взять».
5. Если у игрока есть готовые к сдаче задания этой доски со сдачей у доски — блок «Сдать» прямо в модалке.
6. На телефоне (360px+) доска превращается в стопку/список записок, раскрытие — на весь экран.

### Админка
- Управление досками: создать доску в локации, название, описание, включена, условия доступа.
- В редакторе задания: выбор источника (житель / доска), поле «заказчик», вид объявления (+ цвет печати),
  режим сдачи «у доски».
- Из доски видно её задания.

### Edge Cases
- Задание с доски и групповое — берёт лидер отряда на доске (со свежим постом), остальные получают как сейчас.
- Требования доски не выполнены — задания доски не видны подробно (доска с замком).
- Доска в локации, куда игрок попал телепортом/кораблём — работает как обычно, нужен пост.
- Задание переносят с жителя на доску (или наоборот), когда оно у кого-то уже взято — взятые продолжают
  работать, сдача по новой настройке; ничего не теряется.
- Удаление доски, у которой есть задания — задания остаются (источник теряется → в админке видно
  «без источника», игрокам не видно на досках), взятые сдаются из журнала.

### Решения по умолчанию (PM — сообщить пользователю в итоговом отчёте)
- Несколько досок в одной локации — да.
- Свежесть поста «Изучить доску» — по правилам «Диалога с НПС».
- Вид «розыск» по умолчанию для заданий с главной целью «убить конкретного моба».
- Удалённая доска → взятые задания сдаются из журнала.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

All paths below are relative to `services/`. LS = `locations-service/app/`. Line numbers as of commit 7fe82a9.

### Affected Services

| Service | Type of changes | Files |
|---------|-----------------|-------|
| locations-service | new tables (boards), `quests` columns, board endpoints, accept/turn-in/notify/journal branches, new intent | LS `models.py`, `schemas.py`, `crud.py`, `main.py`, `quest_notify.py`, `quest_requirements.py`, `quest_failure.py`, `reputation_read.py`, new migration `068_*` |
| user-service | only if a new permission is chosen (e.g. `quests:boards`) — Alembic seed + RBAC test | `user-service/alembic/versions/0037_*.py`, `user-service/tests/test_rbac_permissions.py` |
| frontend | location page board tab + modal, post intent picker, journal texts, admin board manager, QuestEditor source/turn-in | `components/pages/LocationPage/*`, `components/AdminNpcsPage/QuestEditor.tsx`, `components/AdminLocationsPage/EditForms/EditLocationForm/*`, `types/quests.ts` |
| character-service / photo-service | none (mob portraits are read straight from the shared `mob_templates` table) | — |

No other service reads `quests.npc_id` (grep: character-attributes-service reads only `quests.title`, character-service only `title`/`quest_type`). battle-/inventory-/dungeon-service only feed quest events (`auto-progress`), giver-agnostic.

### Existing Patterns
- locations-service: async SQLAlchemy (aiomysql), mix of ORM (`select(Quest)`) and raw `text()` SQL; Pydantic v1; Alembic auto-migration, `version_table="alembic_version_locations"` (LS `alembic/env.py:61`). SQLite test fixtures build tables from models, so every new table/column must be in `models.py`.
- Migrations are idempotent ("check the schema first", helpers `_columns/_index_names/_fk_names/_tables` via `inspect`, e.g. `067_quest_fail_party_c.py:73-85`); FKs on EXISTING tables created only on MySQL; every FK backed by an explicitly named index (`ix_...`, `fk_...`).
- Turn-in modes / intents are plain `VARCHAR` columns validated in Python, **no MySQL ENUM** anywhere on this path.

### 1. Quest ↔ NPC coupling today

**Model** — `Quest` (LS `models.py:530-579`): `npc_id = Column(Integer, nullable=False, index=True)` (giver = a `characters` row with `is_npc=1`, no FK); `turn_in_mode String(10)` default `'journal'` + `turn_in_npc_id` nullable (`:556-559`, migration 065; NULL = the giver); FEAT-221 columns `time_limit_minutes`, `retry_cooldown_minutes`, `fail_is_final`, `fail_conditions`, `is_party` (067). `QuestObjective.target_npc_id` (`:650`) — `deliver` recipient, NULL = giver. `CharacterQuestStage.npc_id` (`:753`) is the dialogue NPC of a stage move (nullable, unrelated to the giver).

**Player endpoints** (LS `main.py`):
- `GET /npcs/{npc_id}/quests` (`:4194`) → `crud.get_available_quests_for_npc` (`crud.py:8035-8158`): `WHERE Quest.npc_id == npc_id` (`:8065`), NPC rep gate `reputation_read.npc_gate_failure(..., npc_id)` (`:8076`), requirements via `quest_requirement_results` (`:7676`), party virtual requirement, `resolve_turn_ins`, faction gates, first-stage objectives, `quest_failure.condition_texts(..., q.npc_id)` (`:8120`). **No post-intent gate and no presence check** — only `visibility.require_private_access`; the frontend shows the «Задания» button only when `isCharacterHere` (`NpcProfileModal.tsx:640`).
- `POST /quests/{quest_id}/accept` (`main.py:4212`) → `crud.accept_quest` (`crud.py:8253`) → `_take_block` (`:8169`, NPC tier gate `if quest.npc_id`, requirements, active/completed/cooldown) or `_accept_party_quest` (`:8300`). Body = `QuestAcceptRequest{character_id}` only — **the server does not know or check where the quest is taken** (no gate, no location). Dialogue `give_quest` action (`main.py:3025`) also calls `crud.accept_quest` but requires `quests.npc_id = :n` (`:3027`), and admin validation `validate_dialogue_action_targets` (`crud.py:4902-4905`) rejects quests of another NPC.
- `GET /npcs/{npc_id}/turn-ins` (`main.py:4285`) → `get_npc_turn_in_offers` (`crud.py:7834`, SQL `COALESCE(q.turn_in_npc_id, q.npc_id) = :npc`, `:7844`). Also embedded in the dialogue node (`main.py:2882`).
- `POST /quests/{quest_id}/complete` (`main.py:4540`): `crud.resolve_turn_in` → if effective mode `npc`: `body.npc_id` must equal resolved NPC (409 `turn_in_wrong_place_message`) + `_require_npc_gate` (`main.py:4598-4603`). Gold paid from the giver's location treasury `get_npc_location(quest.npc_id) if quest.npc_id else player's location` (`:4693`, party `:4870`); reputation region `reputation_read.quest_reward_region(session, quest.npc_id, char)` (`:4712`, `:4890`; `reputation_read.py:80` falls back to the character's location when `npc_id` is falsy).
- Journal: `get_active_quests` (`crud.py:8457`) returns `npc_id` + `journal_turn_in_fields` (`crud.py:7748`: `turn_in_mode/npc_id/npc_name/location_id/location_name/can_turn_in_from_journal`); `get_completed_quests` (`:7939`, `LEFT JOIN characters c ON c.id = q.npc_id` → `npc_name`); `get_failed_quests` (`:9223`, no giver fields). Frontend `ProfilePage/QuestsTab/QuestDetail.tsx:69-419` renders «Сдать у НПС «X» (Локация)» + link; `QuestHistoryList.tsx:105` shows `npc_name`.
- **Dead/missing NPC fallback**: `resolve_turn_ins` (`crud.py:7695-7736`) — effective mode `npc` only if `turn_in_npc_warning(state) is None` (`:6530`: exists & is_npc & not dead & placed), else `journal` with `available=False`. Same rule used by admin warnings (`quest_admin_warnings`, `:7131`) and notifications.

**Requirements** (`quest_requirements.py`): `quest_requirements(quest, prereqs)` (`:583-594`) — reputation requirement carries `npc_id: quest.npc_id`; `_eval_reputation_tier` (`:472-480`) resolves region via `ctx.npc_region(npc_id)` (`:342`) and **silently drops the gate** when there is no region (NPC None). Kinds: `REQUIREMENT_KINDS`, `DIALOGUE_CONDITION_KINDS` (`:60-66`, adds quest_active/stage/ending/has_item) — the latter is the natural engine for board access conditions (`requirement_from_dict(raw, DIALOGUE_CONDITION_KINDS)` + `evaluate`, `locked_reason`). Note: faction membership is NOT a requirement kind — it's the separate `faction_read.quest_faction_gates` (`faction_read.py:180`); a «faction board» needs either `boards.faction_id` reusing that gate or a new kind.

**Notifications** (`quest_notify.py`): `MSG_READY_AT_NPC = " у НПС «{npc}»"`, `MSG_PLACE = " ({location})"`, `MSG_UNLOCKED = "Доступно новое задание «{title}»"`, `MSG_UNLOCKED_NPC = " — {npc}"` (`:57-62`); `_npc_place` (`:90`), `_with_place` (`:107`); ready messages `build_transition_messages` (`:143-200`, picks `turn_in_npc_id or giver_id` for npc mode, `:175/:184`); unlock messages `build_unlock_messages` (`:222-285`, place = giver `d[2]`, `:271/:282`).

**Places that assume giver `npc_id` is non-null** (the main risk of `NULL` giver):

| Location | Assumption | Effect with NULL giver |
|---|---|---|
| `models.py:534` | `nullable=False` | needs migration |
| `schemas.py:2004` `QuestCreate.npc_id: int` (required) | required | admin create of a board quest rejected |
| `schemas.py:2108` `QuestRead.npc_id: int`, `:2155` `QuestListItem.npc_id: int` | non-optional | 500 on response validation |
| `schemas.py:2433` `ActiveQuestRead.npc_id: int` | non-optional | **journal `/quests/active` 500 for every holder** |
| `crud.py:7134-7137` `quest_admin_warnings`: `int(q.turn_in_npc_id or q.npc_id)` | int(None) | TypeError if npc-mode with no turn_in NPC |
| `crud.py:7703` `resolve_turn_ins`: `int(q.turn_in_npc_id or q.npc_id)` | int(None) | TypeError (journal, NPC board, complete) |
| `quest_notify.py:175, :184` `int(r[5] or r[6])` | int(None) | TypeError in ready push |
| `quest_notify.py:271/:282` `places.get(int(d[2]))` | int(None) | **TypeError in «Доступно новое задание» for any board quest in a chain** |
| `crud.py:7220` `create_quest`: `npc_id=data["npc_id"]` | key required | KeyError if omitted |
| `crud.py:7288` admin list filter `Quest.npc_id == npc_id`; `:8065` NPC list | filter | board quests invisible on NPC lists (desired) |
| `crud.py:5173` `_DELIVERY_SQL` `COALESCE(qo.target_npc_id, q.npc_id)` | default recipient = giver | `deliver` without explicit `target_npc_id` becomes undeliverable → must be required for board quests |
| `crud.py:7844` turn-in offers `COALESCE(q.turn_in_npc_id, q.npc_id)` | SQL | NULL → never offered (safe) |
| `crud.py:7953` completed history `LEFT JOIN characters ON q.npc_id` | SQL | npc_name NULL (safe, but history should show board/customer) |
| `crud.py:8120`, `:8524` (`_journal_failure_fields`), `quest_failure.py:248-258, :296` | `npc_id` passed to fail reputation records | None → region-less → condition silently open |
| `quest_requirements.py:591`, `crud.py:8076/:8185` | reputation region of giver | None → min_reputation_tier silently ignored for board quests |
| `main.py:4693/:4712/:4870/:4890` | gold treasury / reputation region of giver | guarded (`if quest.npc_id`), falls back to the **player's** location — board quests should use the board's location |
| `main.py:3027`, `crud.py:4902-4905` dialogue `give_quest` | `quests.npc_id = npc` | board quests can't be given via dialogue (acceptable) |
| Frontend `AdminNpcsPage/QuestEditor.tsx:151/:441/:879` | editor is per-NPC (`npcId` prop, list `?npc_id=`, payload `npc_id: npcId`) | needs a source abstraction |

### 2. Post intents («Диалог с НПС») end-to-end

- **Backend constants** (LS `crud.py`): `GATED_POST_TYPES` (`:47`), `GATE_SYMBOL_COST` (`:51-55`, npc_dialogue 500/target), `GATE_LABELS` (`:133-137`, used in the «выберите цель» error), `normalize_gates` (`:67`, drops unknown types silently), `validate_gate_shape` (`:140`, **every gate needs ≥1 target**), `required_symbols_for_gates` (`:120`), `create_action_gates` (`:1384`, one row per target), `open_gates_detail` (`:1407`), `_gate_match_clause` / `check_action_gate` (`:1425-1444`, target match OR `target_ref IS NULL`), `consume_action_gate` (`:1447`, used only for gathering and internal consume — npc_dialogue is **checked, never consumed**), `expire_action_gates` (`:1494`).
- **Mirrors**: `schemas.QUEST_RP_POST_INTENTS` (`schemas.py:1754`, rp_post objective intent filter), `_GATE_TARGET_KIND` (`crud.py:4024-4031`) + `_resolve_gate_targets` (`:4036+`, per-kind name lookup for the FEAT-159 retro-gate moderation queue).
- **DB**: `posts.post_type VARCHAR(20)` and `action_gates.action_type VARCHAR(20)`, `target_ref INT NULL` (migration `032_add_action_gates.py`, model `models.py:213/:239`). **No ENUM — no migration needed for a new intent value.**
- **Write paths**: `POST /posts/` (`main.py:1191-1210`, `_validate_intent_post` `:1121` + `create_action_gates`), `move_and_post` (`:1652-1690`), post edit/retro gate requests (FEAT-159, `crud.py:1588-1660`, moderation approve `:4339`).
- **Freshness** = an `open` `action_gates` row for (character, location, type, target|NULL). Opened by the post, expired when the character leaves the location (`expire_action_gates` called from `main.py:1792` move_and_post, `:2036`, `:5821` internal character-left-location). Nothing time-based (`created_at` unused — ISSUES.md «Долг: action_gates.created_at…»).
- **Check helper**: `_require_npc_gate(session, character_id, npc_id, message)` (`main.py:1140-1151`) — resolves NPC location, `crud.check_action_gate(..., "npc_dialogue", npc_id)` → 403 `MSG_NPC_GATE`/`MSG_NPC_DIALOGUE_GATE` (`:1137-1138`), then NPC reputation tier. Status for the UI: `GET /action-gate/status` (`main.py:5674`) → `{action_type: [target_ref…]}`; frontend `LocationPage.tsx:524-539` `gateStatus` + `refetchGates`.
- **Frontend picker**: `LocationPage/gateConstants.ts` (`GATE_COST`, `GATE_LABEL`, `GATE_STYLE`, `GATE_ORDER`), `PostCreateForm.tsx:151, :504-512` (renders a gate only if `gateOptions[type]` has targets), `PostEditModal.tsx:156, :325`, gate targets built in `LocationPage.tsx:605-616` (`npc_dialogue: location.npcs`), post badges `PostCard.tsx:94`, rp_post intent list `types/quests.ts:123` + `AdminNpcsPage/ObjectiveParamsEditor.tsx:155`. Hint texts pattern: `LocationPage/npcDialogueGate.ts` (`isNpcDialogueGateError` matches 403 + marker text).
- **To add «Изучить доску»** (e.g. `board` ≤20 chars): add to `GATED_POST_TYPES`, `GATE_SYMBOL_COST`, `GATE_LABELS`, `_GATE_TARGET_KIND` (+ a `board` branch in `_resolve_gate_targets`), `QUEST_RP_POST_INTENTS` (optional), frontend `gateConstants.ts` (4 maps + order), `PostCard.tsx` badge map, `gateOptions.board`, `types/quests.ts` intent list. Decision for Architect: target = board id (fits `validate_gate_shape` unchanged; gateOptions = boards of the location) vs. a location-wide targetless gate (needs a special case in `validate_gate_shape`/`required_symbols_for_gates`, and `create_action_gates` already writes `target_ref=NULL`). The brief says "in this location" → either "any board gate here" check (`check_action_gate(..., "board", None)` matches any row) or per-board target. A helper `_require_board_gate(session, character_id, board)` mirroring `_require_npc_gate` (location = board's location, + presence implied by the gate).

### 3. Location page frontend

- `LocationPage.tsx` (1319 lines) renders sections; «Кто здесь» = `PlayersSection.tsx` with chip tabs Игроки/НПС (`type WhoTab = 'players' | 'npcs'`, `:30, :260-300`, `chip-outline` pills). A «Доска» entry fits either as a third tab there or as a separate compact section/button near `CaravanSection`/`HousesSection` (`LocationPage.tsx:998-1030`). Location data comes from `crud.get_client_location_details` (`crud.py:2685`, adds `npcs`, `gathering_nodes`, `docked_ships`, `:2864`) — the natural place for a `boards` list (enabled boards only).
- `NpcQuestsModal.tsx` (647 lines), opened from `NpcProfileModal.tsx:280` («Задания» button `:640`, `hasQuests` from quests/dialogue-quest-ids/turn-ins `:132-138`). Loads `GET /npcs/{id}/quests`, `/dialogue-quest-ids`, `/turn-ins`; accept via `POST /quests/{id}/accept`, party confirm → `partyResult`; turn-in via shared hook `ProfilePage/QuestsTab/useQuestTurnIn.ts` (supports `npcId`; would need a `boardId` variant) and dispatches `QUEST_UPDATED_EVENT`. Reusable: local `Quest` interface (same fields as `QuestAvailableRead`), `chipClass`, requirement/fail-condition/time-limit rendering, `QuestRewardChips`, `useQuestTurnIn`, party flow. Built on `CommonComponents/ModalShell` (sizes up to `max-w-3xl`, portaled — DESIGN-SYSTEM §18 mandates it for modals).
- **Design system** (`docs/DESIGN-SYSTEM.md` §16 «Lore / Book Surfaces»): tokens `bg-parchment-light/parchment/parchment-dark`, `text-ink`, `text-ink-muted`, `font-lore`, `font-serif`, `shadow-page`; classes `book-page`, `lore-heading`, `lore-body`, `lore-divider`, `wax-seal` (red, −6°, 64/76px — colour variants would be a DS extension), `lore-badge` + `-warn/-ok/-danger` (index.css `:796`, `:897`). Rules: no dark-UI chips on paper, no nested `book-page`. Reference surfaces: `CommonComponents/CharacterPassport/`, `ArchiveLinkPreview.tsx`.
- **Assets**: `public/textures/paper.png` (used by `Bestiary/ScrollBestiary.tsx:270`, Archive pages), `cardboard.png`, `old-wall.png`, `leather.png`, `dark-leather.png`, `black-paper.png`. **No wood texture exists** — the board itself needs CSS (gradients) or a new asset; `old-wall.png`/`cardboard.png` are the closest fallbacks.

### 4. Admin

- `AdminNpcsPage/QuestEditor.tsx` (1765 lines), embedded per NPC in `NpcExpandedPanel.tsx:10` (props `npcId, npcName, onClose, embedded, onDirtyChange`, `:150-404`). Lists `GET /admin/quests?npc_id=` (`:441`), payload `npc_id: npcId` (`:879`), turn-in radio journal/npc + NPC picker (`:1369-1410`, `EntityPicker` from `Admin/DungeonsPage/editor/pickers`), sub-editors `ObjectiveParamsEditor`, `QuestRewardOptionsEditor`, `QuestStagesEditor`, `QuestTimeFailSection`, `QuestProgressPanel`. To support boards it needs a source abstraction (`{kind:'npc', npcId} | {kind:'board', boardId}`) + new fields (source, customer text, optional customer NPC, notice style, seal colour, turn-in `board`).
- Locations admin: `/admin/locations` (`App.tsx:184`, `locations:read`) → `AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx`; per-location sub-editors shown only for saved locations — `GatheringNodesEditor` (`:739-744`), `FactionAccessField` (`:746-751`). A «Доски объявлений» sub-editor fits right there; board quests could be edited by mounting the generalized `QuestEditor` inside the board row.
- **RBAC**: quest CRUD routes use `Depends(get_admin_user)` (admin + moderator; `main.py:4057, 4072, 4083, 4161, 4182`); only progress tools use `require_permission("quests:progress")` (`:4099-4146`). Location editing uses `locations:create/update/delete`. A board manager can reuse `locations:update` (board = location object) and `get_admin_user` for board quests — **no new permission strictly needed**. If one is wanted: latest user-service migration is `user-service/alembic/versions/0036_quest_progress_perm.py` (revision `'0036'`, idempotent SELECT-then-INSERT into `permissions` + `role_permissions`, moderator role_id=3); next would be `0037`. `user-service/tests/test_rbac_permissions.py` has per-module sections with hard-coded counts (quests:progress section `:2022-2108`) — a new permission must be seeded there explicitly (CLAUDE.md §10.13).

### 5. Mob portraits for «Разыскивается»

`mob_templates` (owned by character-service, `character-service/app/models.py:238-260`): `id, name, tier ('normal'|'elite'|'boss'), level, avatar String(255)` (S3 URL, uploaded by photo-service `POST /photo/change_mob_avatar`, `photo-service/main.py:245`). `kill_mob` objective `target_id` = `mob_templates.id` (validated `crud.py:6393-6395`). locations-service already reads `mob_templates` by raw SQL in the shared DB (`crud.py:4910`, `:6394`) — the poster can be enriched with `SELECT name, avatar, tier FROM mob_templates WHERE id IN (...)` without any HTTP call. Other kill types (`kill_mob_any`, `kill_mob_tier`, `defeat_npc` → `characters.avatar`) have no single portrait.

### 6. Alembic in locations-service

Head = `067_quest_fail_party_c` (`alembic/versions/067_quest_fail_party_c.py:36-37`, revises `066_quest_stages_b`). Next file e.g. `068_quest_boards.py`, `revision='068_quest_boards'` (revision id ≤32 chars — `alembic_version_locations.version_num` limit), `down_revision='067_quest_fail_party_c'`. Conventions: idempotent steps, named FK + backing index, MySQL-only FK on existing tables, lossy downgrade documented in the docstring.

### DB Changes (current-state implications, not design)
- New table(s) for boards (location FK → `Locations.id`, name, description, enabled, access conditions JSON); index on location.
- `quests`: giver `npc_id` must become nullable (or keep giver and add a source); new columns for source/board link, customer text/NPC, notice style/seal colour; `turn_in_mode` VARCHAR(10) already fits `'board'`.
- No change to `posts`/`action_gates` schema for the new intent.

### Risks
- **NULL giver crashes** (table above): `ActiveQuestRead.npc_id: int` → journal 500; `int(None)` in `resolve_turn_ins`, `quest_admin_warnings`, `quest_notify` ready/unlock. → Mitigation: make schemas Optional, route all `turn_in_npc_id or npc_id` through a helper that tolerates None; require explicit `turn_in_npc_id` for npc-mode and explicit `target_npc_id` for `deliver` on board quests.
- **Silent loss of region-based logic** for board quests: reputation take-gate, fail reputation conditions, gold treasury and reputation reward region all resolve through the giver NPC and silently fall back/drop when it's NULL. → Resolve region from the board's location (e.g. extend `RequirementContext`/`quest_reward_region` with a location source).
- **Accept has no place check today** (`POST /quests/{id}/accept` body has only `character_id`): the brief requires a fresh «Изучить доску» post for taking board quests → server-side gate check on accept for board-sourced quests (party: leader's gate). Don't add the check to NPC quests (behaviour change outside scope).
- **Intent mirrors drift**: the intent list is duplicated in ~8 places (backend crud/schemas, frontend gateConstants/PostCard/types/ObjectiveParamsEditor); `normalize_gates` silently drops unknown types, so a frontend-only addition would make posts pass without granting a gate.
- **Board deletion/disable**: quests must survive (FK SET NULL or no FK) and fall back to journal turn-in, mirroring `resolve_turn_ins`' unavailable-NPC fallback.
- **Dialogue `give_quest`** restricted to the giver NPC — board quests cannot be handed out in dialogue (fine; stage moves via dialogue still work since they don't check the giver).
- **SQLite tests** build from models: new columns/tables must exist in `models.py`; `server_default`s needed for existing rows.
- Relevant `docs/ISSUES.md`: «Долг: action_gates.created_at никто не читает, а цели гейта не валидируются при создании поста» (MEDIUM, gate targets not validated — a board target id would also be unvalidated unless added); LOW «Доставка предмета по квесту с лимитом времени…» and «Ключ выдачи денег за квест…» (unaffected, unchanged).

### Recommended approach (for Architect to confirm)
`quests.source_type` (`'npc'|'board'`, default `'npc'`) + `quests.board_id` (nullable, FK `quest_boards.id` ON DELETE SET NULL) + `quests.npc_id` → nullable (kept for NPC quests and as an optional «customer NPC» for board quests? — better a separate `customer_npc_id` + `customer_text` so `npc_id` keeps meaning «giver»); `turn_in_mode` gains `'board'` with fallback to journal when the board is missing/disabled; new `quest_boards` table in locations-service; new intent `board` with board-id targets; board endpoints `GET /locations/{id}/boards` / `GET /boards/{id}/quests` / `GET /boards/{id}/turn-ins` cloned from the NPC ones; accept/complete take an optional `board_id` and check the board gate; admin board CRUD under `locations:update`, board-quest CRUD under `get_admin_user`.

---

## 3. Architecture Decision (filled by Architect — in English)

Only **locations-service** (backend) and **frontend** change. No new service, no Nginx / Docker / env change,
no new permission (user-service untouched), no inter-service HTTP added (mob portraits read from the shared
`mob_templates` table by raw SQL, as already done in `crud.py:4910`).

### 3.1 Core decisions

| # | Decision |
|---|----------|
| D1 | **Source of a quest** = `quests.source_type` ∈ `'npc'` (default, all existing rows) \| `'board'`. Invariant enforced by crud on create/update: `source_type='npc'` ⇒ `npc_id NOT NULL` and `board_id IS NULL`; `source_type='board'` ⇒ `npc_id IS NULL` (forced to NULL on save), `board_id` = the board (NULL only after the board was deleted = «без источника»). `npc_id` keeps meaning «the giver NPC», nothing else. |
| D2 | **Customer** of a board quest = `customer_text` (≤120, shown on the note) + optional `customer_npc_id` (a real NPC, link only — it does NOT become the giver and does not affect region / turn-in / delivery). Displayed customer = `customer_text` → else customer NPC name → else board name. Allowed (but not shown on notes) for NPC quests too? **No** — both fields are only accepted for `source_type='board'` (400 otherwise), keeps the editor honest. |
| D3 | **Notice style** stored nullable: `notice_style` ∈ `'plain'\|'wanted'\|'seal'` or NULL; `seal_color` ∈ named palette `QUEST_SEAL_COLORS = ('red','black','green','blue','gold','purple')` or NULL (only meaningful with `'seal'`; NULL with seal = `'red'`). **Default is computed at read time** when `notice_style IS NULL`: `'wanted'` if the main objective is `kill_mob` with a concrete `target_id`, else `'plain'`. «Main objective» = the first objective (by `sort_order`, id) of the first stage, or of the stageless quest. Read-time default means admins changing objectives don't leave a stale style; an explicit choice is never overridden. Named palette (not hex) → no CSS injection, consistent DS classes `wax-seal-<color>`. |
| D4 | **Board access** = `quest_boards.access_conditions` JSON — all-of records in exactly the dialogue-condition format (`schemas.normalize_dialogue_condition`, kinds `DIALOGUE_CONDITION_KINDS`, ≤`DIALOGUE_CONDITIONS_MAX`) evaluated by `quest_requirements.evaluate(..., dialogue=True)`; a `reputation_tier` record without `region_id` judges **the board's location region**. Plus optional `faction_id` + `min_faction_rank_id` reusing `faction_read.quest_faction_gates` (a «faction board»). A board is **never hidden** for lack of access: it is shown locked with «Нужно: …» (for a secret faction the reason is the generic `faction_read.LABEL_CLOSED` «Закрыто», faction name not leaked). Locked board ⇒ no quest cards are returned. |
| D5 | **Quest anchor** — ONE helper module `app/quest_anchor.py`: `anchor_location_id(session, npc_id, board_id) -> Optional[int]` (giver NPC → `characters.current_location_id`; else board → `quest_boards.location_id`, even if the board is inactive; else None) and `anchor_region_id(session, npc_id, board_id)` (= `reputation_read.location_region(anchor_location)` — implemented without importing `reputation_read` to avoid a cycle: it calls `econ_ledger.resolve_location` directly). Every «region / location of the quest giver» use goes through it (list in §3.6). |
| D6 | **Turn-in mode `'board'`** (`QUEST_TURN_IN_BOARD`), allowed only for `source_type='board'`. Effective mode `'board'` only while `quests.board_id` exists and the board `is_active`; otherwise `'journal'` (same fallback as a missing NPC, `available=False`, admin warning). The turn-in board is always the quest's own board. A board quest with `turn_in_mode='npc'` **must** have an explicit `turn_in_npc_id` (no giver to default to). |
| D7 | **Post intent `board`** («Изучить доску», cost 500 like npc_dialogue) is **targetless and location-wide**: one open gate (`action_type='board'`, `target_ref=NULL`) opens every board of the location. Backend: `TARGETLESS_GATE_TYPES = {"board"}`; `validate_gate_shape` skips the «выберите цель» check for them, `normalize_gates` drops any targets sent for them (→ `[]`, stored as one row with `target_ref NULL`, cost = 500 × max(1,0)). Freshness = existing rules (open gate, expires when the character leaves the location). Check = `crud.check_action_gate(session, char, board.location_id, "board", None)`. The gate is checked, never consumed (like npc_dialogue). |
| D8 | **Place enforcement** — new helper `_require_board_gate(session, character_id, board)` in `main.py` (mirror of `_require_npc_gate`): board must be active (else 404 «Доска не найдена»), `characters.current_location_id == board.location_id` (else 403 `MSG_BOARD_NOT_HERE` «Вы не у этой доски»), open `board` gate in that location (else 403 `MSG_BOARD_GATE` «Нужен пост-намерение «Изучить доску» в этой локации»). Accept additionally checks board access (D4) → 403 «Нужно: …». Turn-in at board does **not** re-check access conditions (a taken quest must never get stuck — same rule as requirements that stop being met). |
| D9 | **Accept / turn-in are the existing routes** with a new optional `board_id` in the body (exactly like `npc_id` in complete, FEAT-219). `POST /quests/{id}/accept`: board quest ⇒ `board_id` required and equal to `quest.board_id` (else 409 `MSG_TAKE_AT_BOARD` «Это задание берут на доске «X» (Локация)»; orphaned board quest / inactive board ⇒ 404 «Квест не найден или неактивен»), then D8 + access, **before** `crud.accept_quest` (so the party path is covered: the place is checked for the leader = the caller). NPC quest + `board_id` given ⇒ 409 «Это задание выдаёт житель». NPC quest without `board_id` ⇒ **byte-for-byte unchanged behaviour** (no new check — out of scope, regression-tested). |
| D10 | **Dialogue `give_quest` stays NPC-only**: board quests have `npc_id NULL`, so the existing `quests.npc_id = :n` checks (`main.py:3027`, `crud.py:4902-4905`) already reject them. If a quest that is referenced by a `give_quest` action is moved to a board, `quest_admin_warnings` adds «Выдаётся в диалоге жителя — после переноса на доску действие не сработает». Stage moves / effects through dialogues are giver-agnostic and keep working. |
| D11 | **Moving a quest** NPC↔board is a normal `PUT /admin/quests/{id}` with `source_type` (+`npc_id`/`board_id`). Taken rows are untouched; their turn-in follows the new config (resolve is read-time). `turn_in_mode` must be valid for the new source (e.g. `'board'` → must change when moving to NPC; 400 otherwise). |
| D12 | **Deleting a board**: crud first `UPDATE quests SET board_id = NULL WHERE board_id = :id` (works in SQLite tests too), then deletes the board (FK `ON DELETE SET NULL` on MySQL is the safety net). Quests stay `source_type='board'`, `board_id NULL` → listed in admin as «без источника», invisible to players, not takeable; taken ones turn in from the journal (D6). Deleting a location cascades its boards (FK CASCADE) — same effect. |
| D13 | **Deliver objectives on board quests** must carry an explicit `target_npc_id` (validated in crud for quest objectives AND stage objectives; 400 «Для задания с доски укажите получателя доставки»). Existing `_DELIVERY_SQL` (`COALESCE(qo.target_npc_id, q.npc_id)`) is then correct without change. |
| D14 | **Card payload** of a board quest = the exact NPC card dict (`get_available_quests_for_npc` item: requirements / `locked_reason`, reward options, fail conditions, time limit, cooldown, party flag + virtual party requirement, `player_status`, first-stage objectives, turn-in fields) **plus** `notice` and `customer` blocks. Implemented by extracting the per-quest card building of `get_available_quests_for_npc` into a shared private function `_quest_cards(session, quests, character_id, *, npc_gate_text)`; the NPC function keeps its own NPC tier gate and must return identical output (regression tests). |
| D15 | **Board gate status** for the UI comes from the existing `GET /action-gate/status` (`{"board": [null]}` when open) and is also returned as `gate_open` by the board endpoints. |
| D16 | **No new permission**: board CRUD = location objects → `require_permission("locations:update")` (list: `locations:read`); board quests = the same `Depends(get_admin_user)` as the existing quest admin routes. |

### 3.2 DB Changes — migration `068_quest_boards.py`

`revision = '068_quest_boards'`, `down_revision = '067_quest_fail_party_c'`, idempotent (helpers `_tables/_columns/_index_names/_fk_names` as in 067), FK on the existing `quests` table created only on MySQL, every FK backed by an explicitly named index.

```sql
CREATE TABLE quest_boards (
  id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  location_id BIGINT NOT NULL,
  name VARCHAR(100) NOT NULL,
  description VARCHAR(500) NULL,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  access_conditions JSON NULL,            -- [{kind, ...params, not}] dialogue-condition format, NULL = open
  faction_id INT NULL,                    -- character-service factions.id, no FK (cross-service convention)
  min_faction_rank_id INT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY ix_quest_boards_location (location_id, sort_order),
  CONSTRAINT fk_quest_boards_location FOREIGN KEY (location_id) REFERENCES Locations(id) ON DELETE CASCADE
);

ALTER TABLE quests MODIFY npc_id INT NULL;                                   -- index ix_quests_npc_id kept
ALTER TABLE quests ADD COLUMN source_type VARCHAR(10) NOT NULL DEFAULT 'npc';
ALTER TABLE quests ADD COLUMN board_id INT NULL;
ALTER TABLE quests ADD COLUMN customer_text VARCHAR(120) NULL;
ALTER TABLE quests ADD COLUMN customer_npc_id INT NULL;                      -- characters.id (NPC), no FK
ALTER TABLE quests ADD COLUMN notice_style VARCHAR(10) NULL;                 -- NULL = read-time default (D3)
ALTER TABLE quests ADD COLUMN seal_color VARCHAR(10) NULL;
CREATE INDEX ix_quests_board ON quests (board_id);
-- MySQL only:
ALTER TABLE quests ADD CONSTRAINT fk_quests_board FOREIGN KEY (board_id) REFERENCES quest_boards(id) ON DELETE SET NULL;
```

No ENUMs (plain VARCHAR validated in Python, like `turn_in_mode`). `turn_in_mode VARCHAR(10)` already fits `'board'`. No change to `posts` / `action_gates` (VARCHAR(20), `target_ref` nullable).

**Downgrade (lossy, documented in the docstring):** drop FK `fk_quests_board` + `ix_quests_board`, drop the 6 new `quests` columns, `UPDATE quests SET npc_id = 0 WHERE npc_id IS NULL` (board quests become orphaned, invisible), `MODIFY npc_id INT NOT NULL`, drop `quest_boards`. Rollback of the code = revert commit + downgrade; no other service reads the new columns.

**Models** (`models.py`): new `QuestBoard` (all columns above, `ForeignKey('Locations.id', ondelete='CASCADE')`), `Quest.npc_id nullable=True`, new `Quest` columns with `server_default`s (SQLite test fixtures build from models), `Quest.board_id = Column(Integer, ForeignKey('quest_boards.id', ondelete='SET NULL'), nullable=True, index=True)`.

### 3.3 API Contracts (locations-service; router prefix `/locations` — paths below are full paths)

#### Player

**`GET /locations/{location_id}/boards?character_id=`** — boards of the location for this character. Auth: `get_optional_user` + `visibility.require_private_access(character_id)` (owner / staff; 404 unknown character, 403 stranger) — same as `/npcs/{id}/quests`. Runs `_refresh_quests` first.
```json
{
  "location_id": 12,
  "gate_open": true,
  "boards": [
    {
      "id": 3, "name": "Доска старосты", "description": "…", "sort_order": 0,
      "locked": false, "locked_reason": null,
      "requirements": [{"kind": "min_level", "text": "уровень 5", "met": true}],
      "notes_count": 4,
      "ready_turn_ins": 1
    }
  ]
}
```
Only `is_active` boards, ordered (`sort_order`, id). `notes_count` = active quests on the board that are not faction-hidden for this character (drawn as closed notes when `!gate_open || locked`). `ready_turn_ins` = this character's active quests with effective turn-in `board` at this board that are ready. 404 «Локация не найдена».

**`GET /locations/boards/{board_id}/quests?character_id=`** — one board with its notes. Same auth / refresh.
```json
{
  "board": { "...": "same object as in the list above" },
  "location_id": 12, "location_name": "Холм Эха",
  "gate_open": true,
  "quests": [
    {
      "...": "every field of the NPC quest card (QuestAvailableRead / get_available_quests_for_npc item)",
      "source_type": "board", "board_id": 3,
      "customer": {"text": "Староста Холма Эха", "npc_id": 41, "npc_name": "Ивар"},
      "notice": {
        "style": "wanted", "style_is_default": true, "seal_color": null,
        "wanted": {"mob_id": 7, "name": "Матёрый волк", "avatar": "https://…", "tier": "elite"}
      }
    }
  ]
}
```
`quests` is `[]` when `!gate_open` or the board is locked (texts are not leaked without the post). Inactive / unknown board → 404 «Доска не найдена». `notice.wanted` only for style `wanted` with a `kill_mob` main objective (one batched `SELECT id, name, avatar, tier FROM mob_templates WHERE id IN (...)`; missing mob → `wanted: null`, frontend shows a silhouette). Faction-hidden quests are omitted (same rule as NPC list).

**`GET /locations/boards/{board_id}/turn-ins?character_id=`** → `List[TurnInOffer]` — the character's active quests whose effective turn-in is this board (ready or what is missing). Same auth. No gate check (like `/npcs/{id}/turn-ins`; the complete checks it). `TurnInOffer` gains nullable `board_id`, `board_name`.

**`POST /locations/quests/{quest_id}/accept`** — body `QuestAcceptRequest{character_id, board_id: Optional[int] = None}`. Rules D9 / D8 / D4. Responses unchanged (`{detail, character_quest_id, party}`); new errors: 404 (board missing/inactive, orphaned board quest), 403 `MSG_BOARD_NOT_HERE` / `MSG_BOARD_GATE` / «Нужно: …» (board access), 409 `MSG_TAKE_AT_BOARD` / «Это задание выдаёт житель». Party board quest: place + access checked for the leader (caller) only; members are processed by `_accept_party_quest` as today.

**`POST /locations/quests/{quest_id}/complete`** — body `QuestCompleteRequest` gains `board_id: Optional[int] = None`. Effective mode `board` ⇒ `board_id` must equal the resolved board (409 `turn_in_wrong_place_message` → «Сдать это задание можно на доске «X» (Локация)»), then `_require_board_gate` (without access conditions). Checked at the same point as the NPC branch (before the collect take). Party turn-in: same rule for the turning-in participant.

**`GET /locations/{location_id}/client/details`** (existing `crud.get_client_location_details`, schema `LocationClientDetails`) gains `"boards": [{"id", "name", "description"}]` — active boards only (public data, no character context; no faction info). Drives the «Доска» tab visibility.

**Journal / history responses** (existing routes, new nullable fields — additive, backward compatible):
- `ActiveQuestRead`: `npc_id: Optional[int]`; + `source_type: str = 'npc'`, `board_id`, `board_name`, `board_location_id`, `board_location_name`, `customer_text`, `turn_in_board_id`, `turn_in_board_name` (turn-in location reuses `turn_in_location_id/name`).
- `CompletedQuestRead`: + `source_type`, `board_name`, `customer_text` (history shows «Доска «X»» / customer when `npc_name` is null).
- `QuestRead` / `QuestListItem`: `npc_id: Optional[int]`; + `source_type`, `board_id`, `board_name` (ListItem), `customer_text`, `customer_npc_id`, `notice_style`, `seal_color`, `effective_notice_style` (QuestRead).

#### Admin

| Method / path | Auth | Body / query | Response |
|---|---|---|---|
| `GET /locations/admin/locations/{location_id}/boards` | `require_permission("locations:read")` | — | `List[QuestBoardAdmin]` (incl. inactive) |
| `POST /locations/admin/locations/{location_id}/boards` | `locations:update` | `QuestBoardWrite` | `QuestBoardAdmin` (201-style 200 like gathering nodes) |
| `PUT /locations/admin/boards/{board_id}` | `locations:update` | `QuestBoardWrite` (partial: all fields optional) | `QuestBoardAdmin` |
| `DELETE /locations/admin/boards/{board_id}` | `locations:update` | — | `{"detail": "Доска удалена", "detached_quests": n}` |
| `GET /locations/admin/quests` (existing) | `get_admin_user` | new query `board_id`, `source` = `npc\|board\|none` (`none` = board quests with `board_id NULL`) | `List[QuestListItem]` |
| `POST` / `PUT /locations/admin/quests…` (existing) | `get_admin_user` | new fields below | `QuestRead` |

`QuestBoardWrite` (Pydantic v1): `name: constr(strip_whitespace=True, min_length=1, max_length=100)`, `description: Optional[constr(max_length=500)]`, `is_active: bool = True`, `access_conditions: Optional[List[DialogueConditionValue]]` (≤`DIALOGUE_CONDITIONS_MAX`, duplicates collapse, `[]`→NULL; referenced quests/items/regions existence-checked in crud like dialogue conditions), `faction_id/min_faction_rank_id: Optional[conint(ge=1)]` (existence + rank-belongs-to-faction checked in crud like quests, FEAT-205), `sort_order: conint(ge=0, le=1000) = 0`. `QuestBoardAdmin` = all columns + `quests_count`, `active_quests_count`.

`QuestCreate` / `QuestUpdate` new fields: `source_type: Optional[str]` (`'npc'|'board'`, create default `'npc'`), `npc_id: Optional[int]` (create: required iff source npc), `board_id: Optional[conint(ge=1)]`, `customer_text: Optional[constr(strip_whitespace=True, max_length=120)]`, `customer_npc_id: Optional[conint(ge=1)]`, `notice_style: Optional[str]` (∈ `QUEST_NOTICE_STYLES` or `''`/None = auto), `seal_color: Optional[str]` (∈ `QUEST_SEAL_COLORS`). `validate_turn_in_mode` accepts `'board'` (message updated). Cross-field validation in crud (has the DB): D1 invariant, board / NPC / customer NPC existence (`is_npc=1`), D2 board-only customer fields, D6 (`'board'` only for board source; `'npc'` on a board quest needs `turn_in_npc_id`), D13 deliver targets. For PUT the validation runs on the **merged** state (stored + patch). All errors 400 with Russian `detail`.

`quest_admin_warnings` new / changed texts (never raise on NULL giver): «Доска удалена — задание без источника, игрокам не видно», «Доска выключена — задание не видно игрокам» (+ for turn-in `board`: «…, взятые сдаются из журнала»), «Сдача у НПС: не выбран НПС для сдачи» (board quest without `turn_in_npc_id`, defensive), D10 dialogue warning.

### 3.4 Security Considerations

- **Authentication**: player board reads use `get_optional_user` + `require_private_access` (private: they expose `player_status`, requirement results, turn-in readiness). Accept / complete keep `get_current_user_via_http` + `verify_character_ownership` + `check_not_activity_locked`. Admin: `locations:read/update` for boards, `get_admin_user` for quests (existing).
- **Authorization / anti-cheat**: place is enforced **server-side** (D8/D9) — the client cannot take a board quest without being in the board's location with an open `board` gate, cannot take a board quest via the NPC flow (no `board_id` → 409), cannot take it at another board (409), cannot turn in a `board`-mode quest elsewhere (409). Board quest texts are not returned without the gate / with a locked board. Secret faction names are not leaked through locked boards.
- **Input validation**: Pydantic lengths and enums (`source_type`, `notice_style`, `seal_color` from closed sets — seal colour becomes a CSS class only through a frontend whitelist map, never interpolated); access conditions via the existing normalizer; all ids `ge=1` and existence-checked; SQL only parameterized (`text()` with binds / `_in_params`).
- **Rate limiting**: none new — same class of endpoints as `/npcs/{id}/quests` (global Nginx limits apply).
- **Errors**: Russian, no internals.

### 3.5 Backend internals

- `schemas.py`: `QUEST_SOURCE_NPC/BOARD`, `QUEST_TURN_IN_BOARD`, `QUEST_TURN_IN_MODES` += board, `QUEST_NOTICE_STYLES`, `QUEST_SEAL_COLORS`, `QUEST_RP_POST_INTENTS` += `"board"`, board schemas, `DialogueConditionValue` reused for boards.
- `crud.py`: `GATED_POST_TYPES` / `GATE_SYMBOL_COST` / `GATE_LABELS` (`"board": "изучения доски"`) / `TARGETLESS_GATE_TYPES` / `normalize_gates` / `validate_gate_shape` / `_GATE_TARGET_KIND["board"] = None` (no target lookup in `_resolve_gate_targets`); board CRUD; `board_access(session, character_id, boards)` → `{board_id: (locked, locked_reason, requirements)}` (faction gate + conditions, one `RequirementContext`); `_quest_cards` extraction (D14); `get_board_quests`, `get_location_boards`, `get_board_turn_in_offers`; `resolve_turn_ins` with a `board` branch (one batched board read; output dict gains `board_id`, `board_name`); `journal_turn_in_fields` += `turn_in_board_id/name`, `can_turn_in_from_journal` stays `mode == journal`; `turn_in_wrong_place_message` board wording; `effective_notice_style(quest)`; `get_client_location_details` += `boards`.
- `main.py`: `_require_board_gate`, `MSG_BOARD_GATE`, `MSG_BOARD_NOT_HERE`, `MSG_TAKE_AT_BOARD`, `MSG_TAKEN_FROM_NPC`; new routes; accept / complete branches; gold + reputation region via the anchor.
- `quest_anchor.py` (new, D5).
- `quest_requirements.py`: `RequirementContext.quest_region(npc_id, board_id)` (cached; uses `quest_anchor`) replaces the `npc_region` call in `_eval_reputation_tier` (`params.get("region_id") or await ctx.quest_region(params.get("npc_id"), params.get("board_id"))`); `quest_requirements()` adds `"board_id": quest.board_id` to the reputation params.
- `quest_failure.py`: `fail_requirements / condition_texts / met_condition` take `board_id=None` (kw) and inject it next to `npc_id`; `check_fail_conditions` SQL selects `q.board_id`.
- `reputation_read.quest_reward_region(session, npc_id, character_id, board_id=None)` → `quest_anchor.anchor_location_id`, fallback the character's location.
- `quest_notify.py`: None-safe; board wording (`MSG_READY_AT_BOARD = " на доске «{board}»"` + `MSG_PLACE`), unlock place for board quests = board name + location; SQL selects `board_id` (and joins `quest_boards` / `Locations`).

### 3.6 Null-giver / region checklist (each item is owned by Task 1 or 2 and tested in Task 5)

| Place (analysis §1 table) | Handling |
|---|---|
| `models.py:534` nullable | migration 068 + model |
| `schemas.py:2004` QuestCreate.npc_id required | Optional + crud cross-validation |
| `schemas.py:2108/2155` QuestRead/ListItem.npc_id | Optional |
| `schemas.py:2433` ActiveQuestRead.npc_id | Optional (journal must not 500) |
| `crud.py:7134-7137` admin warnings `int(None)` | None-safe + board warnings |
| `crud.py:7703` resolve_turn_ins `int(None)` | board branch; npc mode with no NPC id → journal fallback, never `int(None)` |
| `quest_notify.py:175/184` ready push | None-safe, board wording |
| `quest_notify.py:271/282` unlock push | place = board for board quests, None-safe |
| `crud.py:7220` create_quest `data["npc_id"]` | `.get`, per source |
| `crud.py:7288/8065` NPC filters | unchanged (board quests correctly excluded); admin list gains `board_id` / `source` filters |
| `crud.py:5173` delivery default recipient | D13 validation |
| `crud.py:7844` NPC turn-in offers | unchanged (safe); board offers separate |
| `crud.py:7953` completed history | + board name / customer |
| `crud.py:8120/8524`, `quest_failure.py:248-322` fail reputation region | `board_id` passed → anchor region |
| `quest_requirements.py:591`, `crud.py:8076/8185` quest reputation requirement | `board_id` in params → anchor region; NPC tier gate stays NPC-only (`if quest.npc_id`) |
| `main.py:4693/4870` gold treasury | `quest_anchor.anchor_location_id(npc_id, board_id)` → else character location |
| `main.py:4712/4890` reputation reward region | `quest_reward_region(..., board_id=quest.board_id)` |
| `main.py:3027`, `crud.py:4902-4905` dialogue give_quest | unchanged (rejects board quests) + D10 warning |
| Frontend QuestEditor per-NPC | source abstraction (Task 4) |

### 3.7 Frontend Components

Rules: TypeScript, Tailwind only (no new SCSS), no `React.FC`, `ModalShell` (portaled) for modals, every API error shown with a Russian toast/inline message (`apiErrorMessage`), 360px+ responsive. Read `docs/DESIGN-SYSTEM.md` §16 (Lore / Book surfaces) and §18 (modals).

**Shared / types**
- `src/types/quests.ts`: `QuestSourceType`, `NoticeStyle`, `SealColor`, `QuestBoardSummary`, `QuestBoardView`, `BoardQuestCard` (extends the NPC card type + `customer`, `notice`), journal/history new fields, `'board'` in the rp_post intent list and `TurnInMode`.
- `src/api/questBoards.ts` (new): `fetchLocationBoards`, `fetchBoardQuests`, `fetchBoardTurnIns`, `acceptBoardQuest(questId, characterId, boardId)`; admin: `fetchAdminBoards`, `createBoard`, `updateBoard`, `deleteBoard`.
- `src/index.css` (`@layer components`) + `docs/DESIGN-SYSTEM.md` §16: `wax-seal-red|black|green|blue|gold|purple` colour modifiers (red = current default look), `quest-board-surface` (wood via layered `linear-gradient`/`repeating-linear-gradient` + inner shadow, no new binary asset), `quest-note` (parchment: `paper.png` + `bg-parchment-*`, `shadow-page`), `quest-note-pin` / nail. Documented in the DS.

**Player** (`components/pages/LocationPage/`)
- `PlayersSection.tsx`: `WhoTab` += `'board'` («Доска», count = boards) shown only when `location.boards.length > 0`; tab body = `QuestBoardsTab` (board cards: name, description, gate hint, «Подойти к доске» → opens modal on that board).
- `QuestBoardModal/QuestBoardModal.tsx` (new, `ModalShell` largest size): board switcher (chips) when >1 board; fetches `/boards/{id}/quests` + `/turn-ins`; locked board → lock + «Нужно: …» list; `!gate_open` → closed note backs (`notes_count`) + hint «Напишите пост с намерением «Изучить доску», чтобы прочитать объявления»; open → `BoardNote` grid (desktop: free-ish masonry with deterministic rotation −3°..3° and size from `id`; mobile <640px: single-column stack, no rotation); turn-in block «Сдать» for ready `board` turn-ins using `useQuestTurnIn` with `boardId`.
- `QuestBoardModal/BoardNote.tsx`: three looks — `plain` (note on a nail), `wanted` («РАЗЫСКИВАЕТСЯ», mob portrait / silhouette, reward sum), `seal` (`wax-seal wax-seal-<color>` via a whitelist map); badges «Срочно» (time limit), «Для отряда» (is_party), lock (requirements unmet), dimmed (`player_status` active/taken).
- `QuestBoardModal/BoardNoteDetail.tsx`: opened note (large; fullscreen on mobile): customer, title, description, objectives, rewards + options (`QuestRewardChips`), labels (limit, cooldown, final failure, party, «Провал, если…»), buttons «Взять задание» / «Взять для отряда» (party confirm reusing the NpcQuestsModal flow) / disabled «Пока нельзя взять» with the reason; dispatches `QUEST_UPDATED_EVENT`; on success refetches board + gate.
- Reuse from `NpcQuestsModal.tsx` (requirement/fail-condition/time rendering, party result) by extracting small shared pieces into `components/pages/LocationPage/questCardParts.tsx` **only if** it is a pure move (NPC modal behaviour unchanged); otherwise import as is.
- `useQuestTurnIn.tsx` / `turnIn.ts`: `TurnInTarget.boardId?: number | null` → sent as `board_id`.
- Post intent: `gateConstants.ts` (`GATE_COST.board=500`, `GATE_LABEL.board='Изучить доску'`, `GATE_STYLE.board` icon 📜, `GATE_ORDER` += `'board'`, `TARGETLESS_GATES = new Set(['board'])`); `PostCreateForm.tsx` / `PostEditModal.tsx`: a targetless gate renders as one toggle chip («Изучить доски этой локации») when `gateOptions.board` is non-empty (= location boards) and is sent as `{action_type:'board', targets: []}`; `LocationPage.tsx` gate options `board: location.boards`; `PostCard.tsx` badge; `AdminNpcsPage/ObjectiveParamsEditor.tsx` intent list. `gateStatus.board` drives «доска открыта» in the tab.
- Journal: `ProfilePage/QuestsTab/QuestDetail.tsx` — giver line «Доска «X» (Локация)» / customer; turn-in line «Сдать на доске «X» (Локация)» + link to the location; `QuestHistoryList.tsx` board/customer when no NPC.

**Admin**
- `AdminLocationsPage/EditForms/EditLocationForm/QuestBoardsEditor/QuestBoardsEditor.tsx` (new), mounted in `EditLocationForm.tsx` next to `GatheringNodesEditor` (saved locations only): list (ExpandableList pattern from `components/Admin/ExpandableList` if it fits), create / edit (name, description, active, sort order, faction + rank pickers as in the quest editor, access conditions via `AdminNpcsPage/QuestConditionListEditor.tsx`), delete with confirm (shows detached count), and per board an expandable «Задания доски» = the generalized `QuestEditor` with `source={{kind:'board', boardId, boardName}}`.
- `AdminNpcsPage/QuestEditor.tsx`: props become `source: {kind:'npc', npcId, npcName} | {kind:'board', boardId, boardName}` (NPC call site in `NpcExpandedPanel.tsx` adapted, NPC behaviour unchanged); list by `?npc_id=` or `?board_id=`; payload `source_type` + `npc_id`/`board_id`; new block «Источник и объявление»: source switch (move to another NPC / board via `EntityPicker`), customer text + optional customer NPC picker, notice style (auto / plain / wanted / seal) + seal colour swatches; turn-in radio gains «У доски» (board source only), NPC turn-in picker required for board quests; deliver objective recipient required for board quests (client-side hint, server is authoritative); shows server `warnings`.
- Admin «без источника» list: a small filter in the quests admin entry point (if one exists) or inside `QuestBoardsEditor` («Задания без доски» via `?source=none`) with «Повесить на доску» action.

### 3.8 Data Flow

```
Take:   Player → «Доска» tab → QuestBoardModal
          GET /locations/{loc}/boards?character_id      → crud.get_location_boards (gate, access, counts)
          GET /locations/boards/{id}/quests?character_id          → _quest_cards + notice/customer (mob_templates SQL)
          POST /locations/quests/{qid}/accept {character_id, board_id}
             → main: quest.source_type=board → board_id match → _require_board_gate (location + action_gates 'board')
               → board_access (faction + conditions, region = board location) → crud.accept_quest (solo / party)
Post:   PostCreateForm {gates:[{action_type:'board', targets:[]}]} → POST /posts/ → action_gates(board, target NULL)
Turn-in: QuestBoardModal «Сдать» → POST /locations/quests/{qid}/complete {character_id, board_id, reward_option_id}
             → resolve_turn_in (mode board, board active) → board_id match → _require_board_gate
             → gold from treasury of quest_anchor location (board location) → reputation region = anchor region
             → (existing) inventory / attributes / character-service calls unchanged
Notify: quest_notify ready/unlock → «… на доске «X» (Локация)» (RabbitMQ general_notifications, unchanged channel)
```

---

## 4. Tasks (filled by Architect — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | **Backend foundation: schema, anchor, null-giver safety, admin.** Migration 068 + models (§3.2). `quest_anchor.py` (D5) and route EVERY region/location use through it (§3.6: requirements, fail conditions, gold, reputation reward). Make every null-giver site None-safe (§3.6 table, incl. `resolve_turn_ins`, `quest_admin_warnings`, `quest_notify` ready/unlock, schemas Optional). Turn-in mode `'board'` in `resolve_turn_ins` / `journal_turn_in_fields` / `turn_in_wrong_place_message` (D6). Quest admin: new fields + cross-validation D1/D2/D3/D6/D11/D13 on create and merged PUT, admin list filters `board_id` / `source`, new warnings (incl. D10). Board admin CRUD (§3.3 admin table, D4 validation, D12 delete). Journal/history new fields (`ActiveQuestRead`, `CompletedQuestRead`, `QuestRead`, `QuestListItem`). Notification board wording. Update `docs/services/locations-service.md` (tables, endpoints, intents). | Backend Developer | DONE | `services/locations-service/app/alembic/versions/068_quest_boards.py` (new), `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_anchor.py` (new), `app/quest_requirements.py`, `app/quest_failure.py`, `app/reputation_read.py`, `app/quest_notify.py`, `docs/services/locations-service.md` | — | `alembic upgrade head` then `downgrade -1` then `upgrade head` succeed on MySQL (idempotent re-run OK); `python -m py_compile` on all touched files passes; existing locations-service pytest suite passes unchanged (NPC regression); a board quest (npc_id NULL) can be created via admin and `/quests/active`, `/quests/completed`, `/admin/quests`, notifications do not raise; grep shows no remaining `int(q.turn_in_npc_id or q.npc_id)` / `int(d[2])`-style None-unsafe giver use; gold/reputation of a board quest resolve to the board's location region. |
| 2 | **Backend player flow + intent.** Intent `board` end-to-end (D7: `GATED_POST_TYPES`, `GATE_SYMBOL_COST`, `GATE_LABELS`, `TARGETLESS_GATE_TYPES`, `normalize_gates`, `validate_gate_shape`, `_GATE_TARGET_KIND`/`_resolve_gate_targets`, `schemas.QUEST_RP_POST_INTENTS`; create / move_and_post / edit / retro-request paths all accept it). `_require_board_gate` + messages (D8). `board_access` (D4). `_quest_cards` extraction from `get_available_quests_for_npc` with identical NPC output (D14); `notice` (read-time default, wanted mob from `mob_templates`) + `customer` blocks. Endpoints `GET /locations/{location_id}/boards`, `GET /locations/boards/{id}/quests`, `GET /locations/boards/{id}/turn-ins` (§3.3; register so they don't collide with `/{location_id}/...` routes). Accept (D9, solo + party leader) and complete (`board_id`, D8 without access) branches. `boards` in `get_client_location_details` + `LocationClientDetails` schema. | Backend Developer | DONE | `services/locations-service/app/crud.py`, `app/main.py`, `app/schemas.py`, `docs/services/locations-service.md` | #1 | `py_compile` passes; full locations-service pytest passes; a post with `{"action_type":"board","targets":[]}` of ≥500 chars creates one open gate with `target_ref NULL`; a 499-char one is refused; `GET /boards/{id}/quests` returns `quests: []` without the gate and cards with it; accept of a board quest without `board_id` → 409, with a wrong board → 409, from another location → 403, without the post → 403, with all conditions → 200 (solo and party leader); NPC quest accept/complete behave exactly as before; complete of a `board`-mode quest at the board works, elsewhere → 409, with board deleted → from the journal. |
| 3 | **Frontend player UI.** Types + `api/questBoards.ts`; DS extension (`wax-seal-*` colours, board / note classes in `index.css`, documented in `docs/DESIGN-SYSTEM.md` §16); «Доска» tab in `PlayersSection`; `QuestBoardModal` + `BoardNote` + `BoardNoteDetail` (§3.7: switcher, closed notes + hint without the post, lock list, 3 note styles, auto badges, accept solo / party, turn-in block via `useQuestTurnIn` with `boardId`, mobile stack + fullscreen note); targetless `board` intent in `gateConstants.ts` / `PostCreateForm` / `PostEditModal` / `PostCard` / `LocationPage` gate options; journal/history board texts (`QuestDetail.tsx`, `QuestHistoryList.tsx`). | Frontend Developer | DONE | `src/types/quests.ts`, `src/api/questBoards.ts` (new), `src/index.css`, `docs/DESIGN-SYSTEM.md`, `src/components/pages/LocationPage/PlayersSection.tsx`, `.../LocationPage/QuestBoardModal/*` (new), `.../LocationPage/LocationPage.tsx`, `.../LocationPage/gateConstants.ts`, `.../LocationPage/PostCreateForm.tsx`, `.../LocationPage/PostEditModal.tsx`, `.../LocationPage/PostCard.tsx`, `src/components/ProfilePage/QuestsTab/useQuestTurnIn.tsx`, `.../QuestsTab/turnIn.ts`, `.../QuestsTab/QuestDetail.tsx`, `.../QuestsTab/QuestHistoryList.tsx` | #2 (contract in §3.3 — may start on mocks after #1) | `npx tsc --noEmit` and `npm run build` pass (in the frontend container); no `React.FC`, no new SCSS; every API call has a Russian error message; at 360px the tab, the modal, the note stack and the opened note fit without horizontal scroll; without a «Изучить доску» post the notes are closed with the hint; after the post the notes open, a quest can be taken (solo / party), a ready board quest can be turned in from the modal; NPC quest modal works as before. |
| 4 | **Frontend admin.** `QuestBoardsEditor` in `EditLocationForm` next to `GatheringNodesEditor` (CRUD, access conditions via `QuestConditionListEditor`, faction + rank, delete confirm with detached count, per-board «Задания доски»). Generalize `QuestEditor` to `source` prop (NPC call site in `NpcExpandedPanel.tsx` adapted, NPC behaviour unchanged): source switch / move, customer text + customer NPC, notice style + seal colour swatches, turn-in «У доски», required NPC turn-in picker and deliver recipient for board quests, warnings. «Задания без доски» list (`?source=none`). `ObjectiveParamsEditor` intent list += `board`. | Frontend Developer | DONE | `src/components/AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx`, `.../EditLocationForm/QuestBoardsEditor/*` (new), `src/components/AdminNpcsPage/QuestEditor.tsx`, `src/components/AdminNpcsPage/NpcExpandedPanel.tsx`, `src/components/AdminNpcsPage/ObjectiveParamsEditor.tsx`, `src/api/questBoards.ts`, `src/types/quests.ts` | #1 (can run in parallel with #3; coordinate shared `types/quests.ts` / `api/questBoards.ts` — #3 creates them, #4 extends) | `tsc` + `build` pass; an admin with `locations:update` can create / edit / disable / delete a board and edit its conditions; a board quest can be created, edited, moved NPC↔board; server 400 messages are shown; NPC quest editing in the NPC admin is unchanged; responsive at 360px. |
| 5 | **QA tests (backend).** New `tests/test_quest_boards.py` (+ QA file) on the SQLite fixtures: board CRUD + validation + delete detaches quests (`board_id NULL`, quest kept) + auth (`locations:update` / 403 without); quest admin cross-validation (D1, D2, D6, D13, moving NPC↔board, merged PUT); intent `board` (targetless create/edit/retro request, cost 500, `target_ref NULL`, unknown-target payload tolerated, expire on leaving); board endpoints (`gate_open`, `quests: []` without gate / locked board, secret faction → «Закрыто» without name, `notes_count`, notice default `wanted` for kill_mob main objective and explicit style kept, wanted mob portrait); accept gating (no board_id / wrong board / other location / no post / access unmet / inactive / orphaned → expected codes; NPC route with `board_id` on NPC quest → 409); party accept at board (leader with gate OK, non-leader 403, member without gate still joins); turn-in `board` (right board ✓, wrong place 409, no gate 403, board disabled/deleted → journal fallback); region anchor (board quest `min_reputation_tier` and reputation fail condition judged in the board's region, gold paid from the board location's treasury, reputation reward region = board region, deleted board → character location); null-giver safety (`/quests/active`, `/quests/completed`, `/quests/failed`, admin list/read + warnings, ready/unlock notifications for board quests — no exceptions, board wording); **NPC regression** (NPC list output identical to pre-refactor fixture, accept/complete/turn-ins/dialogue give_quest unchanged, dialogue give_quest of a board quest rejected); security (SQL-injection strings in board name / customer text stored verbatim, XSS payload returned escaped-as-data, invalid `seal_color` / `notice_style` 422/400, stranger reading another character's board view 403). | QA Test | DONE | `services/locations-service/app/tests/test_quest_boards.py` (new), `services/locations-service/app/tests/test_quest_boards_qa.py` (new), fixtures in `app/tests/quest219_sqlite.py` if a `quest_boards` table helper is needed | #1, #2 | All new tests pass; the whole locations-service suite passes (`pytest` in the container); each item of §3.6 has at least one test. |
| 6 | **Review.** Full checklist: §3.6 table item by item, migration up/down on MySQL, py_compile, pytest, tsc + build, CLAUDE.md frontend rules (Tailwind, TS, no React.FC, DS, 360px, errors in Russian), live check: create a board in admin → write «Изучить доску» post → take a board quest (solo + party) → progress → turn in at the board; NPC quest flow unchanged; journal / notifications texts. | Reviewer | DONE | all | #1, #2, #3, #4, #5 | Checklist passed, live verification without console / 500 errors. |

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS

Scope: full uncommitted change set since 7fe82a9 (37 modified + 10 new files; locations-service, frontend, docs).

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS (exit 0)
- [x] `npm run build` (frontend container) — PASS (only the usual chunk-size warning)
- [x] `py_compile` — PASS (crud, main, models, schemas, quest_anchor, quest_failure, quest_notify, quest_requirements, reputation_read, migration 068, 3 new test files)
- [x] `pytest` locations-service, full suite in Docker (`--asyncio-mode=auto`) — PASS: 4728 passed, 9 skipped
- [x] `docker compose config -q` — PASS
- [x] Live verification (Chrome, http://localhost) — PASS

#### Live Verification Results
- Page tested: `/location/197` (Холм Эха) as Аэлис (761, gate open) and Годрик (764, no gate), `/profile` → Задания, `/admin/locations` → Холм Эха editor.
- «Доска» tab visible (2 boards), hint text switches with the gate state.
- Without a post (Годрик): closed note backs + «Напишите пост с намерением «Изучить доску»…»; `GET /boards/1/quests` → `gate_open=false, quests=[]`, `notes_count=3`.
- Locked board 2: lock + «Нужно: ✗ уровень 99», closed notes.
- Post with the «Изучить доски этой локации» chip (counter 547/500) via `move_and_post` → `action-gate/status` = `{"board":[null]}`, notes open: plain (pin), seal (blue), wanted (mob portrait + «Награда: 200»); markers «Срочно» / «Для отряда» / «Взято» / «Выполнено» correct.
- Taken solo: 990034 (Аэлис), 990032 (Годрик). Second plain post progressed the rp_post objective; push «Задание … можно сдать на доске «Доска старосты» (Холм Эха)»; «Сдать» block in the modal → 200, block disappears.
- Server gating via direct API calls: no post → 403 «Нужен пост-намерение «Изучить доску» в этой локации»; no `board_id` → 409 «Это задание берут на доске «Доска старосты» (Холм Эха)»; `board_id` on NPC quest 990030 → 409 «Это задание выдаёт житель»; complete without / with wrong `board_id` → 409 «Сдать это задание можно на доске …».
- Journal: active «С доски «Доска старосты» (Холм Эха) · заказчик: Орден охотников», party block; history «Обычный · Староста Холма Эха»; `/quests/active` fields `turn_in_board_name`, `board_location_name` correct.
- NPC regression: `/npcs/33/quests` (7 cards, no board keys), `/npcs/63/turn-ins`, `/admin/quests?npc_id=33` → 200.
- Admin: «Доски объявлений» block (2 boards, counts, «Задания (3)», «Задания без доски», «+ Новая доска»), quest editor «Источник задания» (Житель / Доска, board picker, Заказчик 18/120, житель-заказчик, Авто/Записка/Розыск/С печатью + 6 swatches). Nothing saved.
- 360px (iframe): board turns into a single-column stack, opened note fits, `scrollWidth 341 ≤ clientWidth`, no element past the right edge.
- Console errors: NONE. Network: all 200 except the 403/409/404 I triggered on purpose.

#### Checklist notes
- §3.6 null-giver table: every row handled (schemas Optional, `resolve_turn_ins` / admin warnings / `quest_notify` ready + unlock None-safe, `create_quest` `.get`, D13 incl. stage objectives, fail / requirement / gold / reputation regions through `quest_anchor`). Covered by `test_quest_boards_foundation/player/qa.py`.
- Server-side gating: accept (D9: place + gate + access, caller = party leader), complete (D8 without access) — confirmed in code and live. An NPC quest without `board_id` adds only one `SELECT source_type` read; behaviour unchanged.
- Security: player board routes use `get_optional_user` + `require_private_access`; admin boards `locations:read/update`; board quests `get_admin_user`. All SQL parameterized (`_in_params`). Seal colour closed palette on the server + `SEAL_CLASS` whitelist on the client; no `dangerouslySetInnerHTML`. Secret faction board → «Закрыто» only; note texts not returned without the gate or on a locked board.
- Migration 068: idempotent (schema checks), revision id 16 chars, `ix_quest_boards_location` (location_id leftmost) backs `fk_quest_boards_location`, `ix_quests_board` backs `fk_quests_board` (MySQL only), no ENUM, lossy downgrade documented. Local DB is at `068_quest_boards`, schema matches. Up/down was not re-run by me: a downgrade would wipe the local board test data (Backend Dev reported up/down/up done in task #1).
- Frontend rules: all new files `.tsx`/`.ts`, no `React.FC`, no `any`, no new SCSS (new classes are DS extensions in `@layer components` of `index.css`, documented in DESIGN-SYSTEM §16), every API call has a Russian toast / inline error.
- Docs: `docs/services/locations-service.md` and `docs/DESIGN-SYSTEM.md` updated. `docs/ISSUES.md`: no changes needed.

#### Open point — rp_post «Изучить доску» without a location
Not a bug. A target-less rp_post objective matches a post in any location (`QUEST_TARGETED_TYPES`: NULL target = any; the admin hint also says «без локации — в любой»). I confirmed the matcher with an ad-hoc test (`rp_post`, target NULL, `{"intent":"board"}` + event intents `[{"action_type":"board","targets":[]}]` → counted; `npc_dialogue` intent not counted). The most likely reason for what the Frontend Dev saw is timing: only posts written **after** the quest is taken count. A quest whose objective is itself «Изучить доску» therefore needs a second such post after the take, because the first post was needed to open the board. This is the same for every intent (FEAT-219 behaviour). Suggest that content authors don't use «Изучить доску» as the objective of a quest taken from a board.

#### Pre-existing issues noted
None new.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-13 — PM: фича создана. Пользователь одобрил доски, оформление записками, вкладку-модалку, пост «Изучить доску», сдачу по настройке задания (житель/доска/журнал). Делать по этапам.
[LOG] 2026-12-13 12:19 — Analyst: анализ завершён. Затронуты locations-service (основное), frontend, при желании user-service (новое разрешение). Главный риск — места, где «выдающий НПС» обязателен (журнал упадёт с 500, уведомления — с TypeError); список в разделе 2.
[LOG] 2026-12-13 12:40 — Architect: спроектировано 6 задач (2 backend, 2 frontend, QA, ревью), 9 API-контрактов + миграция 068; доска — объект локации, один пост «Изучить доску» открывает все доски локации, регион задания с доски считается по локации доски.
[LOG] 2026-12-13 14:30 — Backend Dev: задача #1 готова. Миграция 068_quest_boards (таблица досок, npc_id стал необязательным, источник/доска/заказчик/вид объявления у заданий) применена локально, откат и повтор проверены. Добавлен quest_anchor.py — регион и казна задания с доски считаются по локации доски. Все места, где падало бы без выдающего НПС (журнал, история, подсказки админки, уведомления), исправлены; сдача «у доски» с откатом в журнал; админка досок (CRUD, удаление отвязывает задания) и проверки полей задания. Тесты: tests/test_quest_boards_foundation.py (21), весь набор locations-service зелёный.
[LOG] 2026-12-13 16:10 — Backend Dev: задача #2 готова. Намерение «Изучить доску» (без цели, 500 символов, один гейт на всю локацию) во всех списках backend; доступ к доске (условия + фракция, секретная — «Закрыто»); карточки заданий вынесены в общий _quest_cards (список НПС не изменился); эндпоинты /{location_id}/boards, /boards/{id}/quests, /boards/{id}/turn-ins; взятие с board_id (соло и лидер отряда) и сдача у доски с проверкой места и поста; доски в client/details. Тесты: tests/test_quest_boards_player.py, весь набор locations-service — 4616 passed.

[LOG] 2026-12-13 16:10 — Frontend Dev: задача #4 готова. В редакторе локации появился блок «Доски объявлений» (создание/правка/выключение/удаление доски с подсказкой, сколько заданий останется без источника; условия доступа через общий редактор условий, фракция и звание, порядок), у каждой доски — «Задания доски» на общем редакторе заданий. Редактор заданий обобщён на источник (житель/доска, перенос между ними), заказчик + житель-заказчик, вид объявления (авто/записка/розыск/печать с палитрой из 6 цветов), сдача «У доски», обязательный НПС сдачи и получатель доставки для заданий с доски, ошибки 400 видны в блоке. Список «Задания без доски» с кнопкой «Повесить на доску». Намерение «Изучить доску» добавлено в задачу «Отыграть пост» (без цели). Блок досок вынесен под форму локации (вне <form>, чтобы кнопки редактора заданий не отправляли форму). tsc и build в контейнере — зелёные.
[LOG] 2026-12-13 17:30 — QA: задача #5 готова. Добавлен tests/test_quest_boards_qa.py (112 тестов): админка досок по HTTP (права locations:read/update, 401/403, валидация 422, удаление отвязывает задания), проверки полей задания (печать/вид/источник/заказчик), доступ к доске (условия, звание, секретная фракция «Закрыто»), взятие/сдача (чужой персонаж, отрицательные и огромные id, отряд), регион по локации доски (требование и провал по репутации, казна, награда репутацией), журнал/история/уведомления без выдающего НПС, регрессия списка НПС против эталона до рефакторинга (git 7fe82a9), SQL-инъекции и XSS хранятся как текст. Багов в продукте не найдено. Весь набор locations-service: 4728 passed, 9 skipped.
[LOG] 2026-12-13 17:45 — Frontend Dev: задача #3 готова. Во «Кто здесь» появилась вкладка «Доска» (только если в локации есть доски), «Подойти к доске» открывает модалку: деревянная доска с записками (обычная на гвозде, «Разыскивается» с портретом моба и наградой, с восковой печатью 6 цветов), пометки «Срочно» / «Для отряда» / замок / приглушено, переключатель досок, закрытая доска с «Нужно: …», без поста — закрытые записки и подсказка. Раскрытая записка: заказчик, текст, цели, награды и варианты, метки, «Провал, если», где сдавать, «Взять задание» / «Взять для отряда» (общий диалог отряда вынесен в QuestPartyDialogs, окно НПС использует его же) / «Пока нельзя взять». Блок «Сдать» на доске (useQuestTurnIn с boardId). Намерение «Изучить доску» в форме поста и в правке поста одной кнопкой без цели, значок на посте, подпись в очереди модерации. Журнал: «С доски «…» (локация) · заказчик», «Сдать на доске «…» (локация)» + «Перейти в локацию», в истории — заказчик/доска. Классы wax-seal-<цвет>, wax-seal-sm, wood-board, board-note(-wanted/-pin) в index.css и DESIGN-SYSTEM §16. tsc и build в контейнере — зелёные. Живая проверка на Холме Эха (197): доски созданы, без поста — закрыто, пост «Изучить доску» открыл записки, задание взято и сдано на доске, групповое взято лидером (3 участника), ширина 360 px без горизонтальной прокрутки, ошибок в консоли нет.
[LOG] 2026-12-13 14:55 — Reviewer: проверка завершена, результат PASS. tsc/build зелёные, весь набор locations-service 4728 passed / 9 skipped, py_compile ок. Вживую на Холме Эха: без поста доска закрыта, пост «Изучить доску» открыл записки (обычная/печать/розыск), задание взято и сдано у доски, сервер не даёт взять/сдать не на той доске или без поста, журнал и история с доской и заказчиком, админка досок и редактор источника работают, 360px без прокрутки, ошибок в консоли нет. «Отыграть пост» без локации считается в любой локации (так задумано); засчитываются только посты, написанные после взятия задания.
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Доски объявлений готовы (ревью PASS, без правок).

- В локации появилась вкладка «Доска» в блоке «Кто здесь»; модалка с деревянной доской и записками трёх видов: обычная, с цветной печатью (6 цветов), «Разыскивается» с портретом моба. Пометки «Срочно», «Для отряда», замок, «Взято»/«Выполнено».
- Новое намерение поста «Изучить доску» (500 символов, без цели, открывает все доски локации).
- Задание берётся у жителя или с доски; сдача из журнала, у жителя или у доски. Сервер проверяет: персонаж в локации доски, свежий пост, доступ к доске.
- Доступ к доске: условия (как у заданий) + фракция и ранг; тайная фракция показывается как «Закрыто».
- Марки, репутация и проверки репутации для заданий с доски считаются по краю доски.
- Админка: «Доски объявлений» в редакторе локации, источник задания/заказчик/вид объявления в редакторе задания, список «Задания без доски».
- Тесты: locations 4728 passed; tsc и build чистые; живая проверка в Chrome.

Решения по умолчанию: несколько досок в локации; свежесть поста как у «Диалога с НПС»; «Разыскивается» по умолчанию для заданий «убить конкретного моба»; удалённая доска → сдача из журнала; сдача у доски не перепроверяет условия доступа.
Заметка для авторов заданий: цель «Отыграть пост» с намерением «Изучить доску» считает только посты после взятия задания.

