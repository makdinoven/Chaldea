# FEAT-224: Персональные задания от ГМа

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-13 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Серия «Источники заданий»: FEAT-222 доски (DONE) → FEAT-223 предметы и места (DONE) → **FEAT-224 персональные задания от ГМа (этот файл)** → FEAT-225 книги и загадки.

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Модератор (ГМ) выдаёт сюжетное задание конкретному персонажу (или нескольким) — без жителя, доски, записки
или находки. Пользователь отметил это как важное. Вся механика заданий (цели, этапы, развилки, сроки, провал,
групповые, награды на выбор, сдача из журнала / у жителя / у доски) работает без изменений.

### Бизнес-правила (решения по умолчанию PM)

**Персональное задание**
- Новый источник задания — **«Персональное»**. Такое задание нигде не висит (ни у жителя, ни на доске, ни в
  записке/находке); получить его можно только из рук ГМа.
- ГМ может выдать **и любое другое задание** (от жителя, с доски и т.д.) конкретному персонажу напрямую —
  например, чтобы вернуть игроку задание после сбоя.
- При выдаче ГМ выбирает:
  - **кому** — один или несколько персонажей (поиск по имени);
  - **как** — «Предложить» (игрок решает сам, по умолчанию) или «Сразу в журнал»;
  - **игнорировать требования** — по умолчанию нет (если требования не выполнены — выдача этому персонажу
    отклоняется с причиной); с галочкой — выдаётся всё равно;
  - необязательное **личное сообщение** от ГМа (пара строк, видно игроку при получении).
- Персональное групповое задание: выдаётся лидеру отряда, дальше как обычное групповое.

**Игрок**
- «Предложить»: приходит уведомление «Вам предложено задание «…»», в журнале сверху блок
  **«Предложенные задания»** с карточкой (цели, награда, метки, сообщение ГМа) и кнопками
  **«Принять»** / **«Отказаться»**. Принятие — по обычным правилам (бой/тюрьма и т.п. мешают как обычно).
- «Сразу в журнал»: задание появляется в активных, уведомление «Вам выдано задание «…»».
- В журнале у задания подпись «Выдано: <имя ГМа или «Летописец»>» (по умолчанию показываем подпись
  «Летописец», имя модератора не раскрываем).
- Предложение не сгорает само; ГМ может его отозвать.

**ГМ / админка**
- В редакторе задания источник «Персональное».
- Кнопка **«Выдать персонажу»** у любого задания (диалог: персонажи, режим, игнорировать требования, сообщение).
- Список выданных: кому, когда, кем, статус (предложено / принято / отказался / отозвано), «Отозвать» для
  непринятых. Для уже принятых — существующие инструменты прогресса (перевести этап, провалить).
- Журнал действий: кто кому что выдал (аудит).
- Право: новое `quests:assign` (модераторы и выше; админ получает автоматически).

**Край для наград/репутации** — место сдачи (житель/доска); при сдаче из журнала — место персонажа при
принятии (как у записок, FEAT-223).

### Edge Cases
- Персонаж уже имеет это задание активным / выполнил неповторяемое / на откате — выдача отклоняется с причиной
  (без галочки «игнорировать требования» и даже с ней для «уже активно»).
- Персонаж удалён — предложение исчезает.
- Задание выключено/удалено после предложения — предложение показывается как недоступное, принять нельзя.
- Массовая выдача: ответ по каждому персонажу (выдано / причина отказа).

### Решения по умолчанию (сообщить пользователю в итоговом отчёте)
- По умолчанию «Предложить», а не «Сразу в журнал».
- Подпись «Летописец» вместо имени модератора.
- Право `quests:assign` у модераторов и выше.
- Предложение не сгорает, ГМ может отозвать.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

All paths relative to `services/`. LS = `locations-service/app/`, US = `user-service/`, FE = `frontend/app-chaldea/src/`. Line numbers = working tree with FEAT-222/223 uncommitted changes (2026-12-13).

### Affected Services

| Service | Type of changes | Files |
|---------|-----------------|-------|
| locations-service | source `'personal'` in every source switch; new `quest_assignments` table + `character_quests.assignment_id`; admin assign / list / revoke / character search; player offers list / accept / decline; requirement-bypass variant of the take checks; anchor; journal fields; notifications | LS `schemas.py`, `crud.py`, `main.py`, `quest_anchor.py`, `quest_failure.py`, `quest_notify.py`, new `quest_assign.py`, `models.py`, new migration `070_*` |
| user-service | new permission `quests:assign` (migration `0037`), RBAC test section | US `alembic/versions/0037_*.py`, `tests/test_rbac_permissions.py` |
| frontend | QuestEditor source «Персональное», «Выдать персонажу» dialog, assignments panel, admin page for personal quests; journal «Предложенные задания» block; journal signature «Выдано: Летописец» | see §3.7 |
| notification-service, character-service | none (existing `general_notifications` / category `progress`; character search served by locations-service, see §5) | — |

### Existing Patterns
- locations-service: async SQLAlchemy, ORM + raw `text()`, Pydantic v1, Alembic auto-migration (`alembic_version_locations`, head `069_quest_items_places`, LS `alembic/versions/069_quest_items_places.py`), idempotent migrations (`_tables/_columns/_index_names/_fk_names`), FK on existing tables MySQL-only, named FK-backing indexes, revision id ≤32 chars, SQLite test fixtures from `models.py` (new columns need `server_default`). One-active-row trick: stored generated column `active_slot` + `UniqueConstraint('character_id','quest_id','active_slot')` (`models.py:726-731, :759`) — works on SQLite fixtures too.
- user-service: permissions seeded by idempotent SELECT-then-INSERT migrations; latest `0036_quest_progress_perm.py` (`revision='0036'`, `down_revision='0035'`, `PERMISSIONS = [("quests","progress",…)]`, `ROLE_ACTIONS = {3: ["progress"]}` — Moderator role_id 3; Admin role_id 4 automatic; Editor 2 nothing). Next = `0037`.

### 1. Every `source_type` switch (must learn `'personal'`)

| Place | Current | Needed |
|---|---|---|
| LS `schemas.py:1886-1890` `QUEST_SOURCE_*`, `QUEST_SOURCES`; `:2019` validator | 4 values | + `QUEST_SOURCE_PERSONAL = "personal"` (fits `VARCHAR(10)`, no migration for the value), message «Источник: npc, board, item, place или personal» |
| LS `main.py:4153` admin list `source` regex `^(npc|board|item|place|none)$`; `crud.py:7868` `QUEST_SOURCE_FILTERS`, `:7890-7899` `none` semantics | 4 + none | + `personal` (never «none») |
| LS `crud.py:7387-7447` `validate_quest_source` — explicit branches, `elif source_type != ITEM: raise MSG_SOURCE_UNKNOWN` (`:7439`) | personal → **400 unknown** | branch: nothing source-specific; falls to the giver-less tail (turn-in board, NPC turn-in needs `turn_in_npc_id`, deliver needs `target_npc_id`) |
| LS `crud.py:7770-7784` create (`source_type` branches, `keeps_note_look`), `:8097-8125` merged PUT + switching away clears old source data, `:8235-8246` | 4-way | personal: `npc_id`, `board_id`, customer, notice look, `place_*`, `discovery_*`, item links forced NULL / deleted (like item/place) |
| LS `crud.py:7458-7522` `quest_source_warnings` | `source != npc` → turn-in NPC missing / `give_quest` dialogue warning | personal inherits both (good); no extra warning |
| LS `crud.py:7684-7729` `quest_read` / list items | per-source extras | personal: none (+ assignment counters, §3) |
| LS `main.py:1197-1233` `_require_source_take` (`via` None/item/place) + generic accept gate `main.py:4369-4372` (`quest_source not in (None, npc)` → helper) | personal would fall into the **board** tail (`board = None` → 404 «Квест не найден или неактивен») — accidentally closed but with a wrong message | explicit branch: personal → 409 `MSG_TAKE_PERSONAL` unless `via='gm'`; `via='gm'` (offer accept / direct assign) returns for **every** source (no board/place/note checks) |
| LS `main.py:3106-3112` dialogue `give_quest` (`quests.npc_id = :n`) | rejects giver-less | unchanged (personal has `npc_id` NULL) |
| NPC lists (`npc_id` filter), board lists (`board_id`), `quest_sources.quest_for_item` (`source_type='item'`, `quest_sources.py:79`), discoveries (`'place'`, `:294`) | — | never see personal quests (verify, no change) |
| LS `quest_notify.py:309-356` `build_unlock_messages`: item skipped, place → discovery, **everything else → «Доступно новое задание «Y»»** (no NPC → no place suffix) | a personal quest in a chain would be announced to everyone who completes the prerequisite | skip `personal` (like item) |
| LS `quest_notify.py:~170-245` ready push | turn-in place generic | unchanged |
| LS `quest_anchor.py:106-153` `is_sourceless_anchor`, `item_needs_row_anchor`, `ref_params`/`ref_from_params`, `anchor_location` (item: turn-in NPC/board else `row_anchor_location_id`) | item/place only | personal = exactly the item rule (brief: turn-in place, else character location at accept) |
| LS `crud.py:9278-9285` `_accept_anchor` (writes `character_quests.anchor_location_id` only for item) | item | + personal |
| LS `crud.py:9651`, `quest_failure.py:327` (`row[..] in (ITEM, PLACE)` → use the row anchor) | item/place | + personal |
| LS `quest_requirements` `min_reputation_tier` region via `ref_params` (FEAT-223 D15) | item: before accept = character's current location | personal: same |
| LS `crud.py:9596-9632` `quest_source_extras` / `_journal_source_fields`; history `crud.py:8715`, failed `:10366-10409`; schemas `ActiveQuestRead` `:2774`, `CompletedQuestRead` `:2878`, `FailedQuestRead` `:2911` | source fields | + GM fields (signature, message) from the assignment, for **any** source received from a GM |
| FE `types/quests.ts:12` `QuestSourceType`, `:268` `questFoundSourceText`; `AdminNpcsPage/QuestEditor.tsx:193-237` `QuestEditorSource`, `sourceKey`, `sourceListParams` (returns `Record<string, number>`), `SOURCE_LABELS`, `QUEST_SOURCE_TYPES`, `:291` `initialForm`, `:1377-1410` `setSourceType`, `:1567-1620` source radio block | 4 values | + personal |

