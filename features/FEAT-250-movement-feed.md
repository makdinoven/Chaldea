# FEAT-250: Лента «Кто приходил и уходил»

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
Сейчас быстрый переход создаёт в хронике локации системный пост `<em>*Имя прибывает в локацию*</em>` (`locations-service/app/main.py`, `quick_move`). Владельцу и админам это не нравится: служебная отметка выглядит как реплика в хронике. Делаем отдельную компактную ленту перемещений между полем ввода поста и хроникой.

### Бизнес-правила
- Лента стоит на странице локации **между полем ввода поста и хроникой постов**.
- В ленту пишутся **все** перемещения: быстрый переход и обычный переход с постом. Пишутся и приход (в новой локации), и уход (в старой).
- Пост от обычного перехода с постом остаётся в хронике как раньше. Быстрый переход **больше не создаёт пост**.
- Тексты **сухие**, несколько шаблонов, без особых деталей. Примеры владельца: «Шрам пришёл со стороны Холма Эха», «Со стороны Холма Эха показался силуэт — это был Шрам», «С Холма Эха пришёл Шрам». Для ухода аналогично: «Шрам ушёл в сторону Порта». Род — по полу персонажа. Вариант выбирается детерминированно, чтобы не мигал.
- Своей фразы при переходе **нет** (решение владельца).
- Запись: мини-аватарка, имя (ссылка на профиль), откуда/куда (ссылка на локацию), время.
- Видно последние 5, «ещё» раскрывает больше; ленту можно свернуть. Записи старше суток не показываются.
- Персонаж в режиме скрытности (FEAT-201) в ленту не попадает.
- Старые посты `*… прибывает в локацию*` убрать из хроник (миграция данных).
- Мобильная версия 360px+.


### Решения владельца 19.12 (после архитектуры)
- Q1–Q5 — по рекомендациям архитектора. Скрытность (Q1) — временно по рекомендации, владелец потом предложит свою идею режима скрытности.
- **Избранные локации:** игроки, добавившие локацию в избранное, получают уведомление, когда на локацию кто-то **пришёл** (замена прежнего «Новый пост» от быстрого перехода). Не уведомлять о себе самом; без дублей с уведомлением о посте при переходе с постом; склеивать частые приходы (окно ~1 мин), чтобы не было спама.

### Edge Cases
- Телепорт, морские переходы, тюрьма (перевод узника), смерть/возрождение, вход в данж — писать ли? → решить в архитектуре по смыслу: всё, что меняет локацию персонажа, если это не скрытность; экзотические — запись «появился/исчез» без направления.
- Переход в соседний край — локация-источник из другого края, ссылка работает.
- Названия локаций хранятся в именительном падеже — шаблоны должны это учитывать (см. вопрос ниже).

### Вопросы к пользователю
- [x] Писать обычный переход с постом → Да.
- [x] Текст → сухие шаблоны, несколько вариантов.
- [x] Своя фраза → Нет.
- [x] Падежи названий локаций (родительный для «со стороны X») → **смешанный подход** (решение владельца 2026-12-19): у локаций новое необязательное поле с родительным падежом, редактируется в админке; агент один раз заполняет его для всех локаций прода (после деплоя, через админ-API); для новых/незаполненных — автосклонение (pymorphy3), а если оно не уверено — шаблон без склонения («со стороны локации «Холм Эха»»). Шаблонам нужен только родительный: «со стороны X» и «в сторону X» — оба родительный, винительный не нужен.

## 2. Analysis Report

Baseline: working tree of 2026-12-19 (HEAD `cd095de`, FEAT-249 stage 2 uncommitted). Line numbers are approximate.

### 2.1 Affected services

| Service | Change | Files |
|---|---|---|
| locations-service | new table + migration 087, `Locations.name_genitive`, internal batch write endpoint, public read endpoint, `posts/last-id` gains `last_movement_id`, `quick_move` stops creating a post, text/inflection modules, data cleanup of old auto-posts | `app/models.py`, `app/schemas.py`, `app/main.py`, `app/crud.py` (location details/update), `app/alembic/versions/087_location_movements.py` (new), `app/movement_feed.py` (new), `app/movement_text.py` (new), `app/location_cases.py` (new), `app/requirements.txt`, tests |
| character-service | the existing location-change hook (`location_events.py`) also reports moves (kind + hidden flag) to locations-service after commit; 4 kind tags + 1 hidden tag | `app/location_events.py`, `app/main.py` (`update_location`), `app/crud.py` (`execute_teleport`, `apply_admin_move`), `app/sea_crud.py` (`put_ashore`), `app/law_crud.py` (`check_entry`), `app/tests/conftest.py` |
| frontend | movement strip, last-id poll, quick-move response type, admin field | `LocationPage.tsx`, new `MovementFeed.tsx`, new `api/locationMovements.ts`, new `types/locationMovements.ts`, `api/npcAi.ts` (`fetchLastPostId`), `EditLocationForm.tsx` |

### 2.2 Every write of `characters.current_location_id`

**All writes live in character-service.** No other service writes the column (grep over all services: dungeon-service, battle-service, inventory-service, party-service, user-service only read it; inventory `home_teleport.py` and locations-service call character-service internal routes). character-service already has **one choke point** for "a player changed location": `app/location_events.py` (FEAT-218 R10). It is an ORM `set` listener on `Character.current_location_id`. It skips NPCs/mobs/guards. It records per session the first old and the final new location of every player. Raw-SQL writers call `note_arrivals`. On `after_commit` it hands a batch to a 2-thread pool, which POSTs `visit_location` quest events to locations-service. A rollback drops the batch. FEAT-250 extends this hook; it does not instrument each path.

