# FEAT-237: Переработка гейтов — задания через гейты, компактный выбор действий, взаимодействия с игроками

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-16 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-237-gates-rework.md` → `DONE-FEAT-237-gates-rework.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Гейты (пост-намерения) — главный механизм «сначала отыграй, потом действуй». Сейчас у них три проблемы:

1. **Абьюз заданий.** Один пост засчитывается во ВСЕ подходящие цели «написать пост» (`rp_post`) всех активных заданий сразу. Пост на 1000 символов закрывает и «Патруль на реке — 1000», и «Разведать реку — 1000» одновременно.
2. **Громоздкий выбор действий** в редакторе поста: сетка из всех типов со всеми целями сразу занимает пол-экрана.
3. **Взаимодействия с игроками обходят гейты.** Обмен, вызов на дуэль, приглашение в отряд, нападение на НПС делаются без поста; «Напасть» на игрока требует гейт `pvp`, но выбрать его в редакторе нельзя — кнопка фактически не работает.

Фича делается в **три последовательных этапа**, каждый выкатывается отдельно.

### Бизнес-правила

**Этап 1 — задания через гейты**
- В редакторе поста на подходящей локации появляется раздел «Задания»: по одной плашке на каждую подходящую цель «написать пост» из активных заданий персонажа (текущий этап, не просрочено, локация совпадает с целью или цель без локации). Пример: «📜 Патруль на реке — 1000 симв.».
- Минимумы выбранных плашек **складываются** со стоимостью остальных действий поста в общий минимум (две плашки по 1000 = 2000 символов; плашка 1000 + нападение на моба 200 = 1200).
- Пост засчитывается **только** в цели, чьи плашки выбраны. Без плашки цель не продвигается (строгий режим, без «старого» поведения).
- Если цель требует действие (например, «пост с нападением на волка»), это действие тоже должно быть выбрано в том же посте; его стоимость добавляется как обычно.
- Один пост засчитывается в одну цель не больше одного раза.
- Существующие задания (≈494 на Оросе) работают без правок данных: локация и минимум из параметров цели становятся плашкой.
- Остальные «писательские» цели (написать N постов / N символов, пост в локации) работают как раньше — без плашек.
- Задания отряда: пост участника с выбранной плашкой продвигает цель всего отряда (как сейчас).

**Этап 2 — компактный выбор действий**
- По умолчанию блок свёрнут в одну строку: «Действия в посту: нет · минимум 300 симв.» + кнопка «+ Добавить действие».
- Выбранные действия и задания — удаляемые плашки в этой строке, рядом общий минимум.
- Раскрытие показывает типы действий, каждый свёрнут (аккордеон), цели — внутри; при большом числе целей — поиск.
- Плашки заданий из этапа 1 живут в той же системе.
- Всё работает на экране 360px.

**Этап 3 — взаимодействия с игроками через гейты**
- Новые действия с целью-игроком (значения владельца, обновлено 2026-12-16): «Обмен» — 400 симв., «Вызов на бой» (тренировочный и смертельный) — 500, «Нападение на игрока» (существующий `pvp`) — 1000, «Пригласить в отряд» — 400.
- «Нападение на НПС» — гейт стоимостью 1000.
- Гейт нужен только инициатору; принимающая сторона просто соглашается.
- Нападение на игрока, вызов на бой, нападение на НПС — **гейт расходуется** при использовании. Обмен и приглашение в отряд — **гейт действует, пока персонаж на локации** (проверяется, не расходуется).
- Пункты меню «Действие» на другом игроке доступны только при наличии соответствующего гейта.
- Нападение на игрока становится выбираемым в редакторе поста (сейчас нельзя).
- Закрыть «чёрный ход» `POST /battles/pvp/attack` (не используется интерфейсом) и прямое создание боя `POST /battles/` для игроков.

### UX / Пользовательский сценарий
1. Игрок с двумя заданиями «Патруль на реке — 1000» и «Разведать реку — 1000» приходит на реку и открывает редактор.
2. В строке «Действия в посту» нажимает «+ Добавить действие», видит раздел «Задания» с двумя плашками.
3. Выбирает «Патруль на реке» — минимум становится 1000. Пишет 1000+ символов, публикует. Продвигается только патруль.
4. Чтобы закрыть и разведку одним постом — выбирает обе плашки, минимум 2000.
5. Этап 3: игрок хочет предложить обмен — пишет пост, выбирает «Обмен → Ариэль» (400 симв.), публикует. В меню «Действие» у Ариэль пункт «Предложить обмен» становится активным, пока игрок на локации.

### Edge Cases
- Задание сменило этап / стало просроченным, пока игрок писал → сервер отклоняет пост с понятной ошибкой, текст остаётся в редакторе.
- Плашка требует действие с целью, которой нет на локации (моб ушёл) → плашка показывается неактивной с подсказкой.
- Игрок ушёл с локации → гейты обмена/отряда пропадают (как и все гейты).
- Старый клиент (без выбора заданий) → пост принимается, задания не продвигаются.
- Пост удалён модератором → прогресс заданий не откатывается (как сейчас со счётчиками).

### Вопросы к пользователю (если есть)
Все вопросы — с рекомендованным решением; если пользователь не возражает, берём рекомендацию.

- [ ] **В1. Правка поста и задания.** Можно ли добавить/убрать плашку задания при редактировании поста? → **Рекомендация: нет.** Задания выбираются только при публикации; в окне правки выбранные задания показываются только для чтения. Иначе правка становится обходом «одного поста».
- [ ] **В2. Ретро-гейты через модерацию.** Если модератор одобрит действие, добавленное правкой, засчитывается ли оно в цели заданий, требующие это действие? → **Рекомендация: нет** — одобрение открывает только механику.
- [ ] **В3. Пост с переходом (move_and_post).** Плашки — для локации назначения (пост пишется в ней)? → **Рекомендация: да**, редактор и так открыт на странице локации назначения.
- [x] **В4. Групповой бой (лобби «Собрать группу» в бою, `PartyLobbyModal`).** Приглашение в лобби группового PvP-боя — тоже вызов. → **Рекомендация: требовать гейт «Вызов на бой» с этим игроком (расходуется)**; лобби отрядов (профиль → «Отряд») — гейт «Пригласить в отряд».
- [x] **В5. «Пригласить в отряд» в меню игрока.** → **Рекомендация:** пункт виден, только если ваш персонаж — лидер отряда со свободным местом, а цель не состоит в отряде. Создание отряда остаётся в профиле.
- [x] **В6. Недоступные пункты меню «Действие».** Скрывать или показывать неактивными? → **Рекомендация: показывать неактивными** с подписью «Нужен пост с действием «Обмен» с этим персонажем» — так игрок узнаёт о механике.
- [x] **В7. Требование действий в заданиях.** Разрешить авторам заданий требовать новые действия (обмен, вызов, отряд, нападение на НПС) в целях «написать пост»? → **Рекомендация: да** (одна строка в списке, ничего не стоит).
- [x] **В8. `POST /battles/` после закрытия.** Оставить ли прямое создание боя администраторам? → **Рекомендация: да, только для роли с `battles:manage`**; игрокам — новый маршрут нападения на НПС с гейтом.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | gate constants, post create/move_and_post, quest engine (rp_post strictness), new endpoint (quest chips), new table + migration, gate target validation, post response field | `app/crud.py`, `app/main.py`, `app/schemas.py`, `app/models.py`, `app/alembic/versions/079_*.py` |
| battle-service | gate consumers for `duel`, `npc_attack`; new `POST /battles/npc-attack`; lock down `POST /battles/` and `POST /battles/pvp/attack`; lobby invite gate | `app/main.py`, `app/schemas.py` |
| inventory-service | trade propose checks `trade` gate (internal HTTP) | `app/main.py` (+ small helper) |
| party-service | squad invite checks `party_invite` gate (internal HTTP); new setting `LOCATIONS_SERVICE_URL` | `app/main.py`, `app/config.py`, `docker-compose.yml` |
| frontend | composer gates UI rework, quest chips, player-action gating, NPC attack route | `PostCreateForm.tsx`, `PostEditModal.tsx`, `gateConstants.ts`, `LocationPage.tsx`, `PostCard.tsx`, `PlayersSection.tsx`, `PlayerActionsMenu.tsx`, `hooks/useNpcAttack.ts`, `api/pvp.ts`, `types/quests.ts`, `ProfilePage/PartyTab/PartyTab.tsx`, `PartyLobbyModal.tsx` |

### Existing Patterns (verified 2026-12-16)
- **locations-service**: async SQLAlchemy (aiomysql), mixed ORM + `text()` SQL, Pydantic v1. Alembic head = `078_quest_title_reward` (file `078_quest_title_reward.py`), revision ids are the file stem.
- **Gates** (`crud.py`):
  - `GATED_POST_TYPES` (l.51) = combat, pvp, gathering, dungeon, npc_dialogue, caravan, board. `TARGETLESS_GATE_TYPES = {"board"}` (l.54). `GATE_SYMBOL_COST` (l.58): combat 200, everything else 500.
  - `normalize_gates` (l.76) silently DROPS unknown types — new types must be added to `GATED_POST_TYPES` or they vanish.
  - `required_symbols_for_gates` (l.137) = `max(300, Σ cost × max(1, len(targets)))`. `validate_gate_shape` (l.158). `GATE_LABELS` (l.150).
  - `create_action_gates` (l.1405): one `action_gates` row per (type, target), status `open`.
  - `_gate_match_clause` (l.1445): matches `target_ref == X OR target_ref IS NULL`. `check_action_gate` (l.1460), `consume_action_gate` (l.1468, commits).
  - `expire_action_gates` (l.1515) on leaving a location (called in `move_and_post` ~l.1890 and the shared cleanup endpoint); `expire_action_gates_for_post` (l.1662) on post delete.
  - `edit_post` (l.1682): gates added on edit → `post_gate_requests` row (moderation), never fires directly; `review_gate_request` (l.4306) creates the gates on approval. `_GATE_TARGET_KIND` (l.4088) resolves target names for the moderation UI.
  - `models.ActionGate.action_type` = `String(20)` (no ENUM) → new types need **no migration**. `post_gate_requests.gates` is JSON.
- **Posts** (`main.py`): `POST /locations/posts/` (l.1253) and `POST /locations/{dest}/move_and_post` (l.1624; **the frontend always posts through this one**, `LocationPage.handleSubmitPost`). Both: `normalize_gates` → `_validate_intent_post` (l.1131) → create post → `create_action_gates` → background `_emit_quest_events(character_id, _post_quest_events(...))` with **no `source_key`**.
  - `_post_quest_events` (l.177) emits write_posts / write_post_in_location / write_chars / write_chars_in_location / `rp_post{target_id=location, meta{chars, intents}}`.