### 2. GM assignment bypassing place checks — accept internals
- `crud.accept_quest` (`crud.py:9309-9356`): refresh (`quest_failure.refresh_character`, commits failures) → quest exists & active (404) → character exists (404) → party quest → `_accept_party_quest` → `_take_block` → `_new_character_quest` (+ `anchor_location_id`, `source_item_id`) → **commit inside**; `uq_character_quest_active` IntegrityError → 400 «already accepted».
- `crud._take_block` (`crud.py:9190-9232`) is the single source of «may take»: faction gate (404 hidden / 403), NPC reputation gate, FEAT-219 requirements (level, prerequisites, reputation tier, fame) → 403 «Нужно: …»; already active → 400; completed non-repeatable / daily done today → 400; retake cooldown / final failure → 400. A `bypass` flag here (keep only «already active») is the minimal change for «игнорировать требования»; the brief keeps «уже активно» blocking even with the flag.
- `crud.accept_preflight` (`crud.py:9288-9306`, FEAT-223) = the caller's checks without writing — reusable for the «offer» pre-check at assign time.
- Party: `_accept_party_quest` (`crud.py:9359-9422`): 403 unless the caller leads a party; members checked with `_take_block`, skipped with reason; <2 participants → 400. `party_read.party_of(session, character_id)` gives `leader_character_id` and `members` — usable to redirect a party quest to the leader.
- Place/source checks live only in the route layer (`_require_source_take`), not in `accept_quest` → a GM path that calls `_accept_and_notify` (`main.py:4376-4393`) without the helper already bypasses board/item/place checks. `_accept_and_notify` passes `source_item_id`; it needs `bypass_requirements` + `assignment_id` pass-through.
- Busy guards on the player accept: `verify_character_ownership` (`main.py:267`) + `check_not_activity_locked` (`main.py:280` → `activity_lock.py:242`: dungeon run / knocked out). No battle / jail check on accept today («по обычным правилам» = these).

### 3. RBAC
- Seeding: user-service Alembic `0036_quest_progress_perm.py` is the template (idempotent permission row + `role_permissions` for role 3; downgrade deletes `user_permissions`/`role_permissions`/`permissions` of that row). Admin gets every permission automatically (`get_effective_permissions`).
- `US tests/test_rbac_permissions.py` (2134 lines): base synthetic seed of 8 permissions (`_seed_permissions` `:39`); per-module sections each with their own seed helper + fixture and hard-coded counts; the latest is `TestQuestProgressPermission` (`:1950-2134`: `_load_migration_0036`, `_SqliteBind`, `_run_0036` executes the real migration on SQLite, `_quest_progress_rows`, fixture `rbac_db_with_quest_progress`). **Caveat:** `test_quests_module_has_one` (`:2012`) asserts the `quests` module has exactly 1 permission in that fixture — a new `quests:assign` section must use its own fixture (or that test must be updated deliberately). CLAUDE.md §10.13: the new permission must be seeded explicitly in its own section.
- locations-service: `auth_http.require_permission("module:action")` (`auth_http.py:73-80`) checks `permission in user.permissions` from user-service `/users/me`; existing quest admin routes: CRUD `get_admin_user` (admin + moderator role), progress tools `require_permission("quests:progress")` (`main.py:4182-4243`).
- FE: `utils/permissions.ts` `hasPermission` / `hasModuleAccess`; `QuestEditor.tsx:541` `canMarkProgress = hasPermission(permissions, 'quests:progress')` → `QuestProgressPanel` (`:2254`); routes `ProtectedRoute requiredPermission=…` (`App.tsx`); admin index `Admin/AdminPage.tsx` `sections[]` with `module`.

### 4. Character search for the admin picker
- Existing: character-service `GET /characters/admin/list?q=&page_size≤100` (`character-service/app/main.py:622`, players only, `require_permission("characters:read")`), FE `api/adminCharacters.ts:26` `fetchAdminCharacterList`, `GET /characters/admin/{id}`. Moderators hold `characters:read` (US `0007` grants 9-27 to role 3), but a person granted `quests:assign` individually may lack it.
- Picker infrastructure: `components/Admin/DungeonsPage/editor/pickers.tsx` (`Kind` union `:18`, `search` map `:169`, `lookup` map `:234`, `EntityPicker` / `EntityListPicker`) — no `character` kind yet. Precedent of a locations-side user/character search by SQL: `episodes.py:677` (`users` LIKE … ESCAPE).
- Recommendation: a small locations-service search behind `quests:assign` (players only, name LIKE / id, ≤20, with level and location name) + a `character` kind in `pickers.tsx` — the dialog then depends on one permission only.

### 5. Notifications
`quest_notify.py`: `_publish(user_id, message, character_id, quest_id, kind, extra)` (`:94-100`) → RabbitMQ `general_notifications`, category `progress` (configurable/mutable by the player — `notification-service/app/notification_categories.py:30-45`; `system` is mandatory), `ws_type='quest_update'`, `ws_data={character_id, quest_id, kind}`. Kinds `:54-62`. Entry points own their session, swallow errors. FE `hooks/useWebSocket.ts:154-156`: `quest_update` → `/profile?tab=quests` (except `discovered`) and dispatches `QUEST_UPDATED_EVENT` (`:609-610`) — new kinds `offered` / `assigned` need **no** routing change. `notifications.message` is TEXT (room for the GM message).

### 6. Journal (player)
`ProfilePage/QuestsTab/QuestsTab.tsx` (469 lines): grid `lg:grid-cols-[392px_1fr]`; top `PendingRewardsBanner` (`:303`, `ProfileCard variant="accent" … lg:col-span-2`, hidden when empty) → view tablist Активные/Выполненные/Проваленные (`:312`) → panels. A «Предложенные задания» block fits right after `PendingRewardsBanner` (same span, hidden when empty, refreshed on `QUEST_UPDATED_EVENT` `:147`). Card body to reuse: `pages/LocationPage/QuestOfferCard.tsx` (FEAT-223; props `quest, accepting, onAccept, showSummary, hideTitle, ownBoardId, blockedHint`, `:48-60`; party confirm inside). Source line: `QuestDetail.tsx`, `QuestHistoryList.tsx`, `QuestFailedList.tsx` via `types/quests.ts:268 questFoundSourceText`.

### 7. Admin progress tools (already exist, reuse for accepted assignments)
`GET /locations/admin/quests/{id}/progress` (holders, search, paging), `POST /admin/quests/progress/{progress_id}` (custom objective), `PUT /admin/quests/progress/cq/{cq_id}/stage` (FEAT-220 move to stage), `POST /admin/quests/progress/cq/{cq_id}/fail` (FEAT-221, reason + scope) — all `quests:progress`, FE `AdminNpcsPage/QuestProgressPanel.tsx` (531 lines) mounted in `QuestEditor` for a saved quest. Nothing new needed for «принятые».

### 8. Audit
No generic admin-action log table exists (only domain-specific history: post versions/moderation in locations `040_post_versions`, economy ledgers, gold transactions in character-service). Admin actions are logged with `logger.info(... by user %s)` (`main.py:4208, :4225, :4241`). → the assignments table itself is the audit (who / whom / what / when / outcome), as §1 suggests.