| # | Path (character-service) | What moves | Through the hook? | FEAT-250 decision |
|---|---|---|---|---|
| 1 | `main.update_location` (`PUT /characters/internal/{id}/update_location`, ~2520). Called by locations-service `move_and_post` and `quick_move` (source `move` / `quick_move`); also prison-subtree moves (FEAT-202) and the port↔deck passage of a docked ship (FEAT-213 §3.6) | player | ORM | **walk**: leave row (old, toward new) + arrive row (new, from old) |
| 2 | `crud.execute_teleport` (~3968, teleport master, `POST /characters/npcs/{npc_id}/teleport`) | player | ORM | **teleport** (exotic: appeared / vanished) |
| 3 | `crud.apply_admin_move` (~4330). Callers: admin move `POST /characters/admin/{id}/move` (`admin_teleport`), home scroll `internal_home_teleport` (`home_teleport`), NPC-dialogue teleport `internal_npc_teleport` (`npc_teleport`), `law_flows.send_to_jail` (`jail`, the patrol/guard arrest path too), `law_flows` flee back (`law_flee`), `faction_territory` eject (`faction_eject`) | player | ORM | exotic; kind from `event_type` (`teleport` / `jail` / `flee` / `eject`) |
| 4 | `sea_crud.put_ashore` (~1092): crew puts a passenger ashore (end of voyage, no pass, shipwreck fallback) | player | ORM | **ashore** (exotic) |
| 5 | `main.internal_knockout` (~4806): dungeon wipe returns the party to `return_location_id` | player | ORM | exotic (default kind `appear`) |
| 6 | `main.approve_character_request` (~540): first placement of a new character (old = NULL) | player | ORM | arrive only, exotic (default) |
| 7 | `caravan_escort_crud.hire` (~528, at a fence), `caravan_escort_crud.move_escorts` (~746, raw SQL + `note_arrivals`), `sea_cargo._move_escorts` (~187), `sea_cargo.sink_hold` (~613) | caravan escorts | ORM / `note_arrivals` | **hidden.** Escorts "ride inside the wagon", and the public profile masks them at the hire location (FEAT-212 3.6). A feed entry would leak what the mask hides. |
| 8 | `patrol_crud` (~272), `sea_pass.place_captain` (~195), `crud.spawn_mob_from_template` (~1920), NPC create (`main` ~3320) | NPC / guard / mob | listener skips `is_npc` | not written |
| 9 | `caravan_pass.step_caravan`, `economy_caravan_crud._make_land`, `sea_cargo.take_owned` / `board` / caravan rows | `econ_caravans` rows, not characters | no | not written |