- **Quest engine** (`crud.py`): `process_quest_event_batch` (l.10821) → per event `_claim_event_key` if `event.source_key` (l.10794, `quest_event_receipts`, PK `source_key` String(128)) → `_advance_matching_objectives` (l.10611): selects ALL unfinished objectives of matching type on current stage, not overdue (`quest_stages.STAGE_SCOPE_SQL`, `NOT_OVERDUE_SQL`), then `_objective_matches` → for rp_post: `target_id` (location, NULL = any; `QUEST_TARGETED_TYPES`) + `_rp_post_params_match` (l.10536: chars ≥ min_chars, intent / intent_target_id among `meta.intents`). Party rows → `_advance_party_objective` (l.10699) mirrors to every active row of the run. **Root cause of the abuse:** every matching objective advances, no selection.
  - rp_post params (`schemas.validate_objective_params`, l.1960): `min_chars` (300..20000, default 300), `intent` ∈ `QUEST_RP_POST_INTENTS` (l.1847), `intent_target_id`. No region param for rp_post (the "region rule" exists only for kill types).
  - Only locations-service emits `rp_post` quest events (character-service's `rp_post` is a *character_logs* event type, unrelated).
- **Gate status**: `GET /locations/action-gate/status?character_id&location_id` (l.6613, owner/admin via `visibility.require_private_access`) → `{action_type: [target_ref...]}`. Internal: `GET /locations/internal/action-gate` (check, **no caller today**) and `POST /locations/internal/action-gate/consume` (both `X-Internal-Token`).
- **battle-service**: `_consume_action_gate` (l.1261, fail-closed) used by mob attacks (`combat`) and caravans; `_consume_pvp_gate` (l.1640) used by `POST /battles/pvp/forced-request` (l.1694, what the UI «Напасть» calls → admin-approved request). `POST /battles/` (l.1169) — **ungated**, any caller owning ONE participant can put ANY other characters (other players, mobs) into a battle → bypasses combat and pvp gates entirely; only frontend caller is `hooks/useNpcAttack.ts` (NPC attack, `battle_type: 'pvp_attack'`). `POST /battles/pvp/attack` (l.6100) — ungated instant PvP, **no frontend caller** (only tests `test_activity_lock.py`, `test_pvp_attack.py`). `POST /battles/pvp/invite` (l.5653) duel (training/death) — ungated. `POST /battles/pvp/party/{id}/invite` (l.8164) group-battle lobby — ungated.
- **inventory-service** (sync, httpx available, `settings.LOCATIONS_SERVICE_URL` exists, `INTERNAL_SERVICE_TOKEN` in `auth_http.py`): `POST /inventory/trade/propose` (main.py l.1916) — ungated.
- **party-service** (sync, httpx imported, `INTERNAL_SERVICE_TOKEN` in `internal_auth.py` and compose): `POST /party/{party_id}/invite` (main.py l.309), leader-only, same-location. **No `LOCATIONS_SERVICE_URL` setting.** Frontend callers: `ProfilePage/PartyTab/PartyTab.tsx` (`api/squads.ts invitePlayer`). This is the «отряд» system. The battle-service `/pvp/party` is a *battle lobby* (`PartyLobbyModal.tsx`, `api/party.ts inviteToParty`).
- **Frontend**: `gateConstants.ts` (`GATE_COST`, `GATE_LABEL` with `pvp: 'PvP'`, `GATE_ORDER` **without `pvp`**, `requiredSymbolsForGates`); `LocationPage.tsx` `gateOptions` (l.607, no `pvp` key) and `gateStatus` (l.526); `PostCreateForm.tsx` gate grid (l.~504-549), `onSubmit(content, gates)`; `PostEditModal.tsx`; `PlayerActionsMenu.tsx` (trade → `/inventory/trade/propose`, duel → `DuelInviteModal`/`DeathDuelConfirmModal` → `/battles/pvp/invite`, attack → `/battles/pvp/forced-request`); NPC attack via `useNpcAttack` from `PlayersSection.tsx`, `PostCard.tsx`, `NpcProfileModal.tsx`. Drafts do not store gates.

### Cross-Service Dependencies
```
frontend ──> locations-service  GET  /locations/{loc}/post-quest-options   (NEW, stage 1)
frontend ──> locations-service  POST /locations/{dest}/move_and_post, POST /locations/posts/  (+quest_objective_ids)
inventory-service ──> locations-service GET  /locations/internal/action-gate   (NEW caller, stage 3, trade)
party-service     ──> locations-service GET  /locations/internal/action-gate   (NEW caller, stage 3, party_invite)
battle-service    ──> locations-service POST /locations/internal/action-gate/consume (existing; new types duel, npc_attack)
frontend ──> battle-service POST /battles/npc-attack (NEW, stage 3)
```

### DB Changes
- Stage 1: new table `post_quest_objectives` (locations-service migration `079_post_quest_objectives`).
- Stage 3: none (`action_gates.action_type` is `String(20)`; longest new value `party_invite` = 12).

### Risks
- **Strict mode changes player-visible behaviour**: posts written by old clients / without chips stop advancing rp_post objectives. Accepted by owner. Mitigation: stage 1 ships backend + chips UI together (frontend task in stage 1, not stage 2).
- **Live quests mid-progress**: none lost — progress rows untouched; only *future* posts need chips.
- **Party**: `_advance_party_objective` keyed on objective id — selection check must happen BEFORE the party branch (in `_objective_matches`), otherwise unselected posts still mirror.
- **Fail-closed gate checks** in inventory/party: if locations-service is down, trade/party invite are refused (consistent with battle consumers).
- **Locking `POST /battles/`** may break hidden callers: verified only `useNpcAttack.ts` + tests call it. Tests must be updated.
- **Gate cost sum**: a post with many targets can require > 20000 chars; unchanged behaviour (no cap today).

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.0 Overview
| Stage | Ships | Backend | Frontend |
|-------|-------|---------|----------|
| 1 | Quest objectives selected per post (strict) | locations-service: table, chips endpoint, post validation, engine filter, idempotency | minimal «Задания» chips section in the current composer + counter (stage 2 restyles it) |
| 2 | Compact gates UI | none (optional: `quest_marks` already in stage 1) | composer + edit modal rework, post-card quest badges |
| 3 | Player/NPC interactions through gates | locations: new gate types; battle: duel/npc_attack/lock-down; inventory: trade check; party: invite check | new gate types in composer, gated PlayerActionsMenu, NPC attack route, party invite item |

---

### STAGE 1 — Quests through gates

#### 3.1.1 DB: `post_quest_objectives` (migration `079_post_quest_objectives`, revision id = file stem, 25 chars)
```sql
CREATE TABLE post_quest_objectives (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  post_id            INT       NOT NULL,          -- posts.id (same service; no FK — posts may be hard-deleted)
  character_id       INT       NOT NULL,
  character_quest_id BIGINT    NOT NULL,          -- the author's row at publication time
  objective_id       BIGINT    NOT NULL,          -- quest_objectives.id
  created_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_pqo_post_objective (post_id, objective_id)   -- its post_id prefix serves feed lookups
);
```
- Types must match the referenced columns' types (check `posts.id`, `character_quests.id`, `quest_objectives.id` in models before writing; use the same Integer/BigInteger). **No FKs** (avoids the MySQL FK-index gotcha and keeps post hard-delete paths untouched). Only the UNIQUE key (its prefix serves `post_id` lookups).
- Migration is idempotent (inspect → create if missing), like 078. Downgrade drops the table.
- ORM model `PostQuestObjective` in `models.py`.
- Purpose: (a) audit — what a post claimed; (b) feed `quest_marks` on post cards; (c) the UNIQUE key is the per-post-per-objective idempotency anchor together with the event receipt.

#### 3.1.2 Eligibility (single source of truth: `crud.eligible_post_quest_objectives(session, character_id, location_id, now)`)
An objective is eligible when ALL hold:
- `qo.objective_type = 'rp_post'`, `cqp.is_completed = 0`;
- `cq.character_id = :cid`, `cq.status = 'active'`, `quest_stages.STAGE_SCOPE_SQL`, `quest_stages.NOT_OVERDUE_SQL`;
- `qo.target_id IS NULL OR qo.target_id = :location_id`.
Returns rows: `objective_id, character_quest_id, quest_id, quest_title, description, min_chars (params or 300), intent, intent_target_id, current_count, target_count, party (cq.party_run_id IS NOT NULL)`.
Party membership sync is NOT done here (the engine still drops a left participant).

#### 3.1.3 `GET /locations/{location_id}/post-quest-options?character_id=` (NEW)
- Auth: `get_optional_user` + `visibility.require_private_access(session, character_id, current_user)` (owner / admin) — same as gate status.
- Response `200`:
```json
{
  "options": [
    {
      "objective_id": 123,
      "character_quest_id": 456,
      "quest_id": 78,
      "quest_title": "Патруль на реке",
      "description": "Пройти дозором вдоль берега",
      "min_chars": 1000,
      "intent": "combat",               // null when the objective needs no intent
      "intent_target_id": 901,          // null = any target of that intent
      "intent_target_name": "Волк",     // resolved via characters/nodes/dungeons/caravans like _GATE_TARGET_KIND; null if none/unknown
      "current_count": 0,
      "target_count": 1,
      "party": false
    }
  ]
}
```
- Sorted by quest title, then objective sort_order. Empty list when nothing eligible. No rate limit beyond Nginx defaults (read-only, small).
- Pydantic: `PostQuestOption`, `PostQuestOptionsResponse` (v1 syntax).

#### 3.1.4 Post creation contract (both `POST /locations/posts/` and `POST /locations/{dest}/move_and_post`)
New optional request field on `PostCreate` and `MovementPostRequest`:
```json
{ "quest_objective_ids": [123, 124] }   // default [], max 20 items, positive ints; duplicates collapsed
```
Server steps (in this order, after the existing length / gate shape checks, before creating the post):
1. Dedupe ids. If non-empty: load `eligible_post_quest_objectives(character_id, location_id_of_post)` (for move_and_post: the **destination**). Any id not in the eligible set → **400** `«Задание «{title}» нельзя засчитать в этом посте»` (unknown id → `«Задание недоступно для этого поста»`).
2. Intent requirement: for each selected objective with `intent`: the post's `gate_list` must contain that `action_type`; with `intent_target_id` its targets must contain it (targetless intent: just the type). Else **400** `«Для задания «{title}» отметьте в посте действие «{GATE_LABEL_NOMINATIVE[intent]}»{ с целью}»`.
3. Budget: `required = crud.required_symbols_for_post(gate_list, selected_min_chars)` = `max(300, Σ gate costs + Σ min_chars of selected)`. If `char_count < required` → **400** `«Для выбранных действий и заданий нужно минимум {required} символов (сейчас: {n})»`. Implement by extending `_validate_intent_post(char_count, gate_list, quest_min_chars: int = 0)`; `required_symbols_for_gates` keeps its signature (edit path, moderation) — add a sibling pure function, unit-testable.
4. After the post is created: insert `post_quest_objectives` rows (one per selected objective) in the request session and commit (failure → log warning, do not fail the post — same pattern as `create_action_gates`; but then do NOT emit the quest event for that objective).
5. Quest events: `_post_quest_events(location_id, char_count, gate_list, post_id, selected_objective_ids)`:
   - the four counter events unchanged;
   - the single anonymous `rp_post` event is **replaced** by one `rp_post` event **per selected objective**:
     ```python
     {"event_type": "rp_post", "target_id": location_id,
      "source_key": f"rpq:{post_id}:{objective_id}",
      "meta": {"chars": n, "intents": [...], "quest_objective_ids": [objective_id]}}
     ```
   - no selection → **no** `rp_post` event at all.
Response: unchanged `PostResponse` + new field `quest_marks` (see 3.1.6).

Backward compatibility: old clients omit the field → `[]` → post accepted, rp_post objectives do not advance (owner-approved strict mode).

#### 3.1.5 Engine change (strict selection)
- `_rp_post_params_match(params, meta)` gains an objective id: `_objective_matches(..., objective_id)` → for `rp_post`: `objective_id in set(meta.get("quest_objective_ids") or [])` is required **first**; then the existing min_chars / intent checks remain (defence in depth: the event carries the real intents and chars).
- The check must sit in `_objective_matches` (before the party branch in `_advance_matching_objectives`), so an unselected objective never mirrors.
- Idempotency: `source_key = "rpq:{post_id}:{objective_id}"` per event → `_claim_event_key` in the same transaction; a replay or duplicate batch is skipped. Plus `UNIQUE(post_id, objective_id)` in `post_quest_objectives`. Each event advances by `increment=1` → one post = +1 to that objective exactly once.
- Party: member A's selected objective O → `_advance_party_objective` mirrors to all active rows of the run (unchanged). Member B can select O on his own post and it counts again (different post) — intended. The `group_ref` receipt is not used for rp_post.
- `internal` batch endpoints (`/quests/internal/...`) unaffected; rp_post arriving without `quest_objective_ids` from anywhere advances nothing.

#### 3.1.6 Post feed field `quest_marks`
`PostResponse` (and wherever `gates`/`pending_gates` are batch-filled, `crud.gates_for_posts` pattern): `quest_marks: List[{"quest_title": str, "objective_id": int}] = []` filled by one batch query `post_quest_objectives JOIN quest_objectives JOIN quests WHERE post_id IN :ids`. Public like the rest of the post (the quest title of a public post is not sensitive — the post itself is the roleplay of that quest). Frontend badge in stage 2.

#### 3.1.7 Edits, moderation, deletion
- `PUT /locations/posts/{id}` (`PostEditRequest`): no `quest_objective_ids` field; quest selection is immutable after publication (Q1 default). Edits never emit quest events (unchanged).
- `review_gate_request` approval: grants gates only; no quest events (Q2 default).
- Post delete: `post_quest_objectives` rows are kept (audit); progress not reverted (consistent with current counters). If a delete path hard-deletes posts, rows become orphans — harmless (no FK); `quest_marks` query joins on the post ids being rendered only.

#### 3.1.8 Security
- Ownership: post endpoints already verify character ownership; eligibility is computed server-side from the author's own rows — a client cannot claim someone else's objective (not in eligible set → 400).
- Input: `quest_objective_ids: conlist(conint(gt=0), max_items=20)`.
- Error texts in Russian, no ids leaked beyond the player's own quest titles.

#### 3.1.9 Frontend (stage 1, minimal)
- `api` call `GET /locations/{id}/post-quest-options` in `LocationPage.tsx` (refetch on mount, after a successful post, on character change). Errors → visible inline message in the section «Не удалось загрузить задания» + toast; never silent.
- `PostCreateForm.tsx`: new prop `questOptions: PostQuestOption[]`; a «Задания» section listing chips «📜 {quest_title} — {min_chars} симв.» (+ «· {current}/{target}» when target_count > 1; «· отряд» when party). Selecting a chip whose objective requires an intent **auto-selects** that intent target if it is in `gateOptions` (and shows a hint «нужно действие: …»); if the target is not available here, the chip is disabled with the hint «Цель действия сейчас не на локации». Deselecting the chip does not remove the auto-selected gate.
- Counter: `requiredSymbolsForPost(gates, selectedQuestMinChars)` in `gateConstants.ts` (mirror of the server function).
- `onSubmit(content, gates, questObjectiveIds)`; `handleSubmitPost` sends `quest_objective_ids`.
- Types in `components/pages/LocationPage/types.ts` (or `types/quests.ts`): `PostQuestOption`.
- This section is restyled into the compact system in stage 2; in stage 1 it may follow the existing grid look (but it is a new block → Tailwind, mobile-safe).

---

#### 3.1.10 Stage 1b — counters through chips (owner decision: strict mode)
- `write_posts`, `write_post_in_location`, `write_chars`, `write_chars_in_location` are offered in `post-quest-options` next to `rp_post` (same scope SQL; the two `_in_location` types only when `target_id` = the post's location or NULL; move_and_post — destination). New response field `objective_type`; counters carry `min_chars = 300` (`crud.POST_COUNTER_RESERVE_CHARS`) and no intent.
- Budget: `max(300, Σgates + Σrp_min_chars + 300 × counter chips)` — implemented by the counters' `min_chars`, so `required_symbols_for_post` / frontend `requiredSymbolsForPost` are unchanged.
- Credit: `write_posts*` +1; `write_chars*` share `floor((chars − Σgates − Σrp_min_chars − 300 × write_posts* chips) / n_char_chips)` (`crud.post_char_counter_share`).
- Events: one per selected objective, `meta.quest_objective_ids = [id]`, `source_key = rpc:{post}:{objective}`; no selection → no events. `_objective_matches` requires the selection for rp_post AND the four counters before the party branch (`_post_objective_selected`, old name `_rp_post_selected` kept as alias).
- Rows in `post_quest_objectives` as for rp_post (📜 badge, edit lock unchanged).
- House posts (`houses.create_post`) no longer emit `write_posts` / `write_chars` (no chips there; under strict mode they would be no-ops). No other emitters of these types exist (grep: battle-pass-service counts posts from its own SQL, not quest events).

### STAGE 2 — Compact gates UI (frontend only)

#### 3.2.1 Component structure (new, Tailwind, TypeScript, no `React.FC`)
- `components/pages/LocationPage/PostActionsPicker/PostActionsPicker.tsx` — shared by `PostCreateForm` and `PostEditModal`.
  Props:
  ```ts
  interface PostActionsPickerProps {
    gateOptions: GateOptions;                    // per type → targets
    selectedGates: Record<string, number[]>;
    onToggleGate: (type: string, targetId: number) => void;
    questOptions?: PostQuestOption[];            // omitted in edit mode
    selectedQuestIds?: number[];
    onToggleQuest?: (objectiveId: number) => void;
    lockedGates?: PostGate[];                    // edit mode: gates the post already owns (read-only chips)
    lockedQuestMarks?: { quest_title: string }[];// edit mode: read-only quest chips
    requiredSymbols: number;
    disabledTypes?: Record<string, string>;      // type → hint (e.g. "нет целей на локации")
  }
  ```
- Collapsed row (default): `Действия в посту: нет · минимум 300 симв.` + `+ Добавить действие` (btn-line). With selections: removable chips `⚔ Волк ✕`, `📜 Патруль на реке ✕` (wrap on mobile) + `· минимум 1200 симв.`.
- Expanded panel: section «Задания» (if any quest options) then one accordion row per gate type in `GATE_ORDER` that has options: header `icon label · cost симв./цель · (выбрано N)`; body = target chips; a search input appears when a type has > 8 targets (client-side filter by name, case-insensitive).
- Panel close: «Готово» button and outside click; selection state lives in the parent.
- Mobile 360px: full-width panel, chips wrap, no horizontal scroll; touch targets ≥ 32px high.
- Design system: `gray-bg`/transparent backgrounds, `gold-outline`, `btn-line`, `rounded-card`; read `docs/DESIGN-SYSTEM.md` first.
- `gateConstants.ts`: keep the pure functions; add `GATE_SEARCH_THRESHOLD = 8`, `requiredSymbolsForPost`. Old SCSS: none expected (already Tailwind) — if any SCSS touched, migrate.
- `PostCard.tsx`: render `quest_marks` as small `📜 {quest_title}` badges next to the existing gate badges.
- `PostEditModal.tsx`: use the picker in edit mode (existing gates + quest marks locked, new gates selectable as today → moderation request; quest section hidden).

---

### STAGE 3 — Player / NPC interactions through gates

#### 3.3.1 New / changed gate types (locations-service `crud.py` + mirrors)
| action_type | Label (composer) | Cost/target | Target | Consumption | Checked/consumed by |
|---|---|---|---|---|---|
| `trade` | Обмен | 400 | player character on this location | checked (open while on location) | inventory-service `POST /inventory/trade/propose` |
| `duel` | Вызов на бой | 500 | player character | consumed | battle-service `POST /battles/pvp/invite` (training & death) and `POST /battles/pvp/party/{id}/invite` (Q4) |
| `pvp` (existing) | Нападение на игрока | 1000 | player character | consumed (unchanged) | battle-service `POST /battles/pvp/forced-request` |
| `party_invite` | Пригласить в отряд | 400 | player character | checked | party-service `POST /party/{party_id}/invite` |
| `npc_attack` | Нападение на НПС | 1000 | non-mob NPC on this location | consumed | battle-service `POST /battles/npc-attack` (NEW) |

Changes:
- `GATED_POST_TYPES` += `trade, duel, party_invite, npc_attack`; `GATE_SYMBOL_COST` += `trade 400, duel 500, party_invite 400, npc_attack 1000`, pvp 500 → 1000 (owner values, 2026-12-16); `GATE_LABELS` (genitive, «Для … выберите цель»): `trade: "обмена"`, `duel: "вызова на бой"`, `pvp: "нападения на игрока"`, `party_invite: "приглашения в отряд"`, `npc_attack: "нападения на НПС"`; `_GATE_TARGET_KIND` += all four → `"character"`.
- `schemas.QUEST_RP_POST_INTENTS` += the four (Q7); frontend `types/quests.ts QUEST_POST_INTENTS` + `ObjectiveParamsEditor` labels.
- **Target validation** (new `crud.validate_character_gate_targets(session, gate_list, location_id, author_character_id)`, called next to `validate_caravan_targets` in both post paths and in `edit_post`'s new-gates branch): for `trade/duel/pvp/party_invite` every target must be a player character (`is_npc = 0`), ≠ author, `current_location_id = location_id` → else 400 `«Игрок не находится на этой локации»` / `«Нельзя выбрать себя»`; for `npc_attack` every target must be `is_npc = 1 AND npc_role <> 'mob'` (or NULL role) on this location → else 400 `«НПС нет на этой локации»`. One query for all targets.
- Gate status endpoint unchanged — the new types just appear in `{action_type: [ids]}`.
- `expire_action_gates` on leaving location already covers "valid while in location" for trade/party_invite.

#### 3.3.2 inventory-service — trade
- Before `create_trade_offer` (after all current validations): `_require_gate(initiator_id, init_loc, "trade", target_id)` → sync `httpx.get(f"{LOCATIONS_SERVICE_URL}/locations/internal/action-gate", params=..., headers={"X-Internal-Token": ...}, timeout=5)`; `open != true` or any error → **403** `«Нужен пост с действием «Обмен» с этим персонажем»`. Fail closed.
- Responder (`/trade/{id}/respond`, confirm, etc.) untouched.

#### 3.3.3 party-service — squad invite
- Add `LOCATIONS_SERVICE_URL: str = "http://locations-service:8006"` to `config.py` and `LOCATIONS_SERVICE_URL: http://locations-service:8006` to party-service `environment:` in BOTH `docker-compose.yml` and `docker-compose.prod.yml` (prod overrides the whole env block — verified).
- In `invite_member` after the same-location check: check gate `party_invite` (leader character, leader location, target) via internal check; fail → **403** `«Нужен пост с действием «Пригласить в отряд» с этим персонажем»`. Fail closed.
- `respond_invite` untouched.

#### 3.3.4 battle-service
- `POST /battles/pvp/invite`: after all validations and the duplicate check, before insert: `_consume_action_gate(initiator, loc, "duel", target)`; false → **403** `«Нужен пост с действием «Вызов на бой» с этим персонажем»`. Respond/accept untouched.
- `POST /battles/pvp/party/{party_id}/invite` (Q4 default): same `duel` consume with `party.location_id`; same 403 text.
- `POST /battles/pvp/forced-request`: unchanged logic; message → `«Нужен пост с действием «Нападение на игрока» с этим персонажем»`.
- **NEW `POST /battles/npc-attack`** — request `NpcAttackRequest {character_id: int, npc_id: int}`; response `BattleCreated` (same as `/mob-attack`), 201.
  Checks (mirror `/mob-attack`): ownership (403), attacker in a location (400), target is `is_npc=1`, `npc_role` ≠ `mob` (400 «Это не НПС» / for mobs «На мобов нападают через раздел «Противники»»), same location (400), `_ensure_npc_available` (409), not in battle both sides (400), `_ensure_not_activity_locked` attacker, then `_consume_action_gate(char, loc, "npc_attack", npc_id)` → 403 `«Нужен пост с действием «Нападение на НПС» с этим персонажем»`; then `_assemble_battle(db, [char, npc], [0, 1], "pvp_attack", loc)` — **same battle_type as today**, so law/reputation hooks on battle end keep working.
- **Lock `POST /battles/`** (Q8 default): add `Depends(require_permission("battles:manage"))` (admins + roles holding it). Players → 403. No migration (permission exists).
- **Close `POST /battles/pvp/attack`**: verified no frontend/service caller → remove the route (or return 410 `«Мгновенное нападение отключено — используйте «Напасть» через пост»`). Recommendation: **delete route + response model if unused elsewhere**; update `test_pvp_attack.py`/`test_activity_lock.py` accordingly.

#### 3.3.5 Frontend (stage 3)
- `gateConstants.ts`: `GATE_COST` += trade 400, duel 500, party_invite 400, npc_attack 1000, pvp → 1000; `GATE_LABEL`: pvp → «Нападение на игрока», trade «Обмен», duel «Вызов на бой», party_invite «Пригласить в отряд», npc_attack «Нападение на НПС»; `GATE_STYLE` icons (🤝, 🤺, ⚔, 🛡, 🗡); `GATE_ORDER` += `pvp, trade, duel, party_invite, npc_attack` (pvp only when location is not safe).
- `LocationPage.tsx gateOptions`: player types ← `location.players` minus own character (`{id: character_id, name}`); `pvp` omitted on `marker_type === 'safe'`; `npc_attack` ← `location.npcs` (non-mob).
- `PlayersSection.tsx` → `PlayerActionsMenu.tsx`: new prop `gateStatus: Record<string, number[]>`; each item enabled only if `gateStatus[type]` contains the target id (or `null` wildcard): Обмен ↔ `trade`, тренировочный/смертельный вызов ↔ `duel`, Напасть ↔ `pvp`, Пригласить в отряд ↔ `party_invite`. Disabled items show the hint (Q6 default). After a consuming action → `onBoardGatesStale`-style `refetchGates()` callback.
- «Пригласить в отряд» item (Q5 default): visible when `GET /party/mine` (already used by PartyTab) says current character is leader with free slot; calls `api/squads.invitePlayer(partyId, target)`; errors → toast with server detail.
- `hooks/useNpcAttack.ts` → `POST /battles/npc-attack {character_id, npc_id}`; callers (`PlayersSection`, `PostCard`, `NpcProfileModal`) disable the attack button without an `npc_attack` gate for that NPC and show the hint «Нужен пост «Нападение на НПС» (1000 симв.)».
- `PartyTab.tsx` and `PartyLobbyModal.tsx`: no new gating UI needed beyond showing the server 403 detail (already toasted) — verify the message is surfaced.
- `useNpcAttack.ts` is already `.ts`; `PlayerActionsMenu.tsx` already `.tsx`; any touched `.jsx` → migrate.

#### 3.3.6 Implementation notes (stage 3, 2026-12-16)
- Owner values applied: trade 400, duel 500, pvp 1000, npc_attack 1000, party_invite 400 (backend `GATE_SYMBOL_COST` + frontend `GATE_COST`).
- `battles:manage` already existed (user-service migration `0008`, Admin + Moderator) — no new migration; RBAC test section `TestBattlesManagePermission` added.
- `POST /battles/` keeps its old ownership check (the admin must own one participant) on top of `battles:manage`. Only caller was `useNpcAttack.ts`; internal services use `/battles/internal/*`; autobattle-service does not call it.
- All battle-side gate consumes go through `_consume_action_gate` (`_consume_pvp_gate` is a thin wrapper).
- Frontend: gate / squad state is shared through `LocationInteractionContext` (provided by `LocationPage`) instead of props; `PlayerActionsMenu` renders through a portal (anchored on ≥ sm, bottom sheet on < sm) because the «Кто здесь» card clips overflow. NPC «Напасть» buttons without the gate stay visible but muted; a tap toasts the hint (tooltips are invisible on touch); the NPC profile modal shows the hint as text and disables the button.
- Gate check order: cheap validations (ownership, location, membership, duplicates, levels) answer first; the gate is the last check, so an invalid request never spends a consumable gate.

### Security Considerations (all stages)
- Authentication: all new player endpoints use the service's existing `get_current_user_via_http`; chips endpoint uses owner/admin private access. Internal gate calls use `X-Internal-Token`, fail closed.
- Authorization: gates bind to (character, location, target); targets validated server-side (player on the same location / NPC on the same location).
- Rate limiting: existing Nginx zones for posts and battles; no new public write endpoint except `/battles/npc-attack` (same zone as `/battles/`).
- Input validation: `quest_objective_ids` list size ≤ 20, positive ints; new gate types validated by `validate_gate_shape` + target validation.
- Closing two ungated battle creation paths (`POST /battles/` for players, `/pvp/attack`) is a security fix.

### DB Changes (summary)
- `079_post_quest_objectives` (locations-service): CREATE TABLE as above; idempotent; downgrade drops it. No other schema changes.

### Data Flow
```
Stage 1:
Player → PostCreateForm → GET /locations/{loc}/post-quest-options → chips
Player → POST /locations/{dest}/move_and_post {content, gates, quest_objective_ids}
   locations-service: validate eligibility + intents + budget → posts, action_gates, post_quest_objectives
   background: process_quest_event_batch([...counters, rp_post×N with source_key rpq:{post}:{obj}])
       → _objective_matches requires obj ∈ meta.quest_objective_ids → advance (party mirror) → notify

Stage 3:
Post with gate trade→X  → action_gates(open)
PlayerActionsMenu «Обмен» → inventory POST /inventory/trade/propose → GET locations /internal/action-gate (check) → trade
«Вызов» → battle POST /pvp/invite → POST locations /internal/action-gate/consume (duel) → invitation
«Напасть» → battle POST /pvp/forced-request → consume pvp → admin queue
«Пригласить в отряд» → party POST /party/{id}/invite → GET /internal/action-gate (party_invite) → invite
NPC «Напасть» → battle POST /battles/npc-attack → consume npc_attack → battle (pvp_attack)
```

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Stages are sequential: stage N+1 starts after stage N is reviewed (and, per owner, deployed). Within a stage, tasks marked ∥ can run in parallel.

### Stage 1 — Quests through gates

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | Migration `079_post_quest_objectives` + ORM model `PostQuestObjective` (types matching referenced PKs, UNIQUE(post_id, objective_id), no FKs, idempotent, downgrade). | Backend Developer | DONE | `locations-service/app/alembic/versions/079_post_quest_objectives.py`, `app/models.py` | — | `alembic upgrade head` and `downgrade -1` + `upgrade` again run clean in the dev container; `py_compile` OK. |
| 2 | Eligibility function `eligible_post_quest_objectives`, pure `required_symbols_for_post`, endpoint `GET /locations/{location_id}/post-quest-options` (3.1.2–3.1.3), schemas. | Backend Developer | DONE | `app/crud.py`, `app/main.py`, `app/schemas.py` | #1 | Returns only rp_post, active, current stage, not overdue, location-matching or location-less objectives; owner/admin only (403 otherwise); intent target name resolved. |
| 3 | Post paths: `quest_objective_ids` on `PostCreate`/`MovementPostRequest`; eligibility/intent/budget validation (3.1.4 steps 1–3) in both `POST /posts/` and `move_and_post` (destination); insert `post_quest_objectives`; `_post_quest_events` emits one `rp_post` per selected objective with `source_key rpq:{post}:{obj}` and `meta.quest_objective_ids`, none without selection. | Backend Developer | DONE | `app/main.py`, `app/crud.py`, `app/schemas.py` | #2 | Old payload (no field) still 200; errors Russian per spec; 2 chips × 1000 need 2000 chars; chip with intent rejected without that gate/target. |
| 4 | Engine strict mode: `_objective_matches`/`_rp_post_params_match` require objective id ∈ `meta.quest_objective_ids` (before party branch); `quest_marks` batch fill on post feeds (`PostResponse`). | Backend Developer | DONE | `app/crud.py`, `app/schemas.py` | #3 | Post selecting A advances only A even if B matches; replay of the same batch does nothing; party run mirrors only the selected objective. |
| 5 | Composer «Задания» chips (minimal, Tailwind, mobile), fetch options in LocationPage, counter `requiredSymbolsForPost`, auto-select required intent target, send `quest_objective_ids`, visible errors. | Frontend Developer | TODO | `LocationPage.tsx`, `PostCreateForm.tsx`, `gateConstants.ts`, `LocationPage/types.ts` | #2, #3 (contract) — can start ∥ with #3/#4 from the contract | `npx tsc --noEmit` + `npm run build` pass; chips appear only on matching locations; counter equals server requirement; 360px OK. |
| 6 | Tests: eligibility filters (stage, overdue, location NULL/other, completed), endpoint auth, validation errors (unknown/ineligible id, missing intent, budget sum), event emission (per-objective events, source_key, none without selection), engine strictness incl. party mirroring and idempotent replay, `required_symbols_for_post` pure tests, migration smoke if pattern exists. Update existing rp_post tests that relied on "any post counts". | QA Test | DONE | `locations-service/app/tests/test_post_quest_objectives.py` (+ fixes in existing rp_post tests) | #1–#4 | `pytest` for locations-service green in container. |
| 7 | Review stage 1 + live check: on dev, take two rp_post quests on one location, post with one chip → only that one advances; post without chips → none; invalid id → 400 shown in UI. | Reviewer | DONE | all | #1–#6 | Checklist + live verification passed. |

### Stage 2 — Compact gates UI

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 8 | `PostActionsPicker` (3.2.1): collapsed one-line summary with removable chips and total minimum, «+ Добавить действие», accordion per type, search > 8 targets, «Задания» section, read DESIGN-SYSTEM first. Integrate into `PostCreateForm` (replace the grid + stage-1 section) and `PostEditModal` (edit mode: locked existing gates/quest marks). Quest badges on `PostCard` from `quest_marks`. | Frontend Developer | DONE | `PostActionsPicker/PostActionsPicker.tsx` (new), `PostCreateForm.tsx`, `PostEditModal.tsx`, `PostCard.tsx`, `gateConstants.ts` | Stage 1 done | tsc + build pass; collapsed by default; same wire payload as before; 360px no horizontal scroll; no new SCSS; no `React.FC`. |
| 9 | Review stage 2 + live check (desktop + 360px emulation), create & edit flows, errors visible. | Reviewer | DONE | all | #8 | PASS. (No backend change → no QA task.) |

### Stage 3 — Player / NPC interactions through gates

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 10 | locations-service: new gate types/costs/labels/target kinds (3.3.1), `validate_character_gate_targets` in both post paths + edit new-gates branch, `QUEST_RP_POST_INTENTS` extended. | Backend Developer | DONE | `locations-service/app/crud.py`, `app/main.py`, `app/schemas.py` | Stage 2 done | Post with `trade→X` (X here) creates gate; X elsewhere / self / NPC for player types → 400; `npc_attack` on a mob → 400. |
| 11 ∥ | battle-service: `duel` consume in `/pvp/invite` and `/pvp/party/{id}/invite`; new `POST /battles/npc-attack`; `POST /battles/` → `battles:manage`; remove `/pvp/attack`; forced-request message. | Backend Developer | DONE | `battle-service/app/main.py`, `app/schemas.py` | #10 (types exist) | Without gate → 403 texts; with gate → works and gate consumed once; NPC attack creates `pvp_attack` battle; players get 403 on `POST /battles/`. |
| 12 ∥ | inventory-service trade check; party-service invite check + `LOCATIONS_SERVICE_URL` setting & compose env (both compose files if overridden). | Backend Developer | DONE | `inventory-service/app/main.py`, `party-service/app/main.py`, `party-service/app/config.py`, `docker-compose.yml`, `docker-compose.prod.yml` (prod overrides party-service `environment:` — verified) | #10 | Gate checked not consumed (two proposals after cancel work while on location); fail closed on locations error → 403. |
| 13 | Frontend: new types in `gateConstants`/`gateOptions` (pvp selectable on non-safe), `PlayerActionsMenu` gated by `gateStatus` with hints + «Пригласить в отряд» (Q5), `useNpcAttack` → `/battles/npc-attack` with gate-aware buttons, refetch gates after consuming actions, `types/quests.ts` + `ObjectiveParamsEditor` intents. | Frontend Developer | DONE | `gateConstants.ts`, `LocationPage.tsx`, `PlayersSection.tsx`, `PlayerActionsMenu.tsx`, `hooks/useNpcAttack.ts`, `PostCard.tsx`, `NpcProfileModal.tsx`, `api/pvp.ts`, `types/quests.ts`, `Admin…/ObjectiveParamsEditor.tsx` | #10, #11, #12 (contracts; can start ∥ from spec) | tsc + build pass; every API error toasted in Russian; 360px menu fits. |
| 14 | Tests: locations (new types shape/cost/target validation, quest intent validation); battle (duel consume on invite & lobby invite, npc-attack happy/403/mob/other-location/KO, `POST /battles/` 403 for players, `/pvp/attack` gone — update `test_pvp_attack.py`, `test_activity_lock.py`, `test_endpoint_auth.py`, `test_law_guard_battle.py`); inventory (trade 403 without gate, OK with, fail-closed); party (invite 403 without gate, OK with, fail-closed). Security cases: target = self, foreign character id, other location. | QA Test | DONE | `locations-service/app/tests/test_gates_player_types.py`, `battle-service/app/tests/test_gated_interactions.py`, `inventory-service/app/tests/test_trade_gate.py`, `party-service/tests/test_invite_gate.py` (+ updates) | #10–#12 | pytest green in all four services. |
| 15 | Review stage 3 + live: two test characters on one location; each interaction blocked without post, works with the post; NPC attack 1000 gate; trade gate survives use, vanishes after leaving. | Reviewer | DONE | all | #10–#14 | PASS. |

Technobook article update — handled by PM after deploy (not a task here).

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 (stage 1, task #7) — 2026-12-16
**Result:** PASS

#### Scope reviewed
locations-service: `079_post_quest_objectives.py`, `models.py` (`PostQuestObjective`), `schemas.py`, `crud.py`, `main.py`, tests (new `test_post_quest_objectives.py` + head/rp_post updates), `docs/services/locations-service.md`. Frontend: `LocationPage.tsx`, `PostCreateForm.tsx`, `gateConstants.ts`, `LocationPage/types.ts`.

#### Findings
- **Ownership / security:** options endpoint uses `visibility.require_private_access` (anon → 403 live; non-owner 403 covered by `test_endpoint_owner_only`). `quest_objective_ids` are resolved only against the author's own eligible rows (`cq.character_id = :cid`), post endpoints already run `verify_character_ownership` → another character's objective cannot be claimed (400 «Задание недоступно для этого поста», no title leak for foreign quests). Input `conlist(conint(gt=0), max_items=20)` (live: 21 ids → 422, negative → 422). Raw SQL is parameterised (`_in_params`).
- **Strictness / engine:** `_rp_post_selected` sits at the top of `_objective_matches`, i.e. before the party branch → unselected objectives neither advance nor mirror. Length/intent checks kept as defence in depth. Dedupe both in request (`select_post_quest_objectives`) and via receipt `rpq:{post}:{obj}` + `UNIQUE(post_id, objective_id)`. Stage/overdue filters reuse `STAGE_SCOPE_SQL`/`NOT_OVERDUE_SQL` (same as the engine).
- **Transactions:** `post_quest_objectives` insert is a separate commit after the post; failure → rollback + refresh of the post, empty `recorded` → no rp_post event for those objectives (matches 3.1.4 step 4). Session uses `expire_on_commit=False`, ids captured before the commit.
- **Migration:** revision id 25 chars ≤ 32, `down_revision = 078_quest_title_reward`, single head; table creation guarded by `inspect().get_table_names()` (idempotent), no FKs, no ENUM/ALTER on existing tables → safe on prod data. Applied locally (`alembic_version_locations = 079_post_quest_objectives`, `SHOW CREATE TABLE` matches spec).
- **Cross-service:** only `create_new_post` and `move_and_post` emit quest events (`_emit_quest_events` has exactly these two callers); no other service sends `rp_post` quest events (character-service `rp_post` is a character_logs type, unrelated). NPC posts, quick_move, sea/caravan paths never emitted `rp_post` before → nothing silently died. Internal batch events with `rp_post` and no `quest_objective_ids` now advance nothing — intended (strict mode).
- **Frontend rules:** TypeScript only, Tailwind only (`chip-outline` from the design system), no `React.FC`, load errors shown inline + toast in Russian, 360px OK.
- **Docs:** `docs/services/locations-service.md` updated (endpoint, table, section «Задания через гейты»).
- **Fixed by reviewer (minor):** `PostCreateForm.tsx` client-side budget toast always said «действий и заданий» even without selected chips; now mirrors the server wording («…действий нужно минимум…» without chips). tsc + build re-run green.
- **Note (not blocking):** local DB still holds one row `post_quest_objectives.id=3` (post 990219, objective 990032) from Backend Dev's live check — local test data only.

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS (also after reviewer fix)
- [x] `npm run build` — PASS (also after reviewer fix)
- [x] `py_compile` (main, crud, schemas, models, migration 079, new test) — PASS
- [x] `pytest` targeted (new file, test_quest_new_objectives, migration-head tests, posts/gates tests: 14 files) — PASS, 716 passed
- [x] `pytest` full locations-service suite (`--asyncio-mode=auto`) — PASS, 5494 passed, 9 skipped (24:49)
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- Page tested: `http://localhost/location/197`, character 761 (Аэлис); seeded 3 temporary rp_post quests (1000 @197, 1000×2 @197, 300 + intent «Диалог с НПС → Петя», no location).
- Chips render with min / progress `0/2` / intent hint; two 1000 chips → «Минимум 2000»; chip with intent auto-selects «Петя» → 1000+300+500 = 1800; removing the gate turns the hint red and blocks publishing client-side (no request sent).
- Post with only «Патруль» chip (1133 chars) → only «Патруль» advanced (the other 1000-char objective on the same location stayed 0/2); one `post_quest_objectives` row, receipt `rpq:{post}:{obj}`; chip disappears after refetch.
- Post with «Разговор с Петей» (839/800) → advanced, `npc_dialogue` gate created.
- Old-client payload without `quest_objective_ids` (1250 chars) → 200, nothing advanced.
- API: foreign objective → 400 «Задание недоступно для этого поста»; budget → 400 «Для выбранных действий и заданий нужно минимум 1000 символов (сейчас: 623)»; missing intent → 400 «Для задания «…» отметьте в посте действие «Диалог с НПС» с целью «Петя»»; anon options → 403.
- 360px (iframe emulation): chips wrap, no horizontal scroll (scrollWidth 341 < 356).
- Console errors: NONE. All test data (posts, gates, rows, receipts, quests, character logs) removed.

### Review #2 (stage 2, task #9) — 2026-12-16
**Result:** PASS (after one reviewer fix)

#### Scope reviewed
Frontend only: new `PostActionsPicker/PostActionsPicker.tsx`, `PostActionsPicker/questChips.ts`; modified `PostCreateForm.tsx`, `PostEditModal.tsx`, `PostCard.tsx`, `gateConstants.ts` (`GATE_SEARCH_THRESHOLD = 8`), `LocationPage/types.ts` (`QuestMark`, `Post.quest_marks`). No backend change → no QA task required.

#### Findings
- **Owner requirements:** collapsed by default to «Действия в посту: нет · минимум 300 симв.» + «+ Добавить действие»; selected quests/gates are removable chips with the total minimum in the same line; panel shows «Задания» first, then one accordion row per gate type (`icon label · cost · выбрано N`), search when a type has > 8 targets; shared picker in create and edit (edit: no quest section, owned gates / quest marks / pending request are read-only 🔒/⏳ chips, new gates go to moderation with the notice before saving); 📜 badges on `PostCard` from `quest_marks`.
- **Stage-1 behaviour preserved:** helpers moved verbatim to `questChips.ts`; `toggleQuest` (auto-select of the required intent), disabled chips with hints, client budget/intent checks and `requiredSymbolsForPost` untouched in `PostCreateForm`; wire payload of `move_and_post` / edit unchanged (selection state and payload building stay in the parents).
- **Rules:** TypeScript, Tailwind only (no SCSS), no `React.FC`, no `any`; design-system classes (`chip-outline`, `btn-blue`, `input-underline`, `rounded-card`, `text-site-red`, `ease-site`); quest-options load error shown inline with «Повторить» (Russian); buttons `type="button"`, `aria-expanded` / `aria-pressed` / `aria-controls` / `aria-label` on remove buttons.
- **Bug found and fixed by reviewer (BLOCKING before fix):** the outside-click handler closed the panel on `mousedown`. Collapsing the panel shifts the editor and the «Опубликовать» button up under the pointer, so `mouseup` lands on another element and the click is lost — reproduced live: with the panel open, clicking «Опубликовать» only collapsed the panel and sent no request (same for «Сохранить» in the edit modal). Fix in `PostActionsPicker.tsx`: close on `click` (after the target's own handler), ignoring targets already detached from the DOM (a removed chip's ✕ must not count as an outside click). Re-verified live: publish with the panel open sends the post; removing a chip via ✕ keeps the panel open.
- **Notes (not blocking):** in the edit modal the minimum counts gates only (quest minimums are not re-checked on edit) — matches the server's `edit_post` budget, pre-existing semantics. A long target name that wraps inside a target chip is centre-aligned (cosmetic).

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS (before and after the fix)
- [x] `npm run build` — PASS (before and after the fix)
- [x] `py_compile` — N/A (no backend change)
- [x] `pytest` — N/A (no backend change)
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- Page tested: `http://localhost/location/197` and `/location/196` (neighbour), character 761 (Аэлис); 3 temporary rp_post quests (1000×2 @197, 500 no location, 300 + intent «Диалог с НПС → Петя»).
- Collapsed by default; Беседа chip auto-selected «Петя» → 300+1000+500 = 1800; removing «Петя» via ✕ → hint turns red; wolf 200 → 1200; 6 mob targets (no search at threshold 8).
- Post with «Патруль» chip + wolf gate (1217/1200), published with the panel open (after fix) → only «Патруль» advanced (1/2), one `post_quest_objectives` row, combat gate created; card shows «📜 [РЕВЬЮ] Патруль у холма» + «⚔ Нападение на мобов».
- Edit modal: 🔒 quest and gate chips, no quest section; added «Сбор ресурсов → Токсичная жила» (700) → «Пост изменён. Заявка … отправлена»; reopening shows «⏳ Сбор ресурсов · на рассмотрении» and the «уже есть заявка» note, no add button.
- Post with movement (`/location/196`, no actions, 325 chars): published, character moved, nothing advanced; quest chip requiring an action absent there is disabled with «Действие … недоступно на этой локации».
- NPC mode: picker hidden, button «Опубликовать от НПС»; picker returns after unticking.
- Search: threshold temporarily set to 3 (restored to 8, diff verified) → «Поиск цели…» filters («мерз» → 2 targets, «zzz» → «Ничего не найдено»).
- 360px (iframe 360 CSS px): `scrollWidth 341 = clientWidth`, no element past the viewport, all picker buttons ≥ 32px high, chips wrap.
- Console errors: NONE (only React Router future-flag warnings).
- Cleanup: posts 990225/990226, quest rows, gates, gate request, receipt, drafts, character logs removed; location restored to 197, XP (−15) and stamina (+1) reverted.

### Review stage 1b (post counters through chips) — 2026-12-16
**Result:** PASS

#### Scope reviewed
Backend: `crud.py` (`gate_symbol_total`, counter type constants, `_post_objective_selected` + alias, eligibility SQL, `_selected_post_objectives`, `post_char_counter_share`, `post_quest_events`), `main.py` (`_recorded_quests`, both post paths), `schemas.py` (`PostQuestOption.objective_type`), `houses.py` (counter events removed). Tests: new `test_post_quest_counters.py`, adapted `test_post_quest_objectives.py`, `test_quest_new_objectives.py`, `test_quest_party.py`, `test_quest_rework_core.py`, `test_quest_rework_qa.py`. Frontend: `questChips.ts`, `PostActionsPicker.tsx`, `types.ts`, `gateConstants.ts` (comment), `QuestEditor.tsx` (hints).

#### Findings
- **Budget:** counters carry `min_chars = 300` from `eligible_post_quest_objectives`, so the unchanged `required_symbols_for_post` / `requiredSymbolsForPost` give `max(300, Σgates + Σrp_min + 300 × counter chips)`. Correct.
- **Credit:** `write_posts*` +1; `write_chars*` share = `floor((chars − Σgates − Σrp_min − 300 × post-counter chips) / n_char_chips)`. Under an enforced budget the share is always ≥ 300; `max(0, …)` + `increment < 1 → skip` guard the zero/negative case (no event). `char_count` used for credit (`calculate_post_xp`) = the same plain-text length the budget is checked against. The SQL clamp caps overflow at target.
- **Strict mode / party:** `_objective_matches` rejects all five post-selected types without the objective's id in `meta.quest_objective_ids` BEFORE the party branch → no mirroring of unselected objectives; one event per objective, each with its own `meta` list, so a chip never advances a sibling objective of the same type.
- **Location:** `_in_location` counters are offered only when `target_id` = this location or NULL; the event carries `target_id = location` (destination for `move_and_post`), and the engine re-checks the target.
- **Replay:** per-event receipt `rpc:{post}:{objective}` (distinct from `rpq:`), verified live in `quest_event_receipts`.
- **Security:** ids are validated through the same `select_post_quest_objectives` path as rp_post — a foreign / ineligible id → 400 «Задание недоступно для этого поста» (no title leak), own quest not eligible here → «нельзя засчитать в этом посте». Events are built only from the recorded eligible rows (`_recorded_quests`), so a failed `post_quest_objectives` insert emits nothing.
- **Tests:** existing counter tests were adapted by adding the selection meta, not weakened; negative cases were added (no chip → nothing, chip of another objective → nothing, other location → nothing). Matrix / counting / clamp / batch semantics still asserted.
- **Frontend:** TS, Tailwind only, no `React.FC`; chip labels «Написать постов: x/y» / «Символов: x/y», hints for counters; server errors shown as before.
- **Product note (not a defect):** house posts (`houses.create_post`) no longer emit `write_posts` / `write_chars` — owner decision pending.
- **Notes (non-blocking):** several counter chips of one quest show the same quest title; they are distinguishable only by the progress label (objective description is not shown). Battle-pass `write_posts` missions are unaffected (own SQL).
- **Reviewer fix:** stale comment in `main.py` `move_and_post` («write_posts, write_chars, etc.») updated to the strict-mode wording.

#### Automated Check Results
- [x] `py_compile` (crud, main, schemas, houses, 6 test files, in container) — PASS
- [x] `pytest --asyncio-mode=auto` — `test_post_quest_counters.py`, `test_post_quest_objectives.py`, `test_quest_new_objectives.py`, `test_quest_party.py`, `test_quest_rework_core.py`, `test_quest_rework_qa.py`: **385 passed, 3 skipped**; extra `-k 'house or quest_progress_session or post'` over the whole suite: **765 passed**
- [x] `npx tsc --noEmit` — PASS (0 errors)
- [x] `npm run build` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- `http://localhost/location/197`, character 761 (Аэлис); temporary quest with `write_posts`(3), `write_chars`(5000), `write_post_in_location`@197(2), `write_chars_in_location`@1183(5000).
- `post-quest-options`: 3 counters offered with `objective_type`, `min_chars 300`, no intent; the @1183 one not offered.
- UI: chips «— 300 симв. · Написать постов: 0/3», «Символов: 0/5000», «Написать постов: 0/2» with hints; two chips → «минимум 600 симв.», 401/600 counter.
- API: 500 chars with two chips → 400 «…нужно минимум 600 символов (сейчас: 500)»; @1183 objective → 400 «нельзя засчитать в этом посте»; foreign objective id → 400 «Задание недоступно для этого поста».
- Published via UI (925 chars, write_posts + write_chars chips): progress 1/3, 625/5000 (= 925 − 300), `write_post_in_location` 0; two `post_quest_objectives` rows; receipts `rpc:990229:999953/999954`; 📜 badges on the card. Post without chips (372 chars) → progress unchanged.
- 360px iframe: chips wrap, `scrollWidth 341`, no horizontal scroll; progress labels updated (1/3, 625/5000). Console errors: none.
- Cleanup: posts 990229/990230, their versions/gates/quest rows/receipts, the temp quest, character logs removed; passive XP (−13) and `total_posts` (−2) reverted.

### Review stage 3 (player / NPC interactions through gates, task #15) — 2026-12-16
**Result:** PASS (after two reviewer fixes)

#### Scope reviewed
locations-service `crud.py` (new gate types / costs / labels, `validate_character_gate_targets`, `_GATE_TARGET_KIND`), `main.py` (both post paths + edit), `schemas.py` (`QUEST_RP_POST_INTENTS`); battle-service `main.py` (`/npc-attack`, duel consume in `/pvp/invite` and lobby invite, forced-request message, `POST /battles/` → `battles:manage`, `/pvp/attack` removed), `schemas.py`; inventory-service trade check; party-service invite check + `LOCATIONS_SERVICE_URL` (config + both compose files); user-service RBAC test; frontend `gateConstants.ts`, `LocationInteractionContext.ts`, `LocationPage.tsx`, `PlayerActionsMenu.tsx`, `PlayersSection.tsx`, `PostCard.tsx`, `NpcProfileModal.tsx`, `useNpcAttack.ts`, `types/quests.ts`, `ObjectiveParamsEditor.tsx`, `AdminModerationPage.tsx`; all new/updated tests.

#### Findings
- **Order of checks:** every gated route consumes / checks the gate as the LAST step (ownership → location → target → busy/locks → duplicates/levels → gate). Validation errors never spend a gate (unit-tested and confirmed live: duplicate duel → 409, gate kept).
- **Auth:** ownership is checked before the gate on every route (foreign character → 403); the gate is looked up for the *initiator's* character, so a player cannot spend someone else's gate. Self / other-location / NPC-as-player / mob-as-NPC targets are refused at post time (400) and again by the routes (same-location, `is_npc`, `npc_role`).
- **Fail closed:** inventory / party `_has_action_gate` and battle `_consume_action_gate` return False on any error/non-200 → 403. Verified live with locations-service stopped (trade and forced PvP → 403).
- **Removed routes / callers:** no service (autobattle, dungeon, character/caravans, sea, party) or frontend code calls `POST /battles/` or `/battles/pvp/attack` any more; `useNpcAttack` → `/battles/npc-attack`, «Напасть» on players → `/pvp/forced-request`. Admin pages do not create battles directly.
- **Compose:** `LOCATIONS_SERVICE_URL` added to party-service in both `docker-compose.yml` and `docker-compose.prod.yml` (prod overrides the block); config default matches. inventory-service already had the setting. No migrations, no new env secrets.
- **RBAC:** `battles:manage` (migration 0008, Admin + Moderator) — `TestBattlesManagePermission` seeds it explicitly as §10.13 requires.
- **Frontend:** TS only, Tailwind only, no `React.FC`; locked items stay visible with a Russian hint (also as text, not only a tooltip); every API error toasted with the server detail / network / status fallback; menu is a portal (anchored ≥ sm, bottom sheet < sm).
- **BUG (fixed by reviewer) — cheap bypass of the NPC gate:** `/battles/mob-attack` and `/battles/party/mob-attack` accepted ANY NPC, and `combat` gate targets are not validated against mobs at post time. A 200-char «Нападение на мобов» post naming a merchant/guard opened a `pve` battle with that NPC — skipping the 1000-char `npc_attack` gate AND the `pvp_attack` law/reputation hooks (stage 3 made this the cheapest path, since the old ungated `POST /battles/` is closed). Fix: `_validate_location_mob(..., require_mob=True)` on `/mob-attack` and an `npc_role` check in `/party/mob-attack` → 400 «Это не моб — на НПС нападают через пост с действием «Нападение на НПС»». The internal dialogue-battle route keeps the old behaviour (a dialogue may start a fight with the NPC itself). Local data: all 96 active mobs have `npc_role='mob'`, the spawner always sets it. Tests: `TestMobRoutesRefuseRegularNpcs` (4 cases) + fakes in `test_caravan_raid_battle.py` / `test_internal_headers.py` return the new column.
- **BUG (fixed by reviewer) — double spend under concurrency:** `crud.consume_action_gate` did SELECT then ORM UPDATE without a lock, so two simultaneous consumes (double click, two tabs) could both read the same open gate and both return `consumed: true` (two NPC battles / two forced requests from one post). Fix: the SELECT now uses `FOR UPDATE` — the second request waits for the first commit and then no longer sees the gate. (SQLite tests ignore the clause; verified by the full suite.)
- **Notes (non-blocking):** (1) the lobby invite spends a `duel` gate for allies (team 0) as well — Q4 default, owner may want allies free; (2) two duel gates on the same target + two parallel invites can still create two pending invitations (pre-existing duplicate-check race, harmless); (3) `combat` gate targets are still not checked to be mobs at post time — harmless now, the battle side refuses; (4) the trade / party gate expiry on leaving the location is the existing type-agnostic `expire_action_gates` (code-checked, not re-run live to avoid moving characters).

#### Automated Check Results
- [x] `py_compile` — battle main/schemas, locations crud/main/schemas, inventory main, party main/config — PASS
- [x] battle-service `pytest --asyncio-mode=auto` — **2472 passed, 10 skipped** (after fixes)
- [x] inventory-service `pytest` — **2750 passed, 1 skipped**
- [x] party-service `pytest` — **87 passed**
- [x] user-service `pytest` — **838 passed, 5 skipped**
- [x] locations-service full `pytest --asyncio-mode=auto` — **5589 passed, 9 skipped** (24 min, includes the `FOR UPDATE` change)
- [x] `npx tsc --noEmit` — PASS (0 errors); `npm run build` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- localhost, user 4, character 763 (Ашари, лок. 197, лидер отряда 9402), targets: player 27 (Эргез), merchant NPC 33 (Петя), character 762 temporarily moved to 197 as a squad-free invitee; NPC 33 HP temporarily restored; plain-role user 6 token for the permission check.
- Without gates: trade 403, duel 403, lobby invite 403, squad invite 403, NPC attack 403, forced PvP 403 — all with the new Russian texts; `/battles/pvp/attack` → 404; `POST /battles/` as role `user` → 403 «Недостаточно прав»; `/npc-attack` on a mob → 400, with a foreign character → 403.
- Post validation: self → 400 «Нельзя выбрать себя», player elsewhere → 400, `npc_attack` on a mob → 400, `trade` on an NPC → 400; 1500 chars for npc_attack 1000 + duel 500 accepted; 900 chars for 400+400+500 → 400 «…минимум 1300…».
- UI (1568px): menu on Эргез — trade/attack greyed with hints («…(400 симв.)», «…(1000 симв.)»), duel enabled; duel sent from the modal → toast, reopened menu shows duel locked (gate consumed). NPC «Напасть» red with the gate → battle 426 `pvp_attack` created, `npc_attack` gate consumed; after that the button is muted, `aria-disabled`, tap → toast «Нужен пост «Нападение на НПС»…», no request.
- With trade/party gates: trade proposed → cancelled → proposed again (gate stays open), trade to another player → 403; squad invite → 200; lobby invite → 200 and its duel gate consumed; trade / party_invite gates still open afterwards.
- Fail-closed: locations-service stopped → trade with an open gate 403, forced PvP 403; service restarted, gateway reloaded.
- 360px iframe: bottom sheet `left 8, width 327` within 343px viewport, `scrollWidth 343` (no horizontal scroll), hints wrap. Console errors: none.
- Cleanup: posts 990234/990235 with gates 240–244, character logs, passive XP (−32) and `total_posts` (−2); trades 51/52, invitation 9, lobby 5, squad invite row 17, battle 426 (+ Mongo snapshot), notifications 1382–1388 removed; 762 back to 1183, NPC 33 HP back to 0, current character back to 761.

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-16 01:50 — Architect: начал анализ кода гейтов, постов, квестового движка, battle/inventory/party-service
[LOG] 2026-12-16 02:20 — Architect: анализ завершён — затронуто 5 сервисов (locations, battle, inventory, party, frontend); найдены два незакрытых пути создания боя (POST /battles/ и /battles/pvp/attack)
[LOG] 2026-12-16 02:30 — Architect: спроектировано 15 задач в 3 этапа, 1 миграция (079_post_quest_objectives), 2 новых эндпоинта (post-quest-options, npc-attack); 8 вопросов к пользователю с рекомендациями; статус IN_PROGRESS
[LOG] 2026-12-16 01:40 — Backend Dev: начал задачи #1–#4 этапа 1; по вопросам В1–В8 владелец не высказался — взяты рекомендованные решения (В1: выбор заданий только при публикации; В2: одобрение ретро-гейтов не шлёт события заданий; В3: move_and_post — задания локации назначения)
[LOG] 2026-12-16 02:25 — Backend Dev: задачи #1–#4 завершены — миграция 079_post_quest_objectives (применена локально, downgrade/upgrade чистые), модель PostQuestObjective, GET /locations/{id}/post-quest-options, quest_objective_ids в POST /posts/ и move_and_post, строгий режим движка (rp_post только по выбранным целям, ключ rpq:{post}:{objective}), quest_marks в PostResponse/ClientPost; изменено 5 файлов + документация locations-service.md
[LOG] 2026-12-16 02:25 — Backend Dev: задача #6 (тесты) — новый test_post_quest_objectives.py (29 тестов), обновлены тесты головы миграций и rp_post-тесты, полагавшиеся на «любой пост засчитывается»
[LOG] 2026-12-16 02:25 — Backend Dev: живая проверка на локалке (Аэлис, локация 197): пост без гейта для цели с действием → 400, бюджет 500+500 → 400 при 899 символах, чужой id → 400, валидный пост с [990032, 990032] → одна строка, одна квитанция rpq, прогресс 1/1, quest_marks в ленте; move_and_post со старым телом → 200
[LOG] 2026-12-16 02:25 — Backend Dev: отклонение от контракта — нет; добавлено: детали ошибки бюджета без заданий остаются прежними («Для выбранных действий нужно минимум…»), с заданиями — «Для выбранных действий и заданий…»; ошибка «нужно действие» уточняет цель: « с целью «Имя»» (или « с нужной целью», если имя не найдено)
[LOG] 2026-12-16 03:10 — Frontend Dev: задача #5 — раздел «Задания» в редакторе поста (плашки, сумма минимумов requiredSymbolsForPost, автовыбор цели действия, неактивные плашки с подсказкой, quest_objective_ids в move_and_post, ошибки загрузки видны)
[LOG] 2026-12-16 03:15 — Frontend Dev: tsc --noEmit и npm run build в контейнере прошли
[LOG] 2026-12-16 03:25 — Frontend Dev: живая проверка на localhost (персонаж 761, лок. 197, тестовые задания): плашки 1000+300+волк 200 = 1500; продвинулись только отмеченные; пост без плашек — ничего; ставшее недоступным задание — ошибка сервера в тосте, текст остался, плашки обновились; 360px без горизонтальной прокрутки. Тестовые данные удалены
[LOG] 2026-12-16 03:40 — Reviewer: начал проверку этапа 1 (задача #7)
[LOG] 2026-12-16 04:20 — Reviewer: py_compile, tsc, build, docker compose config — OK; целевые тесты 716 passed, полный прогон locations-service 5494 passed / 9 skipped
[LOG] 2026-12-16 04:20 — Reviewer: живая проверка (Аэлис, лок. 197): сумма минимумов 2000/1800, автовыбор «Петя», без действия публикация блокируется; пост с одной плашкой продвинул только её, пост без плашек — ничего; ошибки сервера на русском; 360px и консоль чистые; тестовые данные удалены
[LOG] 2026-12-16 04:20 — Reviewer: мелкая правка — тост бюджета в редакторе говорит «и заданий» только при выбранных плашках (как сервер)
[LOG] 2026-12-16 04:20 — Reviewer: проверка этапа 1 завершена, результат PASS
[LOG] 2026-12-16 05:00 — Frontend Dev: начал задачу #8 (этап 2 — компактный выбор действий)
[LOG] 2026-12-16 05:40 — Frontend Dev: задача #8 — новый общий PostActionsPicker (свёрнутая строка «Действия в посту: … · минимум N симв.» с удаляемыми плашками, «+ Добавить действие», раздел «Задания» первым, аккордеон по типам, поиск при >8 целях, «Готово»/клик снаружи); хелперы плашек заданий вынесены в questChips.ts; подключён в PostCreateForm (сетка и отдельный раздел заданий убраны) и PostEditModal (объявленные гейты, заявки и задания — только чтение, новые гейты — в модерацию); значки 📜 заданий на карточке поста из quest_marks; тело запросов не изменилось
[LOG] 2026-12-16 05:45 — Frontend Dev: tsc --noEmit и npm run build в контейнере прошли
[LOG] 2026-12-16 06:10 — Frontend Dev: живая проверка на localhost (Аэлис 761, лок. 197, 3 временных задания): по умолчанию свёрнуто «нет · минимум 300»; плашки и сумма 1000+300+Петя 500 = 1800, автовыбор Пети; снятие Пети крестиком → клиентская ошибка «отметьте действие…»; пост опубликован — продвинулись только выбранные задания, создан гейт; значки 📜 на карточке; окно правки — задания/гейты с замком, новый гейт ушёл заявкой (⏳ на рассмотрении); поиск проверен при временно сниженном пороге (на локации нет типа с >8 целями); 360px без горизонтальной прокрутки, кнопки ≥32px; ошибок в консоли нет. Тестовые данные удалены
[LOG] 2026-12-16 06:20 — Reviewer: начал проверку этапа 2 (задача #9)
[LOG] 2026-12-16 06:50 — Reviewer: найдена ошибка — закрытие панели по mousedown сдвигало вёрстку и «Опубликовать»/«Сохранить» при открытой панели не срабатывали; исправлено (закрытие по click, удалённые плашки не считаются кликом снаружи), перепроверено вживую
[LOG] 2026-12-16 07:10 — Reviewer: tsc, build, docker compose config — OK (до и после правки); живая проверка: свёрнуто по умолчанию, сумма 1800/1200, автовыбор Пети, пост с заданием и гейтом продвинул только выбранное, значки 📜, окно правки с замками и заявкой, пост с перемещением, режим НПС, поиск (порог временно 3, возвращён 8), 360px, консоль чистая; тестовые данные удалены
[LOG] 2026-12-16 07:10 — Reviewer: проверка этапа 2 завершена, результат PASS
[LOG] 2026-12-16 09:00 — Full-stack Dev: этап 1b — счётчики заданий (write_posts / write_post_in_location / write_chars / write_chars_in_location) теперь тоже только через плашки: без плашки пост их не двигает; плашка счётчика +300 к минимуму; символы делятся поровну между отмеченными «символьными» заданиями; ключ повтора rpc:{пост}:{цель}
[LOG] 2026-12-16 09:00 — Full-stack Dev: посты в домах больше не двигают write_posts/write_chars (плашек там нет); подсказки редактора квестов в админке обновлены
[LOG] 2026-12-16 09:00 — Full-stack Dev: тесты — новый test_post_quest_counters.py, старые тесты счётчиков переведены на выбранные цели; tsc и build прошли; живая проверка на localhost (Аэлис 761, лок. 197): плашки «Написать постов: 0/5», «Символов: 0/5000», минимум 600 за две плашки; пост 1000 симв. дал +1 и 700 символов только отмеченным, пост без плашек — ничего, 499 симв. с двумя плашками — 400; тестовые данные удалены
[LOG] 2026-12-16 09:20 — Reviewer: начал проверку этапа 1b (счётчики через плашки)
[LOG] 2026-12-16 10:10 — Reviewer: py_compile, tsc, build — OK; тесты заданий 385 passed / 3 skipped, дополнительно посты/дома/сессия прогресса 765 passed
[LOG] 2026-12-16 10:10 — Reviewer: живая проверка (Аэлис 761, лок. 197, временное задание): плашки с прогрессом, минимум 600 за две плашки, 500 симв. → 400; пост 925 симв. дал +1 посту и 625 символов только отмеченным, пост без плашек — ничего; чужая цель и цель другой локации — 400; 360px без прокрутки, консоль чистая; тестовые данные, логи и опыт откачены
[LOG] 2026-12-16 10:10 — Reviewer: мелкая правка — устаревший комментарий в move_and_post; посты в домах без счётчиков — решение владельца, не дефект
[LOG] 2026-12-16 10:10 — Reviewer: проверка этапа 1b завершена, результат PASS
[LOG] 2026-12-16 11:00 — Full-stack Dev: начал этап 3 (задачи #10–#14); цены от владельца: обмен 400, вызов 500, нападение 1000, нападение на НПС 1000, приглашение в отряд 400
[LOG] 2026-12-16 13:30 — Full-stack Dev: бэкенд — новые гейты trade/duel/party_invite/npc_attack (цели — игроки/НПС на локации поста, себя нельзя); обмен (inventory), вызов и приглашение в лобби (battle), приглашение в отряд (party-service) требуют гейт; вызов, нападение и нападение на НПС сжигают гейт; POST /battles/ только с правом battles:manage; /battles/pvp/attack удалён, вместо него POST /battles/npc-attack
[LOG] 2026-12-16 15:00 — Full-stack Dev: фронтенд — меню игрока учитывает гейты (недоступные пункты с подсказкой на русском), «Пригласить в отряд» для лидера со свободным местом, меню рендерится поверх страницы (на телефоне — шторка снизу); кнопки нападения на НПС неактивны без гейта; новые типы в редакторе поста и в редакторе заданий
[LOG] 2026-12-16 16:30 — Full-stack Dev: тесты — новые test_gated_interactions (battle), test_trade_gate (inventory), test_invite_gate (party), test_gates_player_types (locations), тест права battles:manage (user); старые тесты обновлены; battle 2468 passed, inventory 2750 passed, party 87 passed, user 838 passed, полный прогон locations 5589 passed / 9 skipped; py_compile, tsc, build — OK
[LOG] 2026-12-16 17:00 — Full-stack Dev: живая проверка на localhost (Аэлис 761, лок. 197): без гейта пункты меню неактивны; пост с гейтом обмена → обмен открыт и остаётся; вызов прошёл, второй — 403; нападение на НПС с гейтом создало бой, гейт сгорел; приглашение в отряд 403 без гейта и успешно с гейтом; 360px, консоль чистая; тестовые данные удалены
[LOG] 2026-12-16 08:40 — Reviewer: начал проверку этапа 3 (задача #15)
[LOG] 2026-12-16 08:50 — Reviewer: найдена дыра — /battles/mob-attack и групповая атака принимали любого НПС, а цели «Нападения на мобов» при посте не проверяются: пост на 200 символов открывал бой с торговцем/стражником в обход гейта на 1000 и без закона; исправлено (эти маршруты — только мобы), добавлены тесты
[LOG] 2026-12-16 08:50 — Reviewer: найдена гонка — гейт мог списаться дважды при двух одновременных запросах; исправлено (строка гейта блокируется на время списания)
[LOG] 2026-12-16 09:05 — Reviewer: py_compile, tsc, build — OK; battle 2472 passed, inventory 2750 passed, party 87 passed, user 838 passed, полный прогон locations 5589 passed / 9 skipped
[LOG] 2026-12-16 09:05 — Reviewer: живая проверка (Ашари 763, лок. 197): без гейтов всё 403 с русскими текстами; цели себя/чужой локации/моба — 400; вызов сжёг гейт, повтор заблокирован; нападение на НПС создало бой pvp_attack; обмен дважды по одному гейту; приглашения в отряд и в лобби проходят с гейтом; при выключенном locations-service — 403; 360px и консоль чистые; тестовые данные, опыт, логи, бой и уведомления удалены
[LOG] 2026-12-16 09:40 — Reviewer: проверка этапа 3 завершена, результат PASS (после двух правок ревьюера)
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

_(empty)_