### Risks
1. **Bypass leak** — a personal quest must not be takeable by the generic accept, NPC/board/item/place routes, or dialogue (today it would 404 by accident through the board tail of `_require_source_take`; needs an explicit 409 branch + tests).
2. **Requirement bypass scope** — `_take_block` is shared by every take and the card builder; a bypass flag must default to False and only the GM paths may pass True.
3. **Chain push leak** — `build_unlock_messages` would announce personal quests.
4. **Identity leak** — player payloads must never include `assigned_by_user_id` / username; only the constant signature «Летописец».
5. **Accept commits inside** — offer state update happens after `accept_quest` commits; a concurrent revoke/accept needs conditional updates (no double accept: `uq_character_quest_active` already guarantees one active row).
6. **Deleted quest / character** — a FK CASCADE on `quest_id` would erase audit rows; use SET NULL + title snapshot. Characters have no FK in this DB convention → hide via JOIN.
7. RBAC test hard-coded counts (`test_quests_module_has_one`).


---

## 3. Architecture Decision (filled by Architect — in English)

Changes: **locations-service**, **user-service** (one permission), **frontend**. No new service, no Nginx / Docker / env
change, no new inter-service HTTP call (notifications use the existing RabbitMQ publisher; character / user names are
read by SQL on the shared DB, existing convention).

### 3.1 Core decisions