Not location changes: **dungeon enter/exit** (the character stays on the dungeon's location; `dungeon-service/gameplay.py:991` only checks it), **death in battle** (no move; battle-service never writes the column), **respawn** (only mobs respawn), a `move_and_post` in the same location (`POST_IN_PLACE`), "moved and moved back" within one transaction (the hook reports the net change only).

### 2.3 Stealth (FEAT-201/203)

**There is no "stealth mode" toggle in the code.** FEAT-201 «Скрытность» is a stat (`law_crud.stealth_info`, `shadow_core.effective_stealth`). It lowers the witness, flee, escape and guard-detection chances. FEAT-203 uses it for one roll: a wanted/outlaw character entering a location with a live guard may **slip past** (`law_crud.check_entry` → `EntryResult.slipped`). `check_entry` is called by `update_location`, `execute_teleport` and `put_ashore` (`SOURCE_VOYAGE`). The closest real notion of "moving in stealth" is therefore (a) a slipped entry, and (b) caravan escorts, who are masked. Sneaking aboard (`sea_crud.sneak`, S4) only registers a stowaway pass; the boarding itself is an ordinary passage move. See Open question Q1.

### 2.4 The old auto-post

- Only one form has ever existed: `auto_content = f"<em>*{character_name} прибывает в локацию*</em>"` (`main.quick_move` ~2424). `git log -S "прибывает в локацию"` finds `21bf49e` (introduced) and `90096f3` (a doc mention only). There is no other variant, and gathering never posted one.
- `character_name` comes from the profile at move time. A later rename leaves old posts with the old name, so matching must be by pattern, not by joining to the current name.
- Cascades on deleting a `posts` row: `post_likes` and `post_versions` → CASCADE (FK). `action_gates`, `post_reports`, `post_deletion_requests` and `post_gate_requests` → SET NULL. `post_skill_uses`, `post_quest_objectives`, `post_npc_purposes` and `npc_ai_replies` have no FK, but auto-posts never had rows there (no gates, no chips).
- Counters that read `posts` live:
  - battle-pass `_progress_write_posts` (`battle-pass-service/app/crud.py:344`, `COUNT(*) … created_at >= season_start`). Auto-posts **were** counted as written posts. Live progress of the current season drops for players who quick-moved a lot. Already-completed or claimed tasks stay as they are.
  - locations `_count_unique_locations` (`main.py:195`, `COUNT(DISTINCT location_id) FROM posts`) feeds `locations_visited` via **set_max**, so stored stats never decrease. From now on, quick-move-only visits no longer raise it.
  - character-service `get_character_post_history`: the auto-posts disappear from the post-history page, which is desired.
- `quick_move` also sends the favourites notification «Новый пост на локации …» (~2494). Without a post this message would be false.

### 2.5 Existing patterns reused

- **Server-rendered, gendered, deterministic text:** `quest_leads_text.py` (FEAT-249): pure module, `{male, female, neutral}` triples, neutral = present tense (no gendered past verb), variant = `zlib.crc32(key) % len(pool)`. FEAT-249 also hit the nominative-only problem and solved it with "nominative-safe positions".
- **Internal routes:** `/locations/internal/…` is closed by nginx (dev + prod `location /locations/internal/`) and also needs `Depends(verify_internal_token)` (`main.py:101`). No nginx change is needed.
- **Live updates:** the location page has **no** location WS/SSE channel. It polls `GET /locations/{id}/posts/last-id` every 20 s (`FEED_POLL_INTERVAL_MS`, `LocationPage.tsx` ~370-410, `api/npcAi.ts fetchLastPostId`). When the id changes it re-reads `client/details`. The personal WS (`useWebSocket`) only carries per-user events. Today a stranger's quick move becomes visible to others *because it creates a post* (the last-id changes and the players list refreshes). Removing the post would lose that, so the poll must also watch movements.
- **Timestamps:** naive UTC everywhere (`utils/serverDate.ts`, containers in UTC). Use `datetime.utcnow()` from Python, not SQL `NOW()`/`INTERVAL` (the tests run on SQLite).
- **Admin location edit:** `PUT /locations/{id}/update` (`locations:update`, `schemas.LocationUpdate`, `crud.update_location` with `exclude_unset`), read by `GET /locations/{id}/details` (`crud.get_location_details` ~1476). Frontend `AdminLocationsPage/EditForms/EditLocationForm.tsx` (TS, Tailwind).
- **Profile link:** characters have no profile page; links go to `/user-profile/{user_id}` (as in chat/messenger). Location link: `/location/{id}`. Relative time: `formatRelativeTime` from `utils/serverDate`.
- **Character fields:** `characters.name`, `avatar`, `sex` (`male` / `female` / `genderless`), `user_id`, `is_npc`.

### 2.6 Alembic

- locations-service head = **`086_quest_leads`**. FEAT-249 stage 2 added no migration. Next free: **`087_location_movements`** (22 chars ≤ 32).
- ⚠ FEAT-249 §3.10 planned `087_quest_lead_hint` for stage 3. Stage 3 must be renumbered to `088_*` with `down_revision = "087_location_movements"` if FEAT-250 lands first.
- Head-pinned test files (all must move to `087_location_movements`):
  1. `tests/test_courier_quests.py:778` (`revisions - downs`)
  2. `tests/test_customs_posts.py:39` (`HEAD_REVISION`)
  3. `tests/test_pirate_havens.py:48` (`HEAD_REVISION`)
  4. `tests/test_quest_fail_party_foundation.py:88` (`revs - downs`)
  5. `tests/test_quest_leads_routes.py:292` (`revisions - downs`). This is a FEAT-249 file. Line 278 checks 086's own revision and stays.
  6. `tests/test_quest_new_objectives.py:936` (asserts the `HEAD_REVISION` string in files 2 and 3)
  7. `tests/test_quest_riddles_qa.py:916` (`get_heads()`)
  8. `tests/test_quest_shadow.py:386` (`revisions - downs`)

### 2.7 pymorphy3 (case fallback)

- Packages: `pymorphy3` (pure Python, ~60 KB), `pymorphy3-dicts-ru` (≈ 8 MB wheel, ≈ 15–20 MB on disk), `dawg2-python` (pure Python). No compiler and no system libs; fine for the slim image. RAM ≈ 15–20 MB per worker once loaded. Load ≈ 0.5 s, so load lazily on first use, not at import. CI installs `requirements.txt`, so the tests get it too. The Backend Dev must confirm the install and the first parse inside the container (some pymorphy forks needed `setuptools`/`pkg_resources`).
- Accuracy: pymorphy3 inflects **words**, not phrases. A head-noun heuristic is needed: inflect leading adjectives and the first nominative noun, and keep the rest verbatim («Холм Эха» → «Холма Эха», «Старый тракт» → «Старого тракта», «Дом у реки» → «Дома у реки»). Invented world names (Хопфенау, Сенкчури, Нидергальд) are not in the dictionary. The guesser declines them by analogy and is often wrong for indeclinables («Хопфенау»). Mitigation: use the result only if every word it changes is dictionary-known (`morph.word_is_known`). Otherwise return «unknown» → case-free slot. Prod gets an agent-checked fill anyway, so the fallback only covers new locations.

### 2.8 Risks

- R1 Overlap with FEAT-249 stage 2 (uncommitted): `docs/services/locations-service.md` (both edit it) and `tests/test_quest_leads_routes.py` (head re-pin). FEAT-250 must start **after** stage 2 is committed and rebase on it. Stage 2 does not touch `main.py`/`schemas.py`/`models.py`, but FEAT-250 does; FEAT-249 stage 3 will too, so sequence them.
- R2 The `quick_move` response contract changes (no post). The only consumer is the frontend `handleQuickMove` (it reads only `law_encounter` / `law_slipped`). Existing locations tests that assert `crud.create_post` in `quick_move` (≈ 10 files: `test_law_locations`, `test_country_prison`, `test_faction_access`, `test_sea_passages`, `test_gathering`, `test_houses`, `test_post_skills`, `test_client_details`, `test_econ_locations_flows`, `test_outgoing_internal_headers_feat170`) need updating.
- R3 Fire-and-forget write: a lost HTTP call means a missing feed row (the same accepted risk as `visit_location`). It never blocks or fails a move.
- R4 The data cleanup cannot be rolled back (deleted posts). This is acceptable pre-beta (owner policy). Battle-pass live progress may drop (§2.4).
- R5 The feed exposes arrivals/departures publicly. The players list and posts already show who is where; escorts and slipped entries are excluded.

## 3. Architecture Decision

### 3.1 Overview

```
character-service (any path that writes characters.current_location_id)
  └─ ORM set-listener / note_arrivals  (location_events.py, existing)
       + tag_move(db, cid, kind=…, hidden=…)   ← 4 kind tags, 1 hidden tag, escort rule in the listener
  └─ after_commit → thread pool
       ├─ POST /locations/quests/internal/auto-progress/batch   (unchanged)
       └─ POST /locations/internal/movements/batch               (NEW, X-Internal-Token)
locations-service
  └─ INSERT location_movements (leave row at old, arrive row at new) + cheap retention delete
  └─ GET /locations/{id}/movements          → rendered rows (server text, deterministic variant)
  └─ GET /locations/{id}/posts/last-id      → + last_movement_id (additive)
frontend LocationPage
  └─ <MovementFeed> between PostCreateForm and the chronicle; poll diff → refetch feed + details
```

Why this write path:
- **One choke point, no per-path instrumentation.** Every current and future move is covered, including paths in sea, law and faction code nobody would remember to touch.
- **Post-commit:** no row for a rolled-back move, and no extra work inside the locked move transaction.
- **The table stays owned by locations-service.** character-service does not write a foreign table; it calls an internal endpoint, like the existing quest batch. Cost per move: one extra small HTTP POST from a background thread, plus one multi-row INSERT.

### 3.2 DB changes (migration `087_location_movements`, locations-service)

```sql
CREATE TABLE location_movements (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  location_id       BIGINT      NOT NULL,      -- where the row is shown
  character_id      INT         NOT NULL,      -- no FK (same as posts.character_id)
  direction         VARCHAR(8)  NOT NULL,      -- 'arrive' | 'leave'   (VARCHAR, not ENUM — MySQL gotcha)
  kind              VARCHAR(16) NOT NULL,      -- 'walk' | 'teleport' | 'jail' | 'flee' | 'eject' | 'ashore' | 'appear'
  other_location_id BIGINT      NULL,          -- walk only: where from / where to; no FK (a deleted location → text falls back)
  created_at        DATETIME    NOT NULL,      -- naive UTC, set by the app
  INDEX ix_lm_location_created (location_id, created_at),   -- created BEFORE the FK (backs it)
  INDEX ix_lm_created (created_at),                          -- retention delete
  CONSTRAINT fk_lm_location FOREIGN KEY (location_id) REFERENCES Locations(id) ON DELETE CASCADE
);
ALTER TABLE Locations ADD COLUMN name_genitive VARCHAR(255) NULL;
```

- The migration is schema-checked and idempotent (house pattern: `_has_table` / `_has_column` / index-before-FK).
- Data step in the same migration: delete the old auto-posts (§3.8).
- Downgrade: drop the table and the column. Deleted posts are not restored (documented in the docstring).
- ORM: `models.LocationMovement`, `Location.name_genitive = Column(String(255), nullable=True)`.
- **Retention:** keep `RETENTION_DAYS = 3` (the feed shows 24 h; the slack covers clock edges and debugging). Each batch write ends with `SELECT id … WHERE created_at < :cut ORDER BY id LIMIT 1000`, then `DELETE … WHERE id IN (…)` (portable MySQL/SQLite; uses `ix_lm_created`; usually 0 rows). There is no cron; the existing `quest_failure.sweep_loop` is not touched.

### 3.3 character-service: reporting moves

`location_events.py` additions (no change to the existing quest behaviour or the `_dispatch` signature):

- `MOVES_TAG_KEY = "feat250_move_tags"` in `session.info`: `{character_id: {"kind": str|None, "hidden": bool}}`.
- `tag_move(db, character_id, *, kind=None, hidden=False)`. It never raises. The last non-None `kind` wins; `hidden` is sticky (OR).
- The listener `_on_location_set`: if the target's `escort_caravan_id` is set at the moment of the write, tag it hidden. This covers `hire` at a fence, `sea_cargo._move_escorts` and `sink_hold`. `note_arrivals(..., hidden=False)` gets a keyword. `caravan_escort_crud.move_escorts` passes `hidden=True`.
- `after_commit`: besides the quest events, build `moves = [{character_id, from_location_id, to_location_id, kind}]` for each pending player where `new != old` and not hidden. Kind = tag or `"appear"`. Hand it to `_dispatch_moves(moves)` (thread pool → `_post_moves` → `POST {LOCATIONS_SERVICE_URL}/locations/internal/movements/batch`, chunks of 500, short timeout, failures logged, never raised). Rollback drops the tags (`_drop_pending` pops `MOVES_TAG_KEY` too).
- `tests/conftest.py`: replace `_dispatch_moves` with a recorder, like `_dispatch` (no HTTP from the suite). Expose it as a fixture for the new tests.

Tag sites (one line each, before the commit):

| Site | Tag |
|---|---|
| `main.update_location` (when `moving`) | `kind="walk"` |
| `crud.execute_teleport` | `kind="teleport"` |
| `crud.apply_admin_move` | `kind = {"jail": "jail", "law_flee": "flee", "faction_eject": "eject"}.get(event_type, "teleport")` (admin / home / npc teleport → `teleport`) |
| `sea_crud.put_ashore` | `kind="ashore"` |
| `law_crud.check_entry`, when the result is `slipped` | `hidden=True` (pending Q1) |

Untagged changes (approve, dungeon-wipe return, anything added later) default to `appear`: a no-direction row, the safe default.

### 3.4 locations-service API

**A) `POST /locations/internal/movements/batch`** (internal; nginx-blocked prefix + `Depends(verify_internal_token)`)

Request:
```json
{"moves": [{"character_id": 12, "from_location_id": 5, "to_location_id": 7, "kind": "walk"}]}
```
- `moves` has 1..500 items. `character_id ≥ 1`. Location ids are optional (`ge=1`). `kind` is a free string ≤ 16; unknown values are stored as `appear`.
- Handler (`movement_feed.record_batch`):
  1. Load the existing location ids among all referenced ones (one `IN` query) and drop missing ones.
  2. For each move with `from != to`:
     - if `from` exists: a `leave` row at `from`, `other = to` if kind is `walk`, else NULL;
     - if `to` exists: an `arrive` row at `to`, `other = from` if kind is `walk`, else NULL.
  3. One multi-row INSERT, then the retention delete, then commit.
- Response `200 {"written": <rows>}`. Errors: 401/503 token, 422 shape. Not idempotent by design: the sender posts once, fire-and-forget.

**B) `GET /locations/{location_id}/movements?limit=30`** (public, like the posts feed; no auth). `limit` is 1..100, default 30.

Query (one round trip):
```sql
SELECT m.id, m.character_id, m.direction, m.kind, m.other_location_id, m.created_at,
       c.name, c.avatar, c.sex, c.user_id, o.name, o.name_genitive
FROM location_movements m
JOIN characters c ON c.id = m.character_id
LEFT JOIN Locations o ON o.id = m.other_location_id
WHERE m.location_id = :loc AND m.created_at >= :cutoff      -- utcnow() - 24 h
ORDER BY m.id DESC LIMIT :limit
```
Response `200`:
```json
{"items": [{
  "id": 981, "character_id": 12, "user_id": 4, "character_name": "Шрам", "character_avatar": "https://…",
  "direction": "arrive", "kind": "walk",
  "other_location_id": 5, "other_location_name": "Холм Эха",
  "created_at": "2026-12-19T10:11:12",
  "parts": [{"type": "character"}, {"type": "text", "text": " пришёл со стороны "},
            {"type": "location", "text": "Холма Эха"}]
}]}
```
- `parts` is the server-rendered sentence. The client renders `character` as the name link and `location` as a link to `other_location_id` with the given (inflected) text. A row whose `other_location_id` points to a missing location renders as exotic.
- An unknown location id returns `200 {"items": []}`, not 404: the feed is decorative and must not error the page. `limit` out of range → 422.
- Schemas (Pydantic v1): `MovementPart`, `MovementItem`, `MovementFeedResponse`, `MovementBatchItem`, `MovementBatchRequest`, `MovementBatchResponse`.

**C) `GET /locations/{id}/posts/last-id`**: add `last_movement_id: Optional[int]` (`SELECT MAX(id) FROM location_movements WHERE location_id = :id`, served by the composite index). This is additive; the old field is unchanged.

**D) `POST /locations/{id}/quick_move`**:
- **No post.** Remove the auto-post block and the favourites «Новый пост» notification. Everything else stays: ownership, locks, battle and gathering checks, cooldown, `no_quick_move`, sea-zone refusal, neighbour check, faction refusal, ×2 stamina, `update_location(source="quick_move")`, party leave, travel cooldown, battle-pass `location_visit`, mob spawn, gate expiry, cumulative stats.
- New `response_model=schemas.QuickMoveResponse`:
  ```json
  {"detail": "Перемещение выполнено", "character_id": 12, "location_id": 7, "law_encounter": null, "law_slipped": null}
  ```
  `law_*` have the same semantics as in `_post_response`.
- `move_and_post` is unchanged; its post stays in the chronicle, and its move is recorded through the hook.

**E) Location admin fields**:
- `LocationUpdate.name_genitive: Optional[str] = Field(None, max_length=255)`. `""` clears to NULL; the value is trimmed.
- `crud.update_location` rule: if `name` changes and `name_genitive` is **not** in the request, clear `name_genitive`. This prevents a stale form; the auto/case-free fallback takes over.
- `LocationCreate` gets the same optional field.
- `get_location_details` and `LocationRead` return `name_genitive` (additive).
- Permission: the existing `locations:update`. No new RBAC permission.

### 3.5 Texts (`movement_text.py`, pure, no DB) and cases (`location_cases.py`)

Rendering happens **on the server at read time**, for these reasons:
- The texts are Russian game content, and the house precedent (`quest_leads_text.py`) does the same.
- The pymorphy fallback is Python-only.
- Wording, variants and admin genitive edits apply retroactively without stored text.
- QA can unit-test it (QA is backend-only).

Variant = `zlib.crc32(f"mv:{id}".encode()) % len(pool)`. It is stable per row and never flickers. Gender: `male` → m, `female` → f, else neutral (present tense, no gendered past).

The location slot `{loc}` always stands after «со стороны» / «в сторону», so **only the genitive is needed** (no accusative). Slot value, in order:
1. `Locations.name_genitive` (admin / agent fill);
2. `location_cases.genitive(name)` (pymorphy3 head-noun heuristic, `lru_cache(4096)`; `None` when any changed word is unknown, or when the name has quotes, digits, Latin letters or hyphens);
3. the case-free slot `локации «{name}»`, which is grammatical because «локации» itself is genitive.