| # | Decision |
|---|----------|
| D1 | **Source `'personal'`.** `schemas.QUEST_SOURCE_PERSONAL = "personal"`, `QUEST_SOURCES` 5-tuple (VARCHAR(10), no migration for the value). Invariants (create + merged PUT, `crud.py:7387-7447` / `:7770-7784` / `:8097-8125`): `npc_id`, `board_id`, `customer_text`, `customer_npc_id`, `notice_style`, `seal_color`, `place_location_id`, `discovery_text` forced NULL, item links deleted, `discovery_hidden_until_met`/`consume_source_item` back to defaults; switching away from personal needs nothing special. Validation = the giver-less tail already used by board/item/place: `turn_in_mode='npc'` needs `turn_in_npc_id`, `turn_in_mode='board'` needs `turn_in_board_id` (FEAT-223 D13), every `deliver` objective needs `target_npc_id` (D14). No source-specific admin warning; the existing «give_quest dialogue» warning applies. Admin list `source=personal` (never `none`). |
| D2 | **Only from a GM.** `main._require_source_take` gets an explicit branch: `personal` → 409 `MSG_TAKE_PERSONAL` «Это задание выдаёт только Летописец» for the generic accept (with or without `board_id`). New `via='gm'` (`SOURCE_TAKE_VIA_GM`) returns immediately for **every** source — the GM paths (offer accept, direct assign) skip board / note / place checks. NPC/board lists, dialogue `give_quest` (`npc_id` filter), item read/take (`source_type='item'`), discoveries (`'place'`) never see personal quests — verified by tests, no code change. `quest_notify.build_unlock_messages` skips `personal` (like `item`). |
| D3 | **Requirement bypass.** `crud._take_block(session, quest, character_id, now, *, bypass_requirements=False)`: with `True` only «уже активно» (400) is checked — faction gate, NPC reputation gate, FEAT-219 requirements, completed / daily-done, retake cooldown / final failure are skipped (brief: GM decision; «уже активно» blocks even with the flag). Threaded through `accept_preflight(..., bypass_requirements=False)`, `accept_quest(..., bypass_requirements=False, assignment_id=None)`, `_accept_party_quest` (members checked with the same flag) and `main._accept_and_notify(..., bypass_requirements=False, assignment_id=None)`. Default False everywhere; only `quest_assign.py` passes True, and only when the assignment row has `ignore_requirements = 1`. The party-leader rule (403 / <2 participants 400) is **never** bypassed. |
| D4 | **Assignments table = offers + audit** (`quest_assignments`, §3.2). One row per (GM action, character). `mode` `offer` \| `direct`; `status` `offered` → `accepted` \| `declined` \| `revoked`; direct success = `accepted` immediately; a refused assignment is stored as `failed_to_assign` + `fail_reason` (audit of attempts). `quest_id` FK **ON DELETE SET NULL** + `quest_title` snapshot (the audit survives quest deletion; the player sees «Задание больше недоступно»). At most one **open** offer per (character, quest): stored generated `open_slot = CASE WHEN status='offered' THEN 1 END` + UNIQUE(character_id, quest_id, open_slot) (the `active_slot` pattern, `models.py:726-759`). `assigned_by_user_id` / `revoked_by_user_id` = user ids (no FK). `character_quests.assignment_id BIGINT NULL` (no FK, history) links the taken row(s) to the assignment (party run: every participant row). |
| D5 | **Assign (admin)** `POST /locations/admin/quests/{quest_id}/assign` (`require_permission("quests:assign")`), body `{character_ids: 1..50 (dedup), mode: 'offer'|'direct' = 'offer', ignore_requirements: false, message: ≤500 | null}`. Quest must exist (404) and be active (400 «Задание выключено — включите его перед выдачей»). Per character, independently (one failure never stops the others), result `{character_id, character_name, status: 'offered'|'assigned'|'failed', reason, assignment_id, delivered_to: {character_id, name} | null}`: (1) character exists and is a player (`is_npc = 0`, else failed «Персонаж не найден»); (2) **party quest** (`is_party`): the character's party leader becomes the target (`party_read.party_of`); not in a party → failed «Персонаж не в отряде — групповое задание выдаётся лидеру отряда»; two picked members of one party collapse to one leader assignment (second → failed «Уже выдано лидеру этого отряда»); `delivered_to` set when redirected; (3) **offer**: open offer for (target, quest) exists → failed «Уже предложено»; `accept_preflight(target, bypass_requirements=ignore)` → its 4xx detail = `reason` (failed); else insert `offered` + notify `offered`; (4) **direct**: `_accept_and_notify(session, quest_id, target, bypass_requirements=ignore, assignment_id=row.id)` with **no** ownership / activity-lock / place checks (a GM act, not the character's) — the row is inserted first (status `offered`, committed) then set `accepted` + `character_quest_id`, or `failed_to_assign` + reason on any HTTPException (party: member skips are reported in `reason`); notify `assigned`. Every attempt writes a row (`failed_to_assign` for refusals — no row for «Персонаж не найден»). `logger.info` per call (quest, count, admin id). |
| D6 | **Player offers.** `GET /locations/quests/offers?character_id=` (`get_optional_user` + `require_private_access`; `_refresh_quests` first) → open offers of the character (JOIN `characters` — a deleted character's offers vanish), newest first, each `{assignment_id, offered_at, message, signature: "Летописец", ignore_requirements, available, unavailable_reason, quest: card | null}`; `quest` = `_quest_cards(..., board_fields=True)` of the quest (built with `bypass_requirements` → card unlocked: `locked_reason` None, requirements still listed for info); `available=false` + «Задание больше недоступно» when the quest was deleted (`quest_id` NULL, title from the snapshot) or switched off; «Задание уже взято» when it is active for the character. `POST /locations/quests/offers/{assignment_id}/accept` `{character_id}`: `get_current_user_via_http` + `verify_character_ownership` + `check_not_activity_locked`; the row must be `offered` **and** `character_id = body.character_id`, else 404 `MSG_OFFER_NOT_FOUND` «Предложение не найдено» (same answer for foreign / unknown / revoked — no oracle); quest NULL / inactive → 409 «Задание больше недоступно»; `_accept_and_notify(..., bypass_requirements=row.ignore_requirements, assignment_id=row.id)` (party quest: the caller must still lead the party — normal 403); then `UPDATE … SET status='accepted', character_quest_id, responded_at WHERE id=:id AND status IN ('offered','revoked')` (accept beats a concurrent revoke; the GM can fail the quest with the progress tools). Errors of the accept are returned unchanged and the offer stays `offered`. `POST /locations/quests/offers/{assignment_id}/decline` `{character_id}`: ownership, same 404 rule; conditional `UPDATE … SET status='declined', responded_at WHERE status='offered'`; allowed for unavailable offers (clears them); no busy check. Response `{"detail": "Вы отказались от задания"}`. |
| D7 | **Revoke / list (admin).** `POST /locations/admin/quest-assignments/{id}/revoke` (`quests:assign`): only `offered` → `revoked`, `revoked_at`, `revoked_by_user_id` (409 «Отозвать можно только непринятое предложение»); no player notification (the block just disappears on refresh — `ws` nudge optional, see D9). `GET /locations/admin/quest-assignments?quest_id=&character_id=&status=&page=&page_size≤50` (`quests:assign`) → `{items: [{id, quest_id, quest_title, character_id, character_name (NULL = deleted), mode, ignore_requirements, message, status, fail_reason, assigned_by: {user_id, username}, revoked_by: {…}|null, created_at, responded_at, revoked_at, character_quest_id}], total, page, page_size}`, newest first. Usernames by SQL `users` (as `episodes.py:158`). |
| D8 | **Character search for the picker** `GET /locations/admin/quest-assign/characters?q=&ids=` (`quests:assign`): players only (`is_npc = 0`), `q` = id (digits) or name `LIKE %q%` with `ESCAPE` (wildcards escaped), ≤20; `ids` (≤100, comma list) for name lookup of picked ids. Row `{id, name, level, avatar, location_name, user_id}` (staff-only page, user id useful for disambiguation). Chosen over character-service `/characters/admin/list` so the dialog needs only `quests:assign`. |
| D9 | **Notifications** (category `progress`, `ws_type='quest_update'`, `ws_data={character_id, quest_id, kind, assignment_id}`): `KIND_OFFERED = "offered"` «Летописец предлагает вам задание «{title}»», `KIND_ASSIGNED = "assigned"` «Летописец выдал вам задание «{title}»»; when a message is set, + `: «{message}»` (full text, ≤500). Sent to the target's `user_id` after commit, errors swallowed (`quest_notify` convention). Party direct assign: the existing `notify_party_accepted` covers members. FE routing unchanged (`quest_update` → journal; `QUEST_UPDATED_EVENT` refreshes the offers block). No push on revoke / decline. |
| D10 | **Signature, no identity leak.** `schemas.GM_SIGNATURE = "Летописец"`. Player payloads (`offers`, journal / history / failed) carry only `gm_signature` and `gm_message`; **never** `assigned_by_*`. Journal fields (`ActiveQuestRead`, `CompletedQuestRead`, `FailedQuestRead` += `assigned_by_gm: bool`, `gm_signature: Optional[str]`, `gm_message: Optional[str]`) come from `character_quests.assignment_id → quest_assignments` (LEFT JOIN) and apply to **any** source given by a GM; FE line «Выдано: Летописец» (+ the message in `QuestDetail`), shown instead of the source line for personal quests and in addition to it for npc/board/item/place quests. |
| D11 | **Anchor** (FEAT-223 D15 rule, extended): `personal` behaves as `item` in `quest_anchor` (`is_sourceless_anchor`, `ref_params`/`ref_from_params`, `item_needs_row_anchor` → rename semantics «needs row anchor» for item + personal, `anchor_location`), `crud._accept_anchor` (writes `anchor_location_id` = taker's / party leader's location at accept), `crud.py:9651`, `quest_failure.py:327`. Turn-in NPC / board location when set, else the row anchor. Non-personal quests given by a GM keep their own source's anchor (NPC / board / place; item → its rule). |
| D12 | **Edge cases.** Already active → assign failed «Задание уже взято» (even with the flag; offer accept → existing 400). Completed / cooldown without flag → failed with the `_take_block` reason. Quest deleted → `quest_id` NULL: offer unavailable, accept 409, decline OK, admin list keeps the title. Quest switched off → same as deleted for the player; admin may revoke. Character deleted → offers hidden (JOIN), admin list shows «персонаж удалён». Offers never expire. Retaking a repeatable personal quest needs a new assignment (personal quests are never self-served). |
| D13 | **RBAC.** user-service migration `0037_quest_assign_perm.py`: `("quests", "assign", "Задания: выдача заданий персонажам")`, `ROLE_ACTIONS = {3: ["assign"]}` (Moderator; Admin automatic; Editor none), idempotent, downgrade deletes the row and its grants (pattern `0036`). Quest CRUD stays `get_admin_user`. FE: `hasPermission(permissions, 'quests:assign')` gates the button / panels / page. |

### 3.2 DB changes

**locations-service — `070_quest_assignments.py`** (`revision = '070_quest_assignments'` (21 chars), `down_revision = '069_quest_items_places'`; idempotent with `_tables/_columns/_index_names/_fk_names`; FK to `quests` declared inline in the new table; no ENUM).

```sql
CREATE TABLE quest_assignments (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  quest_id BIGINT NULL,                          -- SET NULL: the audit row outlives the quest
  quest_title VARCHAR(255) NOT NULL,             -- snapshot at assignment
  character_id INT NOT NULL,                     -- target (party quest: the leader); no FK (convention)
  requested_character_id INT NULL,               -- the character the GM picked when redirected to the leader
  mode VARCHAR(10) NOT NULL DEFAULT 'offer',     -- offer | direct
  ignore_requirements TINYINT(1) NOT NULL DEFAULT 0,
  message VARCHAR(500) NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'offered', -- offered | accepted | declined | revoked | failed_to_assign
  fail_reason VARCHAR(255) NULL,
  character_quest_id BIGINT NULL,                -- the taken row (no FK, history)
  assigned_by_user_id INT NOT NULL,
  revoked_by_user_id INT NULL,
  created_at DATETIME NOT NULL,
  responded_at DATETIME NULL,                    -- accepted / declined
  revoked_at DATETIME NULL,
  open_slot TINYINT GENERATED ALWAYS AS (CASE WHEN status = 'offered' THEN 1 ELSE NULL END) STORED,
  UNIQUE KEY uq_quest_assignments_open (character_id, quest_id, open_slot),
  KEY ix_qa_character_status (character_id, status),
  KEY ix_qa_quest (quest_id),
  KEY ix_qa_created (created_at),
  CONSTRAINT fk_qa_quest FOREIGN KEY (quest_id) REFERENCES quests(id) ON DELETE SET NULL
);
ALTER TABLE character_quests ADD COLUMN assignment_id BIGINT NULL;   -- no FK (history)
CREATE INDEX ix_cq_assignment ON character_quests (assignment_id);
```
**Downgrade**: drop the index + column, drop the table; `UPDATE quests SET is_active = 0 WHERE source_type = 'personal'` (older code would treat them as board-without-board). **Models**: `QuestAssignment` (generated column via `Computed(..., persisted=True)` exactly like `CharacterQuest.active_slot`), `CharacterQuest.assignment_id` + `Index`. Created_at set in Python (`_utcnow()`), naive UTC like `deadline_at`.

**user-service — `0037_quest_assign_perm.py`** (`revision='0037'`, `down_revision='0036'`) — §3.1 D13.

### 3.3 API contracts (locations-service, prefix `/locations`)

**Admin** (`require_permission("quests:assign")`)

| Method / path | Body / query | Response / errors |
|---|---|---|
| `POST /admin/quests/{quest_id}/assign` | `QuestAssignRequest{character_ids: conlist(conint(ge=1), min_items=1, max_items=50), mode: constr(regex='^(offer|direct)$')='offer', ignore_requirements: bool=False, message: Optional[constr(strip_whitespace=True, max_length=500)]}` (`''` → NULL) | `{quest_id, results: [QuestAssignResult]}` (D5); 404 «Квест не найден»; 400 inactive; 422 validation |
| `GET /admin/quest-assignments` | `quest_id?`, `character_id?`, `status?` (one of the 5), `page≥1`, `page_size 1..50 (20)` | `QuestAssignmentPage` (D7) |
| `POST /admin/quest-assignments/{assignment_id}/revoke` | — | the updated row; 404 «Выдача не найдена»; 409 not `offered` |
| `GET /admin/quest-assign/characters` | `q` (≤100) or `ids` (≤100) | `[{id, name, level, avatar, location_name, user_id}]` (D8) |
| `GET /admin/quests?source=personal` | regex += `personal` | unchanged shape |
| `POST/PUT /admin/quests` | `source_type` validator accepts `personal` | D1; `QuestRead` / `QuestListItem` += `open_offers_count`, `assignments_count` (cheap COUNTs, optional for the UI) |

**Player** (register the static `/quests/offers…` routes before any `/quests/{quest_id}` GET)

| Method / path | Auth | Response / errors |
|---|---|---|
| `GET /quests/offers?character_id=` | `get_optional_user` + `require_private_access` | `{"offers": [{assignment_id, offered_at, message, signature, ignore_requirements, available, unavailable_reason, quest_id, quest_title, quest: card|null}]}` |
| `POST /quests/offers/{assignment_id}/accept` | JWT + ownership + activity lock | accept response `{detail, character_quest_id, party}`; 404 `MSG_OFFER_NOT_FOUND`; 409 «Задание больше недоступно»; accept errors unchanged (400/403/404) |
| `POST /quests/offers/{assignment_id}/decline` | JWT + ownership | `{"detail": "Вы отказались от задания"}`; 404 `MSG_OFFER_NOT_FOUND` |
| `POST /quests/{quest_id}/accept` | unchanged | + 409 «Это задание выдаёт только Летописец» for personal quests |
| `GET /quests/active`, `/quests/completed`, `/quests/failed` | unchanged | items += `assigned_by_gm`, `gm_signature`, `gm_message` |

WebSocket / notification `quest_update`, `ws_data = {character_id, quest_id, kind: "offered"|"assigned", assignment_id}`.

### 3.4 Security
- **AuthZ**: every admin route `quests:assign` (403 otherwise; a plain user / editor without the grant cannot assign, list, revoke or search). Player routes: JWT + `verify_character_ownership` (accept / decline), `require_private_access` (list). An offer is addressed by `assignment_id` **and** must belong to `body.character_id` — foreign / revoked / declined / unknown → one 404 text (no oracle over ids).
- **Anti-cheat**: personal quests are 409 on the generic accept and invisible to every other take route; `via='gm'` and `bypass_requirements=True` reachable only from `quest_assign.py` (admin route or a player accepting **their own** open offer whose row says `ignore_requirements`). The bypass never covers «already active» or the party-leader rule.
- **Privacy**: no `assigned_by_*` / usernames in player payloads or notifications (test asserts the moderator username does not occur anywhere in the player JSON); signature constant «Летописец».
- **Input**: ids `ge=1`, lists ≤50 / ≤100, message ≤500 (stripped, rendered as plain text — `whitespace-pre-wrap`, never `dangerouslySetInnerHTML`), LIKE wildcards escaped, parameterized SQL only. Errors Russian, no internals.
- **Rate limiting**: none new (global Nginx limits; the 50-character cap bounds one call).

### 3.5 Backend internals
- New `app/quest_assign.py`: constants (`MODE_OFFER/DIRECT`, `STATUS_*`, `ASSIGN_MAX_CHARACTERS = 50`, messages), `assign(session, quest_id, body, admin_user_id) -> results` (D5; calls `main`-level `_accept_and_notify` through a passed callable to avoid an import cycle, as `quest_sources.retry_item_refunds` does), `list_offers`, `accept_offer` (pre-checks; the route calls `_accept_and_notify` then `mark_accepted`), `decline_offer`, `revoke`, `admin_list`, `search_characters`, `gm_journal_fields(session, cq_ids) -> {cq_id: {...}}`.
- `crud.py`: `_take_block` / `accept_preflight` / `accept_quest` / `_accept_party_quest` / `_new_character_quest` (+ `assignment_id`) flags (D3); 5-way source in validate / create / update / filters (D1); `_accept_anchor` + `:9651` (D11); journal / history / failed SQL select `cq.assignment_id` and merge `gm_journal_fields` (D10).
- `main.py`: `_require_source_take` personal + `via='gm'` (D2); `_accept_and_notify` pass-through; 7 routes (§3.3); `source` regex.
- `quest_anchor.py`, `quest_failure.py` (D11); `quest_notify.py` (`KIND_OFFERED`, `KIND_ASSIGNED`, `notify_assignment(user_id, character_id, quest_id, assignment_id, kind, title, message)`, unlock skip personal); `schemas.py` (constants, request / response models, journal fields).
- Docs: `docs/services/locations-service.md` (table, endpoints, rules), `docs/services/user-service.md` (permission).

### 3.6 Source-switch checklist (owner Task 1, tested in Task 5)

| Place | Handling |
|---|---|
| `schemas` constants + validator | 5 values |
| admin list `source` regex / `QUEST_SOURCE_FILTERS` / `none` | + personal (never none) |
| `validate_quest_source`, create, merged PUT, source switch cleanup | explicit personal branch (D1) |
| `quest_source_warnings` | inherits giver-less warnings |
| `_require_source_take` + generic accept gate | 409 personal; `via='gm'` (D2) |
| dialogue `give_quest`, NPC / board lists, item read / take, discoveries | unchanged — verified by tests |
| `build_unlock_messages` | skip personal |
| `quest_anchor`, `_accept_anchor`, `crud.py:9651`, `quest_failure.py:327`, requirement region | personal = item rule (D11) |
| journal / history / failed | GM fields (D10) |
| FE `QuestSourceType`, `QuestEditorSource`, `sourceKey`, `sourceListParams`, `SOURCE_LABELS`, `QUEST_SOURCE_TYPES`, `initialForm`, `setSourceType`, source radio, `questFoundSourceText` | + personal |

### 3.7 Frontend
Rules: TypeScript, Tailwind only (no new SCSS), no `React.FC`, `ModalShell` for modals, every API error shown in Russian (toast / inline), 360px+. Read `docs/DESIGN-SYSTEM.md` (§16 lore surfaces) first; new classes → `index.css @layer components` + docs.

**Shared**: `types/quests.ts` — `QuestSourceType += 'personal'`; `QuestOffer`, `QuestOffersView`, `QuestAssignRequest`, `QuestAssignResult`, `QuestAssignment`, `QuestAssignmentPage`, `AssignCharacterOption`; journal fields `assigned_by_gm`, `gm_signature`, `gm_message`; `QuestNotificationKind += 'offered' | 'assigned'`. New `api/questAssignments.ts`: player `fetchQuestOffers`, `acceptQuestOffer`, `declineQuestOffer`; admin `assignQuest`, `fetchQuestAssignments`, `revokeQuestAssignment`, `searchAssignCharacters`, `lookupAssignCharacters`.

**Player**
- `ProfilePage/QuestsTab/QuestOffersPanel.tsx` (new) mounted in `QuestsTab.tsx` right after `PendingRewardsBanner` (`lg:col-span-2`, hidden when empty or loading-without-data; error shown inline with retry). Heading «Предложенные задания» + count. Each offer: signature line «Летописец» + offered date, GM message on a light lore surface (`font-lore` / `lore-body whitespace-pre-wrap`, airy — no heavy card), then `QuestOfferCard` (`pages/LocationPage/QuestOfferCard.tsx`, `showSummary`, its accept button labelled by the card — «Принять» via a new optional `acceptLabel` prop if needed) and a «Отказаться» `btn-line` (confirm in `ModalShell`). Unavailable offer: muted card «Задание больше недоступно» + only «Убрать» (decline). Accept → toast «Задание принято», refetch offers + journal (call the tab's `fetchQuests`), dispatch `QUEST_UPDATED_EVENT`. Refetch on `QUEST_UPDATED_EVENT` and character change. 360px: stacked buttons full-width.
- Journal source line: `types/quests.ts questFoundSourceText` / `QuestDetail.tsx` / `QuestHistoryList.tsx` / `QuestFailedList.tsx` — «Выдано: Летописец» when `assigned_by_gm`; `QuestDetail` also shows `gm_message` (plain text). Personal quests show only this line.
- `hooks/useWebSocket.ts` — no change expected (verify `offered` / `assigned` go to `/profile?tab=quests` and fire `QUEST_UPDATED_EVENT`).

**Admin**
- `Admin/DungeonsPage/editor/pickers.tsx`: new `Kind 'character'` (search / lookup through `searchAssignCharacters` / `lookupAssignCharacters`; sub = `#id · ур. N · локация`).
- `AdminNpcsPage/QuestEditor.tsx`: `QuestEditorSource += {kind: 'personal'}` (`sourceKey` → 0, `sourceListParams` → `{source: 'personal'}` — widen the type to `Record<string, string | number>`), `SOURCE_LABELS.personal = 'Персональное (от ГМа)'`, radio option, `initialForm`, `setSourceType` clears other sources' fields; hint «Такое задание нигде не висит — его выдаёт ГМ кнопкой «Выдать персонажу»». For a saved quest and `hasPermission(permissions, 'quests:assign')`: button «Выдать персонажу» (any source) → `AssignQuestDialog`, and `QuestAssignmentsPanel questId=…` next to `QuestProgressPanel`.
- `AdminNpcsPage/AssignQuestDialog.tsx` (new, `ModalShell`): `EntityListPicker kind='character'` (multi, ≤50), mode radio «Предложить» (default) / «Сразу в журнал», checkbox «Игнорировать требования» (hint: «Уже взятое задание выдать нельзя»), textarea «Сообщение игроку» ≤500 with counter (hint «Подпись — «Летописец»»), «Выдать» → per-character result list (✓ предложено / выдано, ✗ reason, «→ лидеру отряда X»); party quest hint «Групповое задание получит лидер отряда». Errors as toasts; keeps the dialog open to show results.
- `AdminNpcsPage/QuestAssignmentsPanel.tsx` (new): table/cards (mobile: cards) of `fetchQuestAssignments` with status filter chips (Все / Предложено / Принято / Отказался / Отозвано / Не выдано), columns кому / когда / кем / режим / статус / сообщение, «Отозвать» for `offered` (confirm), paging. Prop `questId?` (none = all quests, shows the quest title).
- `components/Admin/PersonalQuestsPage/AdminPersonalQuestsPage.tsx` (new) at `/admin/personal-quests` (`ProtectedRoute requiredPermission="quests:assign"`, `App.tsx`), section in `Admin/AdminPage.tsx` `{label: 'Персональные задания', path: '/admin/personal-quests', description: 'Сюжетные задания от ГМа: создание, выдача персонажам, журнал выдач', module: 'quests'}`. Two tabs: «Задания» = `QuestEditor source={{kind: 'personal'}}` (create / edit / assign), «Журнал выдач» = `QuestAssignmentsPanel` without `questId`.

### 3.8 Data flow
```
GM:    QuestEditor «Выдать персонажу» → POST /locations/admin/quests/{q}/assign {character_ids, mode, ignore, message}
         → per character: player? → party quest → leader → open offer? →
            offer : accept_preflight(bypass=ignore) → INSERT offered → notify «Летописец предлагает…»
            direct: INSERT (commit) → _accept_and_notify(via gm, bypass=ignore, assignment_id) → accepted | failed_to_assign → notify «…выдал…»
         → results[]
Player: QuestsTab → GET /quests/offers → «Принять» POST /quests/offers/{a}/accept → ownership, lock, own+offered,
         quest active → accept_quest(bypass=row.ignore, assignment_id) → UPDATE accepted
        «Отказаться» POST /quests/offers/{a}/decline → declined
Journal: character_quests.assignment_id → «Выдано: Летописец» + message; anchor = turn-in place else location at accept
GM:    QuestAssignmentsPanel → GET /admin/quest-assignments → «Отозвать» POST …/revoke (offered only)
         accepted ones → existing QuestProgressPanel (stage / fail)
```

---

## 4. Tasks (filled by Architect — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | **Backend locations-service: personal source + GM assignments.** (a) Migration `070_quest_assignments` + models (§3.2). (b) Source `personal` at every §3.6 site (D1, D2, D11; unlock push skip). (c) `bypass_requirements` / `assignment_id` threading through `_take_block`, `accept_preflight`, `accept_quest`, `_accept_party_quest`, `_new_character_quest`, `_accept_and_notify` (D3) — defaults keep current behaviour byte-for-byte. (d) New `quest_assign.py` + 7 routes (§3.3, D5-D8) incl. party → leader redirect, per-character results, conditional status updates. (e) Notifications `offered` / `assigned` (D9). (f) Journal / history / failed GM fields (D10). (g) Update `docs/services/locations-service.md`. Do NOT run git commit / push. | Backend Developer | DONE | `services/locations-service/app/alembic/versions/070_quest_assignments.py` (new), `app/models.py`, `app/schemas.py`, `app/crud.py`, `app/main.py`, `app/quest_assign.py` (new), `app/quest_anchor.py`, `app/quest_failure.py`, `app/quest_notify.py`, `docs/services/locations-service.md`, own route tests `app/tests/test_quest_assign_routes.py` (new) | — | `python -m py_compile` on touched files; `alembic upgrade head` → `downgrade -1` → `upgrade head` on MySQL (re-run over an existing schema OK); full locations-service pytest suite green (FEAT-219..223 regression); generic accept of a personal quest → 409; offer / direct / ignore flags behave per D5-D6; player payloads contain no `assigned_by`. |
| 2 | **Backend user-service: permission `quests:assign`.** Migration `0037_quest_assign_perm.py` (pattern 0036: idempotent, Moderator role 3, downgrade). In `tests/test_rbac_permissions.py` a new explicit section `TestQuestAssignPermission` with its own seed helper + fixture (do not break `test_quests_module_has_one`): seed mirrors migration, admin auto, moderator yes, editor/user no, `require_permission` matrix, per-person grant/revoke, real migration upgrade idempotent / repairs missing grant / downgrade-upgrade, combined with `quests:progress` (counts). Update `docs/services/user-service.md`. Do NOT run git commit / push. | Backend Developer | DONE | `services/user-service/alembic/versions/0037_quest_assign_perm.py` (new), `services/user-service/tests/test_rbac_permissions.py`, `docs/services/user-service.md` | — (parallel with #1) | `py_compile`; migration up/down/up on MySQL; user-service pytest green; moderator's `/users/me` lists `quests:assign`. |
| 3 | **Frontend player.** Types + `api/questAssignments.ts` (player part); `QuestOffersPanel` in `QuestsTab` (card via `QuestOfferCard`, GM message, «Принять» / «Отказаться», unavailable state); journal «Выдано: Летописец» (+ message in `QuestDetail`) in active / completed / failed; verify ws routing. Read `docs/DESIGN-SYSTEM.md` first. Do NOT run git commit / push. | Frontend Developer | DONE | `src/types/quests.ts`, `src/api/questAssignments.ts` (new), `src/components/ProfilePage/QuestsTab/QuestOffersPanel.tsx` (new), `.../QuestsTab/QuestsTab.tsx`, `.../QuestsTab/QuestDetail.tsx`, `.../QuestsTab/QuestHistoryList.tsx`, `.../QuestsTab/QuestFailedList.tsx`, `src/components/pages/LocationPage/QuestOfferCard.tsx` (only an optional `acceptLabel` prop, behaviour unchanged), (`src/hooks/useWebSocket.ts` if needed) | #1 (contract §3.3; may start on mocks) | `npx tsc --noEmit` + `npm run build` pass (frontend container); no `React.FC`, no new SCSS; every call shows a Russian error; 360px without horizontal scroll; offer appears after a GM offer, accept moves it to active, decline removes it; journal shows «Выдано: Летописец» and never a moderator name. |
| 4 | **Frontend admin.** `pickers.tsx` kind `character`; `QuestEditor` source «Персональное» + «Выдать персонажу» + `QuestAssignmentsPanel`; `AssignQuestDialog`; `QuestAssignmentsPanel`; `AdminPersonalQuestsPage` + route + AdminPage section (`quests:assign`). Admin part of `api/questAssignments.ts` / types (coordinate with #3). Do NOT run git commit / push. | Frontend Developer | DONE | `src/components/Admin/DungeonsPage/editor/pickers.tsx`, `src/components/AdminNpcsPage/QuestEditor.tsx`, `.../AdminNpcsPage/AssignQuestDialog.tsx` (new), `.../AdminNpcsPage/QuestAssignmentsPanel.tsx` (new), `src/components/Admin/PersonalQuestsPage/AdminPersonalQuestsPage.tsx` (new), `src/components/App/App.tsx`, `src/components/Admin/AdminPage.tsx`, `src/api/questAssignments.ts`, `src/types/quests.ts` | #1, #2 (parallel with #3) | `tsc` + `build` pass; a moderator creates a personal quest, assigns it to 2+ characters (offer / direct, with and without ignore, with message) and sees per-character results incl. refusals and leader redirect; the list filters and «Отозвать» work; without `quests:assign` the button / page are hidden and the route is protected; NPC/board/item/place editors unchanged; 360px OK. |
| 5 | **QA tests (backend).** locations-service `tests/test_quest_assign_qa.py` (SQLite fixtures, `quest219_sqlite` helpers; mock the RabbitMQ publisher): admin validation of `personal` (fields forced NULL, switch to/from, deliver target, NPC/board turn-in, list `source=personal`); **security** — every admin route 403 without `quests:assign` (user, editor, moderator with the grant revoked) and 401 without token; player cannot list / accept / decline another character's offer (403 list / 404 one text for foreign, unknown, revoked, declined); a personal quest cannot be taken by generic accept (with / without `board_id`), dialogue `give_quest`, NPC / board lists, item take, discovery take, and is not announced by `build_unlock_messages`; **moderator identity not leaked** — the moderator username / user id never appears in offers / journal / history / failed JSON nor in notification texts; SQLi / XSS strings in `message` and search `q` stored / returned verbatim and LIKE wildcards escaped. **Behaviour** — offer: requirements unmet → failed with reason, with ignore → offered and accept succeeds despite unmet level / completed / cooldown; «already active» refused even with ignore; duplicate open offer refused; direct: row accepted + `character_quest_id` + `assignment_id` on the row, no activity-lock / place checks, ignore bypass; party quest → leader redirect, not in party → failed, two members of one party → one assignment, members skipped with reason; accept after revoke race → accepted; decline / revoke state machine (revoke only offered, 409 otherwise); deleted quest → offer unavailable, accept 409, decline OK, admin row keeps title; deleted character → offer hidden; per-character results of a mixed batch, ≤50 cap (422); notifications `offered` / `assigned` with message and `assignment_id`; anchor (personal journal turn-in → location at accept, NPC/board turn-in place) for reward region / treasury; journal / history / failed GM fields for personal and for an NPC quest given directly. **Regression** — NPC / board / item / place accept + complete unchanged (existing FEAT-219..223 suites green). | QA Test | DONE | `services/locations-service/app/tests/test_quest_assign_qa.py` (new) | #1, #2 | All new tests pass; full locations-service and user-service suites pass in their containers; every D-rule with a server-side effect has a test. |
| 6 | **Review.** §3.6 checklist item by item; migrations up/down (locations 070, user 0037); py_compile; both pytest suites; `tsc` + `build`; CLAUDE.md frontend rules; §3.4 security list. Live: as moderator create a personal quest → assign to a test character (offer + message) → player sees notification + «Предложенные задания» → accept → journal «Выдано: Летописец»; assign another (direct, ignore requirements) → appears in active; revoke an offer; generic accept of the personal quest via curl → 409; a user without `quests:assign` → 403 on the admin routes; NPC / board / item / place flows unchanged; zero console / 500 errors; 360px. | Reviewer | DONE | all | #1–#5 | Checklist passed, live verification without console / 500 errors. |

### Open questions for PM / user (defaults applied, can be changed cheaply)
1. **Party quest picked for a non-leader** — default: redirected to that character's party leader (result says «→ лидеру отряда X»); alternative: refuse unless the picked character is the leader.
2. **Direct mode and busy state** — default: «Сразу в журнал» ignores dungeon / knocked-out locks (it is the GM's act); the player's own «Принять» on an offer obeys them.
3. **Notification category** — default `progress` (a player who muted «Прогресс» still sees the journal block); alternative `system` (always delivered).
4. **Requirement bypass for party members** — default: the flag applies to members too (except «already active»).

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-13
**Result:** PASS

#### Scope
FEAT-224 only (FEAT-222/223 already reviewed; regression of boards / notes / discoveries checked live and by the full suite).

#### Correctness vs §1 / §3
- `personal` in every switch of §3.6: schemas constants + validator, admin `source` regex / filters (`none` excludes it), `validate_quest_source` giver-less tail, create / merged PUT clear every source field, `_require_source_take` explicit 409 before the item / place / npc / board branches (generic accept with and without `board_id`, item route, place route all hit it), dialogue `give_quest` filters on `npc_id`, `build_unlock_messages` skips it (`NEVER_ANNOUNCED`), anchor = item rule (`ROW_ANCHOR_SOURCES`, `_accept_anchor`, `crud.py:9733`, `quest_failure.py:326`).
- `bypass_requirements` defaults False everywhere; only `quest_assign` passes it, and only from the row's `ignore_requirements`. With the flag `_take_block` still returns `_active_block` («уже активно»); `_accept_party_quest` / `accept_preflight` keep the leader 403 and the participant minimum outside the flag. Verified live: direct + ignore on an already active quest → failed «Квест уже принят».
- Offer lifecycle: one open offer per (character, quest) by the stored `open_slot` unique key + a pre-check; accept = own `offered` row (one 404 text for foreign / unknown / closed), quest NULL / off → 409, then `_accept_and_notify(via gm)` and `mark_accepted` (offered|revoked → accepted, accept beats revoke); decline / revoke are conditional UPDATEs. Direct mode inserts the row first (its id goes onto every taken row), closes a failed take as `failed_to_assign`, supersedes an open offer of the same pair.
- Party redirect: picked member → party leader (`delivered_to`), two members of one party collapse («Уже выдано лидеру этого отряда»), not in a party → failed. Verified live on party 9402 (761 + 764 → one offer to 763).
- Privacy: player payloads (`offers`, active / completed / failed) carry only `gm_signature` «Летописец» + `gm_message`; no `assigned_by_*`; notifications use the constant signature. Usernames only in the `quests:assign` admin journal.

#### Security
- All 4 admin routes `require_permission("quests:assign")` (401 without token verified live; 403 matrix covered by `test_quest_assign_qa.py`). Player routes: JWT + `verify_character_ownership` (+ activity lock on accept), list via `require_private_access`.
- Input: `conlist(conint(ge=1), 1..50)`, mode regex, message ≤500 stripped, `ids` ≤100 parsed with a Russian 422, `q` ≤100; LIKE escaped with `ESCAPE '!'` (`%` search → 0 rows live); all SQL parameterized. Message rendered as plain text (`whitespace-pre-wrap`), no `dangerouslySetInnerHTML`.

#### Migrations
- locations `070_quest_assignments` (21 chars): idempotent (`_tables/_columns/_index_names`), inline named FK `fk_qa_quest` ON DELETE SET NULL backed by `ix_qa_quest`, `ix_cq_assignment`, no ENUM, downgrade switches personal quests off then drops. Live MySQL schema inspected (`SHOW CREATE TABLE`) — matches §3.2; `alembic_version_locations = 070_quest_assignments`. Up/down/up was run by the Backend Developer; not repeated here (a downgrade would switch off and drop the local test data).
- user-service `0037` (pattern 0036, idempotent, moderator role 3, downgrade removes only its row and grants); live DB: `quests:assign` id 119 granted to role 3. `TestQuestAssignPermission` seeds it in its own section / fixture and runs the real migration (CLAUDE.md §10.13 satisfied).

#### Frontend
- TS only, no `React.FC`, no new SCSS, Tailwind + design-system classes (`gray-bg`, `btn-line`, `btn-blue`, `chip-outline`, `book-page`, `lore-*`, `ModalShell`, `ConfirmDialog`). Every call shows a Russian toast / inline error. Route `ProtectedRoute requiredPermission="quests:assign"`; AdminPage tile filtered by `hasPermission(…, 'quests:assign')` (new optional `permission` on sections); QuestEditor button / panel gated by `canAssign`.
- Split `api/questAssignments.ts` (player) / `api/questAssignmentsAdmin.ts` (admin) — no duplication, acceptable.

#### Fix applied by Reviewer
- `Admin/PersonalQuestsPage/AdminPersonalQuestsPage.tsx`: the global «Журнал выдач» rendered directly on the bright page background (its own panel is `bg-white/[0.03]`, designed to sit inside the editor's `gray-bg` card) — small text was hard to read. Wrapped it in the same `gray-bg` card as the «Задания» tab. tsc + build re-run: pass.

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS (0 errors; re-run after the fix)
- [x] `npm run build` (`vite build`, NODE_OPTIONS 6 GB, out to /tmp) — PASS (re-run after the fix)
- [x] `py_compile` — PASS (all touched locations / user-service files incl. migrations and tests)
- [x] `pytest` locations-service (full, `--asyncio-mode=auto`, container) — PASS: 4915 passed, 9 skipped, 0 failed (18 min)
- [x] `pytest` user-service (full, container) — PASS: 823 passed, 5 skipped
- [x] `docker compose config` — PASS
- [x] Live verification (Chrome, localhost) — PASS

#### Live Verification Results
- `/admin/personal-quests` (admin): created a personal quest in the editor (990044; source «Персональное (от ГМа)» preselected, hint shown); «Выдать персонажу» → offer to Аэлис 761 with a message → result «✓ предложено», live toast «Летописец предлагает вам задание «…»: «…»»; «Сразу в журнал» to Годрик 764 → «✓ выдано», notification «Летописец выдал вам задание…»; party quest 990045 to 761 + 764 → 761 «предложено → лидеру отряда Ашари», 764 «✗ Уже выдано лидеру этого отряда»; «Журнал выдач» shows кому / когда / кем / режим / статус / сообщение, «Отозвать» (confirm) → «Отозвано».
- `/profile?tab=quests` (Аэлис): «Предложенные задания» letter (message, «— Летописец», date) + card; «Принять» → moved to active; «Отказаться» (confirm) → gone; details show «Выдано: Летописец» + message; a new offer pushed over WS appeared without reload.
- API: generic accept of a personal quest → 409 «Это задание выдаёт только Летописец» (with and without `board_id`); unknown offer / already accepted offer → 404 «Предложение не найдено»; admin list without token → 401; `/quests/active` of 764 contains `gm_signature` and no `assigned_by_user`; board quests / discoveries of location 197 do not list personal quests; `/admin/quests?source=personal|board|none` → 200.
- Regression: location 197 — «Вы замечаете…» discovery block renders, boards 200; journal active / completed / failed 200.
- Console errors: NONE (admin page, journal, location page). 360px (same-origin iframe): journal with an offer, admin page, «Журнал выдач» and the assign dialog — no horizontal overflow (scrollWidth = clientWidth).

#### Notes (non-blocking)
1. `mark_accepted` updates only `offered|revoked`; if a player declines in one tab while the accept of the same offer is in flight in another, the quest is taken but the row stays `declined` (audit only, no gameplay effect).
2. Live 403 for a user without `quests:assign` was not clicked through (no other local credentials); covered by QA tests and the gating code (route, tile, editor button).
3. Test data left in the local DB: quests 990044 / 990045, assignments 8–13.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-13 — PM: фича создана. Пользователь: «Да, это важно». Решения по умолчанию в §1.
[LOG] 2026-12-13 17:10 — Codebase Analyst: анализ готов (§2). Новый источник «personal» нужно добавить в ~15 мест (список в §2.1); сейчас такое задание случайно закрыто для обычного «взять» не той ошибкой, а в цепочках оно попало бы в «Доступно новое задание» — оба места надо явно поправить. Проверки места живут только в маршрутах, поэтому путь ГМа легко их обходит; требования собраны в одном _take_block — нужен флаг обхода. Общего журнала действий админов нет — аудитом станет сама таблица выдач. Последние миграции: locations 069, user-service 0036.
[LOG] 2026-12-13 17:40 — Architect: спроектировано 6 задач (locations 070 + user-service 0037). Таблица quest_assignments = предложения + аудит (кто/кому/когда/чем кончилось, отказы тоже пишутся); задание удалено — запись остаётся с названием. Право quests:assign у модераторов. Персональное задание берётся только из рук ГМа (обычное «взять» → 409), игнор требований никогда не обходит «уже взято» и правило лидера отряда. Игроку видна только подпись «Летописец». Открытые вопросы (по умолчанию решены): групповое задание выбранному не-лидеру → уходит лидеру; «Сразу в журнал» не смотрит на подземелье/без сознания; категория уведомлений «Прогресс».
[LOG] 2026-12-13 20:30 — Backend Developer: задача #1 готова. Миграция 070 (quest_assignments + character_quests.assignment_id) применена локально, проверен откат и повторный прогон. Источник «personal» во всех переключателях; обычное «взять» → 409 «Это задание выдаёт только Летописец», в «Доступно новое задание» не попадает. Флаг игнора требований (оставляет только «уже взято»), 7 маршрутов (выдача ≤50 с ответом по каждому, журнал выдач, отзыв, поиск персонажей; предложения игрока: список/принять/отказаться), уведомления «Летописец предлагает/выдал…», подпись «Летописец» в журнале, якорь как у записок. Документация обновлена. Тесты: 23 новых, весь набор locations-service зелёный (4850 passed, 9 skipped). Отклонение: предложение с игнором требований показывает карточку как доступную даже для уже выполненного задания; прямая выдача закрывает открытое предложение той же пары (revoked).
[LOG] 2026-12-13 18:30 — Backend Developer: задача 2 готова. Миграция user-service 0037_quest_assign_perm — право quests:assign «Задания: выдача заданий персонажам», модераторам (админ получает сам, редактору нет), идемпотентна, откат удаляет только эту строку и её выдачи. Локально на MySQL прогнано вверх/вниз/вверх: строка есть, у роли 3 выдача есть, quests:progress не задет; модератор id 12 видит quests:assign. Тесты: новая секция TestQuestAssignPermission (13 тестов, своя фикстура — старый test_quests_module_has_one не тронут), весь user-service 823 passed / 5 skipped. Документация user-service.md дополнена (0036 и 0037 в таблице прав).
[LOG] 2026-12-13 23:40 — QA Test: задача #5 готова. Новый файл test_quest_assign_qa.py — 65 тестов: права quests:assign на всех админ-маршрутах (401 без токена, 403 игрок/редактор/модератор без права, 200 модератор/админ, при отказе ничего не пишется); чужое/неизвестное/отозванное/отклонённое/принятое предложение — один и тот же ответ 404; персональное задание не берётся ни обычным «взять», ни через доску/записку/находку/реплику даже с «застрявшими» данными источника, не попадает в списки и в «Доступно новое задание»; имя и id модератора не встречаются ни в одном ответе игроку и ни в одном уведомлении; жизненный цикл предложений (отзыв, гонка принятие/отзыв, удалённое/выключенное задание, одно открытое предложение, повторное предложение); «Сразу в журнал» (занятость игнорируется, игнор требований обходит уровень/цепочку/выполненное/ежедневное/откат/окончательный провал/репутацию, но не «уже взято»); групповые (лидер, участники с assignment_id, пропущенные, игнор для участников); якорь и край наград; журнал выдач, поиск персонажей, валидация, SQLi/XSS как есть; регрессия НПС (золотой список). Продуктовых багов не найдено. Полный прогон locations-service одним чистым запуском в Docker: 4915 passed, 9 skipped, 0 failed.
[LOG] 2026-12-13 18:00 — Reviewer: начал проверку FEAT-224 (код, миграции 070/0037, права, фронтенд, живая проверка).
[LOG] 2026-12-13 18:50 — Reviewer: проверка завершена, результат PASS. locations-service 4915 passed / 9 skipped, user-service 823 passed / 5 skipped, tsc и сборка чистые, py_compile ок. Вживую: создал персональное задание, предложил Аэлис (уведомление пришло), выдал Годрику сразу в журнал, групповое для 761+764 ушло одному лидеру Ашари, отозвал; игрок принял и отказался, в журнале «Выдано: Летописец» + сообщение; обычное «взять» → 409; доски и находки не задеты; консоль чистая, 360px без прокрутки. Мелкая правка: «Журнал выдач» на странице персональных заданий обёрнут в карточку gray-bg (текст терялся на светлом фоне).
[LOG] 2026-12-13 21:40 — Frontend Developer: задача 4 готова. В редакторе заданий источник «Персональное (от ГМа)» с подсказкой; у любого задания кнопка «Выдать персонажу» (только с правом quests:assign) — диалог: поиск персонажей до 50, «Предложить»/«Сразу в журнал», «Игнорировать требования», сообщение до 500 со счётчиком, результат по каждому персонажу (в т.ч. «→ лидеру отряда» и причины отказа). В открытом задании — панель «Выдано персонажам» с фильтрами, листанием и «Отозвать» (с подтверждением). Новая страница /admin/personal-quests (плитка в админке видна только с quests:assign): вкладки «Задания» и «Журнал выдач» (фильтры по заданию, персонажу, статусу). Админские запросы вынесены в отдельный api/questAssignmentsAdmin.ts, чтобы не пересекаться с игровой частью. tsc и сборка прошли; вживую: создал задание, предложил Аэлис (уведомление пришло), повтор → «Уже предложено», отозвал в журнале; консоль чистая, 360px без горизонтальной прокрутки.
[LOG] 2026-12-13 21:40 — Frontend Developer: задача #3 готова. В журнале сверху панель «Предложенные задания»: письмо на пергаменте (название, сообщение ГМа, подпись «— Летописец», дата) + карточка задания (QuestOfferCard, кнопка «Принять» / «Принять для отряда», групповые — через обычные диалоги отряда) и «Отказаться» с подтверждением; недоступные — приглушены, с причиной и только «Убрать». Обновляется по quest_update (offered/assigned) и QUEST_UPDATED_EVENT. В деталях активного задания, в «Выполненных» и «Проваленных» — «Выдано: Летописец» и сообщение ГМа. Колокольчик ведёт в журнал («Открыть журнал») — правок не понадобилось. tsc и build в контейнере проходят. Живая проверка на Аэлис (761): предложение → принято (ушло в активные), второе → отказ, прямая выдача → «Выдано: Летописец» + сообщение, выключенное задание → «Задание больше недоступно» + «Убрать», живое уведомление обновило блок без перезагрузки, 360px без горизонтальной прокрутки, консоль чистая. Тестовые задания 990039–990042 остались в локальной БД.
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Персональные задания от ГМа готовы (ревью PASS).

- Новый источник «Персональное»: задание нигде не висит, его выдаёт только ГМ. Обычное «взять» → «Это задание выдаёт только Летописец».
- «Выдать персонажу» у любого задания: до 50 персонажей, «Предложить» (по умолчанию) или «Сразу в журнал», «Игнорировать требования» (никогда не обходит «уже взято» и правило лидера отряда), сообщение до 500 знаков; ответ по каждому персонажу.
- Групповое задание, выданное участнику, уходит лидеру отряда.
- Игрок: блок «Предложенные задания» в журнале (письмо с подписью «Летописец», «Принять»/«Отказаться»), уведомления «Летописец предлагает/выдал…», в журнале «Выдано: Летописец». Имя модератора игрокам нигде не показывается.
- Админка: страница «Персональные задания» (задания + «Журнал выдач» с фильтрами и «Отозвать»), панель выдач в редакторе задания. Право quests:assign (модераторы и админы).
- Тесты: locations 4915 passed, user-service 823 passed, tsc/build чистые, живая проверка в Chrome.

Решения по умолчанию: «Предложить» по умолчанию; подпись «Летописец»; предложение не сгорает, ГМ может отозвать; «Сразу в журнал» срабатывает даже в подземелье/без сознания; уведомления в категории «Прогресс»; игнор требований распространяется на весь отряд.
Мелочь (только аудит): если игрок одновременно в двух вкладках принимает и отклоняет одно предложение, задание берётся, а запись в журнале выдач остаётся «Отказался» — в ISSUES.md (LOW).