If pymorphy3 cannot be imported, step 2 returns `None` (logged once). The feature then still works with steps 1 and 3.

Pools (m / f / neutral). Developers may add variants, keeping them dry. Each pool needs at least 3 variants.

- **walk / arrive:**
  1. «{name} пришёл / пришла со стороны {loc}» / n «{name} приходит со стороны {loc}»
  2. «Со стороны {loc} показался силуэт — это был / была {name}» / n «Со стороны {loc} показался силуэт: {name}»
  3. «Со стороны {loc} пришёл / пришла {name}» / n «Со стороны {loc} приходит {name}»
  4. «{name} прибыл / прибыла со стороны {loc}» / n «{name} прибывает со стороны {loc}»
- **walk / leave:**
  1. «{name} ушёл / ушла в сторону {loc}» / n «{name} уходит в сторону {loc}»
  2. «{name} отправился / отправилась в сторону {loc}» / n «{name} отправляется в сторону {loc}»
  3. «В сторону {loc} ушёл / ушла {name}» / n «В сторону {loc} уходит {name}»
  4. «{name} двинулся / двинулась в сторону {loc}» / n «{name} движется в сторону {loc}»
- **exotic / arrive** (every kind except walk, or a walk with a missing other location):
  1. «{name} появился / появилась» / n «{name} появляется»
  2. «Откуда-то появился / появилась {name}» / n «Откуда-то появляется {name}»
  3. «Здесь показался / показалась {name}» / n «Здесь показывается {name}»
- **exotic / leave:**
  1. «{name} исчез / исчезла» / n «{name} исчезает»
  2. «{name} пропал / пропала из виду» / n «{name} пропадает из виду»
  3. «{name} покинул / покинула это место» / n «{name} покидает это место»

Owner example «С Холма Эха пришёл Шрам» needs a per-location choice of «с» or «из» («из Порта», «с Холма»), which a genitive field does not give. It is dropped in favour of «со стороны …» (see Q3).

Inflection heuristic (`location_cases.genitive`):
1. Split the name on spaces.
2. Walk the tokens from the left. Inflect each nominative `ADJF`/`PRTF` to `gent` (keep number/gender). Inflect the first nominative `NOUN` to `gent`, then stop.
3. Copy the remaining tokens verbatim.
4. Keep capitalization per token.
5. Return `None` if any token that needed a change is unknown to the dictionary, if no nominative noun is found, or if the input has quotes, digits, Latin letters or hyphens.

### 3.6 Frontend

- `types/locationMovements.ts` and `api/locationMovements.ts`: `fetchLocationMovements(locationId, limit = 30)`.
- `api/npcAi.ts`: add `fetchLocationLastIds(locationId) → {lastPostId, lastMovementId}`. Keep `fetchLastPostId` as a thin wrapper so nothing else changes.
- `components/pages/LocationPage/MovementFeed.tsx` (new; no `React.FC`; Tailwind + design-system classes). Props: `{ locationId: number; refreshKey: number }`.
  - Fetch on mount and whenever `refreshKey` changes.
  - Render nothing while the list is empty. On error: a one-line «Не удалось загрузить перемещения» with a «Повторить» `site-link`, plus one toast per streak.
  - Header row: small muted «Перемещения» label with a count, and a collapse toggle (chevron, ≥ 36 px touch target). The collapsed state is saved in `localStorage` (`chaldea:movementFeedCollapsed`).
  - Show the first 5 rows. «ещё» reveals 10 more each time, up to everything loaded (≤ 30). «свернуть» goes back to 5.
  - Row: 24 px round avatar (`gold-outline`, placeholder icon when null); the sentence from `parts`, with the name as `Link` to `/user-profile/{user_id}` (plain text when `user_id` is null) and the location as `Link` to `/location/{other_location_id}`; `formatRelativeTime(created_at)` muted on the right.
  - Mobile: the text wraps (`break-words`, `min-w-0`), the time drops under the text below `sm:`, and nothing overflows at 360 px.
  - Style: transparent / airy (no heavy background), `text-white/70 text-xs sm:text-sm`, `gold-text` for the name link.
- `LocationPage.tsx`:
  - Render `<MovementFeed>` after the composer block and the «обдумывает ответ…» lines, before the posts list. It is visible to every viewer, here or not.
  - Keep `movementRefreshKey` state. The 20 s poll now calls `fetchLocationLastIds`: on a `lastMovementId` change, bump the key **and** `fetchLocationData()` (the players list must refresh, since quick moves no longer create posts).
  - After the own `quick_move` / `move_and_post` succeeds, bump the key once immediately and once after ~1.5 s, because the hook writes asynchronously.
  - `handleQuickMove`: retype the response as `QuickMoveResponse` (`law_encounter`, `law_slipped`).
- `EditLocationForm.tsx`: a text input «Название в родительном падеже (откуда? — «со стороны …»)» with a field hint showing the auto preview. The preview may simply say «пусто — склоняется автоматически». The field goes in the form state, load and save. Tailwind, mobile.

### 3.7 Security

- Internal batch: nginx 403 on `/locations/internal/` (dev + prod already) plus `X-Internal-Token` (401/503). Pydantic bounds: ≤ 500 items; ids ≥ 1; kind ≤ 16 and whitelisted at render.
- Public feed: read-only, parameterised SQL, `limit` bounded at 100, 24 h window. It exposes only the name, avatar, user id (already public in posts) and adjacent locations. Escorts and slipped entries are never written. The general nginx rate limits apply.
- Admin field: `locations:update`, `max_length=255`, trimmed. It is rendered as React text (no `dangerouslySetInnerHTML`).
- `quick_move` keeps every existing check. The removed post removes one way to inject HTML (the character name went into post HTML unescaped).

### 3.8 Data migration: old auto-posts

In `087_location_movements.upgrade()`, after the DDL:
- Select ids with `content LIKE '<em>*% прибывает в локацию*</em>'`, anchored at both ends, the exact historical shape.
- Delete them in chunks of 1000 via `id IN (…)` (portable; `post_likes`/`post_versions` cascade, and the FK set-nulls behave as listed in §2.4). Log the count.
- An edited auto-post no longer matches and survives, which is acceptable.

Not restorable; the downgrade leaves posts alone. Run order on prod: the migration runs at container start (auto-migration).

### 3.9 Cross-service / compatibility check

- `update_location` response: unchanged.
- The quest batch: unchanged.
- `posts/last-id`: additive.
- `LocationRead` / details: additive.
- `quick_move`: response changed. The only consumer is the frontend, updated in the same PR.
- The new internal route is called only by character-service.
- The `LOCATIONS_SERVICE_URL` setting already exists in character-service. No new env vars and no nginx changes.

### 3.10 Open questions (for PM → owner), with recommendations

- **Q1. "Скрытность" in the brief.** There is no stealth-mode toggle; stealth is a stat. *Recommendation:* hide (a) moves of caravan escorts, which are already masked publicly, and (b) arrivals where the character **slipped past the guards** (FEAT-203). In case (b) the leave row from the old location is hidden too (the whole move is not written). If the owner meant a future "sneak" toggle, `tag_move(hidden=True)` is the one-line hook for it.
- **Q2. Exotic moves.** *Recommendation:* teleports (master, scroll, NPC, admin), jail transfer, flee, faction eject, put ashore, dungeon-wipe return and a new character's first placement → «появился/исчез» without direction. Not written: NPC/guard/mob moves, caravan escorts, dungeon enter/exit and death (these do not change the location).
- **Q3. «С Холма Эха пришёл Шрам».** It needs a per-location «с/из» preposition. *Recommendation:* drop this form and use only «со стороны …» / «в сторону …». A later field `name_from` («с Холма Эха» / «из Порта») could add it back.
- **Q4. Side effects of the cleanup.** Battle-pass "написать посты" progress for the current season may drop for players who quick-moved a lot. Quick-move-only visits stop counting toward «посещено локаций». *Recommendation:* accept (pre-beta).
- **Q5. Favourites notification on quick move** («Новый пост на локации…»). *Recommendation:* remove it, since there is no post. Arrival notifications for favourites would be a separate feature.

## 4. Tasks

**No task may commit or push** (the user commits at the end). FEAT-250 starts **after FEAT-249 stage 2 is committed**. Tasks 1–3 touch locations-service `main.py`, `schemas.py`, `models.py`, docs and the head-pinned tests.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 | Migration `087_location_movements`: table + indexes (index before FK) + `Locations.name_genitive`, idempotent schema-checked upgrade, data step deleting the old auto-posts (§3.8), downgrade drops table/column. ORM `LocationMovement`, `Location.name_genitive`. Re-pin the head in the 8 files of §2.6. | Backend Developer | DONE | `app/alembic/versions/087_location_movements.py` (new), `app/models.py`, the 8 test files of §2.6 | — | revision ≤ 32 chars, single head; `alembic upgrade head` twice in the dev container is clean; auto-posts gone, other posts intact; `py_compile` OK |
| 2 | Texts + cases: `movement_text.py` (pools §3.5, m/f/neutral, crc32 variant, `parts` builder, exotic fallback) and `location_cases.py` (genitive heuristic, lazy pymorphy3, lru_cache, `None` when unsure, import failure tolerated). Add `pymorphy3` + `pymorphy3-dicts-ru` to `requirements.txt`; verify install + first parse in the rebuilt container. | Backend Developer | DONE | `app/movement_text.py` (new), `app/location_cases.py` (new), `app/requirements.txt` | — | pure modules; «Холм Эха»→«Холма Эха», «Порт»→«Порта», unknown name → `None` → «локации «X»»; `py_compile` OK |
| 3 | locations-service endpoints: `movement_feed.py` (`record_batch` + retention, `read_feed`); `POST /locations/internal/movements/batch`; `GET /locations/{id}/movements`; `last_movement_id` in `posts/last-id`; `quick_move` without post and favourites notice, `QuickMoveResponse`; `name_genitive` in `LocationUpdate`/`LocationCreate`/`LocationRead`/details + the «rename clears genitive» rule. Update `docs/services/locations-service.md`. | Backend Developer | DONE | `app/movement_feed.py` (new), `app/main.py`, `app/schemas.py`, `app/crud.py`, `docs/services/locations-service.md` | 1, 2 | contracts exactly as §3.4; quick_move keeps cost/cooldown/stamina/locks; `py_compile` OK; curl in dev returns rendered rows |
| 4 | character-service hook: `tag_move`, escort → hidden in the listener, `note_arrivals(hidden=)`, `_dispatch_moves`/`_post_moves` after commit, drop on rollback; tags in `update_location` (walk), `execute_teleport` (teleport), `apply_admin_move` (by event_type), `put_ashore` (ashore), `law_crud.check_entry` slipped → hidden; `move_escorts` passes `hidden=True`; conftest recorder for `_dispatch_moves`. Update `docs/services/character-service.md` (location_events section). | Backend Developer | DONE | `app/location_events.py`, `app/main.py`, `app/crud.py`, `app/sea_crud.py`, `app/law_crud.py`, `app/caravan_escort_crud.py`, `app/tests/conftest.py`, `docs/services/character-service.md` | 3 (contract) | a move never fails or slows because of the hook; existing `test_quest_location_events.py` green; `py_compile` OK |
| 5 | Frontend strip: types + api, `fetchLocationLastIds`, `MovementFeed.tsx` (§3.6), `LocationPage.tsx` wiring (placement, poll → feed + details refresh, own-move refresh ×2), `handleQuickMove` retyped. | Frontend Developer | DONE | `src/types/locationMovements.ts` (new), `src/api/locationMovements.ts` (new), `src/api/npcAi.ts`, `src/components/pages/LocationPage/MovementFeed.tsx` (new), `src/components/pages/LocationPage/LocationPage.tsx` | 3 | `npx tsc --noEmit` + `npm run build` pass (in Docker); 360 px no overflow; 5 / ещё / свернуть works; errors shown in Russian; no `React.FC` |
| 6 | Frontend admin field «Название в родительном падеже» in `EditLocationForm.tsx` (load/save/clear, hint). | Frontend Developer | DONE | `src/components/AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx` | 3 | tsc + build pass; save → `GET /locations/{id}/details` returns the value; mobile OK |
| 7 | QA locations-service: **migration** (revision, index-before-FK, idempotent, auto-post cleanup deletes exactly the anchored pattern, likes cascade, a normal post with the phrase inside survives); **batch** (401 without/with wrong token, 422 >500 / bad ids, leave+arrive rows, walk keeps other id, exotic has NULL other, missing location dropped, from==to → nothing, unknown kind → appear, retention deletes > 3 days only); **feed** (24 h window, order, limit bounds 422, unknown location → empty, parts rendered: male/female/genderless, genitive override > pymorphy > «локации «X»», deleted other location → exotic, deterministic variant per id, SQL-injection string in query → 422); **last-id** (`last_movement_id`); **quick_move** (no post created, no favourites notice, cost ×2 / cooldown / stamina / law fields unchanged, response shape); **admin field** (set / clear / rename clears / max length); `location_cases` + `movement_text` unit tests. Update the existing quick_move tests listed in §2.8 R2. | QA Test | DONE | `app/tests/test_location_movements.py` (new), `app/tests/test_movement_text.py` (new), existing quick_move tests | 1, 2, 3 | all new + full locations suite green; each test < 30 s (CI limit) |
| 8 | QA character-service: hook reports walk with from/to; teleport/admin/jail/flee/eject/ashore kinds; untagged → appear; escort move (ORM and raw `move_escorts`) not reported; slipped entry not reported; NPC not reported; rollback → nothing; move-and-back → nothing; quest `visit_location` events unchanged; dispatcher failure never breaks the move. | QA Test | DONE | `app/tests/test_location_movement_events.py` (new) | 4 | new + full character suite green |
| 9 | Review: code vs §3, cross-service contracts, security checklist; run `py_compile`, both pytest suites, `tsc`, `build`; live: quick move A→B shows «… ушёл в сторону B» on A and «… со стороны A» on B with no post in the chronicle; move_and_post keeps its post and adds feed rows; teleport → «появился»; 5 / ещё / свернуть at 360 px; another browser sees the arrival within one poll; zero console errors. | Reviewer | DONE | — | 1–8 | PASS only with automated checks + live verification in §5 |
| 10 | **Post-deploy content step** (after prod deploy and owner go-ahead): an agent reads all prod locations (`GET /locations/…` lists), writes the genitive of every name by hand (agent judgement, not pymorphy), shows the list to the owner for a quick check, then sets `name_genitive` via `PUT /locations/{id}/update` with an admin token (only that field in the body). Log the count; leave unknown or ambiguous ones empty (they fall back). | Backend Developer (content) | TODO | — (prod data via admin API) | 9 + deploy | every prod location has `name_genitive` or is consciously left empty; spot-check 10 feeds on prod |

## 5. Review Log

### Review #1 — 2026-12-19
**Result:** PASS (after small reviewer fixes, listed below)

#### Checked
- **Hook (character-service):** every write of `current_location_id` goes through the ORM listener or `note_arrivals` (grep: the only raw-SQL writer is `caravan_escort_crud.move_escorts`, tagged hidden). Net change per commit → no double rows; rollback drops tags. NPC/mob/guard skipped by the listener; escorts hidden by the listener (`escort_caravan_id` is set before the location in `hire`; `sea_cargo._move_escorts` keeps it set) and by `move_escorts`. `FEED_HIDDEN_REASONS` is the single policy point. Delivery is a thread-pool POST after commit, exceptions logged only → a move never fails because of the feed. `announced` = `source == "move"` (move-and-post), matching the «Новый пост» notice there.
- **Internal endpoint:** `/locations/internal/movements/batch` sits under `location /locations/internal/ { return 403; }` in both `nginx.conf` and `nginx.prod.conf`, plus `Depends(verify_internal_token)`; Pydantic bounds (1..500, ids ≥ 1, kind ≤ 16).
- **quick_move:** no post, no «Новый пост» notice; all checks/costs kept; `QuickMoveResponse`. The only consumer is `LocationPage.handleQuickMove` (reads `law_encounter`/`law_slipped`). `posts/last-id` + `last_movement_id` additive; the poll refreshes the strip and details on a movement change.
- **Migration 087:** revision id 22 chars, single head, head re-pinned in the 8 test files; table/indexes/FK checked on dev MySQL (`SHOW CREATE TABLE`); post FKs: `post_likes`/`post_versions` CASCADE, `action_gates`/`post_reports`/`post_deletion_requests`/`post_gate_requests` SET NULL.
- **Feed query:** `(location_id, created_at)` index + 24 h window + LIMIT ≤ 100; retention 3 days, deleted by 1000 per batch write via `ix_lm_created`. `MAX(id)` per location scans only that location's ≤ 3 days of rows — fine.
- **pymorphy3:** pinned (`2.0.6` + dicts `2.4.417150.4580142`), lazy load under a lock, import failure → `None` → case-free slot. Measured in the container: first load 0.13 s, +21 MB RSS; one uvicorn worker. Build-time cost: one ~8 MB pure-Python wheel, no compiler — negligible next to the parallel prod builds. Quality on dev DB (2287 names, = prod dump): 1840 inflected; 85 spot-checked, 0 wrong («Рвы Кейли» → «Рвов Кейли», «Старая крепость Юкимура» → «Старой крепости Юкимура», «Белокаменные Врата» → «Белокаменных Врат», «Контора ТРЕСТа» → «Конторы ТРЕСТа»); hyphens/quotes/unknown words → None as designed.
- **Favourites notice:** own characters excluded per subscriber; `announced` arrivals skipped (no duplicate with «Новый пост»); `appear` not notified; 60 s windows per location; plurals «1/2/5/21 персонаж(а/ей)», verb agrees; male/female/neutral («прибыл персонаж»). Category `world` via `publish_notification_sync` → notification-service mute preferences apply as before.
- **Security:** the public feed exposes only what the public players list (`/characters/by_location`, no faction filter, escorts and NPCs excluded) and the posts already expose; hidden moves are never written. Parts are rendered as React text (no HTML).
- **Frontend:** TS, Tailwind only, no `React.FC`, design-system classes (`gold-text`, `site-link`), errors in Russian (inline line + toast). `EditLocationForm.tsx` was already TS/Tailwind (no SCSS import) — no migration needed; the field loads from `/details` and the update response, so saving another field does not wipe the genitive.
- **Texts:** dry, gendered, neutral = present tense; no «монеты», no «Chaldea/Халдея».

#### Reviewer fixes
| # | File | Fix |
|---|------|-----|
| 1 | `alembic/versions/087_location_movements.py` | The cleanup used only `LIKE '<em>*% прибывает в локацию*</em>'`: `%` can span markup and MySQL LIKE is case-insensitive, so a real post starting with `<em>*…` and ending with `…прибывает в локацию*</em>` would be deleted. Now each LIKE candidate is re-checked with `fullmatch(r'<em>\*[^<>*\r\n]{1,255} прибывает в локацию\*</em>')`. Test extended with a spanning post and an upper-case one (both survive). |
| 2 | `MovementFeed.tsx` | A slow answer for the previous location could overwrite the new one: request sequence guard; rows are cleared on location change. |
| 3 | `LocationPage.tsx` | The first poll only set the baseline, so a move between the strip's own load and the first poll was missed until the next one: the first poll now refreshes the strip when the location has rows. |

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS (in the `frontend` container)
- [x] `npm run build` — PASS
- [x] `py_compile` — PASS (all modified/new .py of both services)
- [x] `pytest` character-service (`--asyncio-mode=auto`) — PASS, 11718 passed / 2 skipped
- [x] `pytest` locations-service (`--asyncio-mode=auto`) — PASS, 6696 passed / 9 skipped (34 min locally, run in parallel with the character suite); FEAT-250 files after fix #1: 120 passed
- [x] `docker compose config` — PASS
- [x] Live verification — PASS

#### Live Verification Results
- Page: `http://localhost/location/196` (Рвы Кейли), character 761 «Аэлис» (female) quick-moved from 197 (Холм Эха).
- Feed on 196: «Со стороны Холма Эха показался силуэт — это была Аэлис»; on 197: «Аэлис отправилась в сторону Рвов Кейли». No post created (max post id unchanged). `posts/last-id` returned `last_movement_id`.
- Favourites: a temporary favourite of user 12 on 196 → notification «На локацию «Рвы Кейли» прибыла Аэлис» for user 12 only.
- 360 px (iframe, location 197): strip inside the viewport (40–305 px), no horizontal overflow, time wraps under the text. Collapse/expand works and is remembered.
- Console errors: NONE.
- Reverted by exact ids: movement rows 9, 10; notification 1584; favourite 6; character 761 back to 197 with its old cooldown, stamina 200.

#### Remaining risks
- Fire-and-forget: a lost HTTP call = a missing feed row (accepted, same as `visit_location`).
- In-memory notice windows: a restart may lose at most one pending batched notice.
- FEAT-249 stage 3 must use `088_*` with `down_revision = "087_location_movements"`.
- The locations suite is growing toward the CI step limit (`timeout-minutes: 35`); locally it took 34 min while sharing the CPU with the character suite — watch the CI run time.
- Not checked live: teleport/exotic and move-and-post rows (covered by the character-service and locations tests).

## 6. Logging

[LOG] 2026-12-19 — PM: фича создана, бриф согласован с владельцем.
[LOG] 2026-12-19 — Analyst/Architect: анализ готов — все записи current_location_id только в character-service и уже идут через общий хук location_events; «режима скрытности» в коде нет (только стат), предложено скрывать проскользнувших мимо стражи и охрану караванов.
[LOG] 2026-12-19 — Analyst/Architect: спроектировано 10 задач (миграция 087, 2 новых эндпоинта + last-id, хук в character-service, лента на фронте, поле родительного падежа, чистка старых автопостов, QA×2, ревью, пост-деплой заполнение падежей); 5 открытых вопросов с рекомендациями.

[LOG] 2026-12-19 18:20 — Backend Dev: начал задачи #1–#4 (после коммита FEAT-249 этап 2, 1751529).
[LOG] 2026-12-19 18:30 — Backend Dev: миграция 087 + ORM, голова Alembic перепривязана в 8 тестовых файлах; в деве удалено 12 старых автопостов, повторный `alembic upgrade head` чистый.
[LOG] 2026-12-19 18:35 — Backend Dev: pymorphy3==2.0.6 + pymorphy3-dicts-ru добавлены, пересобран только образ locations-service; эвристика проверена на ~80 реальных названиях, поправлены «Порт» (аббревиатура), «Приёмная Гильдии», «Архив и библиотека».
[LOG] 2026-12-19 18:40 — Backend Dev: решение — уведомление избранного о приходе не шлётся при переходе с постом (флаг `announced`, там уже есть «Новый пост»); вид `appear` не уведомляет; склейка 60 с по локации.
[LOG] 2026-12-19 18:40 — Backend Dev: скрытность — одно место `location_events.FEED_HIDDEN_REASONS` (проскользнувшие мимо стражи, охрана караванов).
[LOG] 2026-12-19 18:45 — Frontend Dev: задачи #5–#6 готовы, tsc и build проходят.
[LOG] 2026-12-19 18:52 — Backend Dev: живая проверка на localhost пройдена, временные данные откачены по точным id.
[LOG] 2026-12-19 19:10 — QA: тесты готовы — locations: test_location_movements.py + test_movement_text.py (120), character: test_location_movement_events.py (30); обновлены 4 старых теста под новый контракт quick_move / last-id.
[LOG] 2026-12-19 19:40 — PM-агент: статус REVIEW.
[LOG] 2026-12-19 21:40 — Reviewer: проверка завершена, результат PASS. Исправлено: строгая проверка старых автопостов в миграции 087 (регулярка поверх LIKE), гонка ответов в ленте, первый опрос ловит свежие перемещения. Тесты: locations 6696 passed, character 11718 passed; tsc и build OK; живая проверка (быстрый переход, уведомление избранного, 360px, консоль чистая) пройдена, временные данные откачены.

## 7. Completion Summary

**Статус: REVIEW** (задачи 1–8 сделаны одним агентом — разработка + QA; задача 9 — ревью, 10 — после деплоя).

**Что сделано**
- Миграция `087_location_movements`: таблица ленты, `Locations.name_genitive`, удаление старых автопостов (в деве удалено 12).
- locations-service: `POST /locations/internal/movements/batch`, `GET /locations/{id}/movements`, `last_movement_id` в `posts/last-id`; быстрый переход без поста (`QuickMoveResponse`); поле родительного падежа в создании/правке/деталях локации; тексты (`movement_text.py`), падежи (`location_cases.py`, pymorphy3 2.0.6 + словари), уведомления избранного (`movement_notify.py`).
- character-service: хук `location_events` отправляет перемещения после коммита; виды переходов помечены в `update_location`, `execute_teleport`, `apply_admin_move`, `put_ashore`; скрытность — одно место `FEED_HIDDEN_REASONS` (проскользнувшие мимо стражи + охрана караванов).
- Фронтенд: `MovementFeed.tsx` между редактором и хроникой (5 / «ещё» / «свернуть», сворачивание запоминается, мобильная вёрстка), опрос ловит перемещения и обновляет список игроков, поле «Название в родительном падеже» в админке локаций.

**Решения по ходу (лог)**
- Уведомления избранного: только о приходе; пропуск для перехода с постом (там уже уходит «Новый пост» — флаг `announced`), а не склейка; вид `appear` (первое появление персонажа, возврат после вайпа) не уведомляет, телепорты/тюрьма/побег/высадка — уведомляют. Текст: «На локацию «X» прибыл(а) Имя» / «прибыли N персонажей» (для бесполых — «прибыл персонаж Имя»). Склейка по локации: первый приход сразу, остальные за 60 с — одним сообщением.
- Эвристика падежей усилена против ошибок на реальных названиях: «Порт» не принимается за аббревиатуру, «Приёмная Гильдии» — субстантив, союз «и» в хвосте → без склонения.

**Проверки**: py_compile — все 30 изменённых .py; полные наборы pytest с `--asyncio-mode=auto`: locations-service 6696 passed / 9 skipped, character-service 11718 passed / 2 skipped; `tsc --noEmit` и `npm run build` — OK; живая проверка на localhost — быстрый переход, переход с постом, телепорт, уведомление, 360px, консоль без ошибок; временные данные откачены по точным id.

**Риски / на потом**
- FEAT-249 этап 3 должен взять номер `088_*` с `down_revision = "087_location_movements"`.
- Задача 10 (заполнение родительного падежа на проде) — после деплоя.
- Окна склейки уведомлений в памяти процесса: при перезапуске теряется не больше одного отложенного сообщения.
- Прогресс БП «написать посты» текущего сезона и «посещено локаций» больше не растут от быстрых переходов (принято).
