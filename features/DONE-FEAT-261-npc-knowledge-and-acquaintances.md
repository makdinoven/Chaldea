# FEAT-261: Знания ИИ-жителей (памятки по слоям) и знакомства между жителями

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-22 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
ИИ-жители знают только свою биографию, свою локацию и соседей по ней, а правила велят уклоняться от остального. Проба 21.12 (`chaldea_demo_quests\npc_knowledge_trial\comparison.md`): со знаниями из Архива на 9 вопросов житель ответил по существу 7 раз против 1, отказов ноль против двух, цена ответа +3%. Без знаний жители не отмалчиваются, а уверенно выдумывают. Владелец и лорадмин одобрили.

### Бизнес-правила
**А. Памятки знаний (новый раздел админки).**
- Слои: мир (знают все), страна, край, ремесло, организация. Житель получает памятки сам: страну и край — по месту, где стоит; ремесло и организации — по полям жителя.
- Новые поля жителя: «ремесло» (одно, из справочника: маг, священник, стражник, трактирщик, торговец и т. д.) и «организации» (несколько).
- Памятку ИИ получает, только если она одобрена (включена). Черновик и одобрение — в админке.
- Короткие памятки: ограничение длины каждой и общего объёма для одного жителя.
- Сам Архив не меняется, только читается (территория лорадмина).
- Правило для ИИ: чего нет в знаниях, биографии и блоках — честно «не знаю», без выдуманного лора.
- Памятки работают для любого жителя, которому включат ИИ; жителю без ИИ ничего не стоят.

**Б. Знакомства (расширение «Закреплённых строк»).**
- В «Закреплённых строках» собеседником можно выбрать не только персонажа игрока, но и другого жителя.
- Строки о жителях ИИ получает всегда (это его знакомые), строки об игроке — как сейчас, только в разговоре с этим игроком.
- К знакомому ИИ получает его имя, где он обычно бывает, пару строк биографии.
- Галочка «взаимно»: такая же связь у второго жителя (текст у каждого свой).
- Не больше 8 знакомых в одном ответе; первыми — те, о ком речь в посте, и кто рядом.

**В. Мелочь.** В правилах ИИ игра названа «Chaldea» — заменить на «Fall of Gods», мир Эйдонэя.

### Наполнение (делает PM-агент контента, проверяет лорадмин)
Черновики памяток: мир, Мидденгерд, Орос и их края, где есть ИИ-жители; ремёсла маг, священник, стражник, трактирщик (+ торговец). Ремёсла и организации жителям — по биографиям. Знакомства — по биографиям, заданиям и Архиву. Источник у каждого факта, сомнительное отдельно. Тайны (сокровенное о богах, скрытые ордена) не попадают никуда.

### Вопросы к пользователю
- [x] Делать слоями, а не памятку каждому → да.
- [x] Знакомства через «Закреплённые строки» → да.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | new tables + module + admin endpoints, prompt assembly, RULES text, acquaintances on pinned facts | `app/npc_ai_context.py`, `app/npc_ai_prompts.py`, `app/npc_fates.py`, `app/schemas.py`, `app/main.py`, new `app/npc_knowledge.py`, new `app/alembic/versions/094_npc_knowledge.py` |
| user-service | RBAC permissions migration + test section | new `alembic/versions/0040_npc_knowledge_perms.py`, `tests/test_rbac_permissions.py` |
| frontend | new admin page, NPC AI tab section, acquaintance form | `components/Admin/NpcKnowledgePage/*` (new), `components/AdminNpcsPage/NpcAiPinnedFacts.tsx`, `NpcAiMemoryPanel.tsx`, `components/Admin/adminPanel/adminSections.ts`, `components/App/App.tsx`, `api/npcKnowledge.ts`, `api/npcAi.ts`, `types/npcKnowledge.ts`, `types/npcAi.ts` |
| character-service | none (see 3.2) | — |

### Existing Patterns
- locations-service: async SQLAlchemy (aiomysql), Pydantic v1, Alembic (`alembic_version_locations`, last revision `093_quest_npc_secrets`), NPC AI code uses raw `text()` SQL on shared tables, admin endpoints guarded by `require_permission("npcs:read" | "npcs:update")` (`/locations/admin/npc-ai/*`).
- Prompt layout (`npc_ai.build_system`): system[0] `RULES` (fixed in code), system[1] STYLE (admin-editable via `npc_ai_settings.style_text` / `reply_examples`, cache breakpoint, same for all NPCs), system[2] `ctx.static_text` (cache breakpoint, per NPC), then one user message with everything per player. `format_static` builds `<контекст>` from biography (`BIO_MAX=3000`), personality, appearance, romance, location (+`LOCATION_DESC_MAX`), neighbours, «Жители рядом» (`SQL_NEARBY_NPCS`: same location, alive, not mob, conscious, `NEARBY_NPCS_MAX=8`, `NEARBY_BIO_MAX=150`) and voice examples. The static part depends only on the NPC and its location — identical for every player.
- Pinned facts (FEAT-252, `npc_ai_pinned_facts`, migration 088): `(id, character_id, npc_id, fact VARCHAR(300), fact_hash, source 'quest'|'admin'|'choice', quest_id, stage_id, created_by_user_id, created_at)`, UNIQUE `(character_id, npc_id, fact_hash)`, no FK. `pinned_facts_for(character_id=player, npc_id)` puts ≤15 lines into the USER message `<твёрдые_факты_о_собеседнике>`; FEAT-260 filters `choice` rows by quest secrets. `admin_pin` requires `character_id` to be `is_npc = 0` → the table never holds NPC↔NPC rows today. Quest-fate `pin_memory` writes only player rows.
- NPC fields live on `characters` (character-service): `is_npc`, `npc_role VARCHAR(50)` (functional role: drives shop/bank/guard/patrol/innkeeper rumours/quartermaster etc., labels in `npc_ai_prompts.ROLE_LABELS`; mobs are `is_npc=1, npc_role='mob'`), `biography`, `npc_status alive|dead`, `npc_ai_enabled`, `npc_romance` (FEAT-246 migration 060 added AI fields there; NPC editor saves via character-service `PUT /characters/admin/npcs/{id}`).
- Places: `Locations.region_id` → `Regions.country_id` → `Countries.is_hidden` (the «Моря» country of FEAT-213 is hidden). `econ_ledger.resolve_location(location_id) -> (region_id, country_id)` already exists. «WORK IN PROGRESS» is not a column: it is the text «(WORK IN PROGRESS)» in the region name (Элизиум 24, Ла-Коска 25, Скай-Ридж 26, Фронтир 27, Сэнт-Марди 28).
- Factions (character-service `factions`, `faction_members`): a player mechanic — joining, points, ranks, member limits, kill points, `is_secret`. Lore organisations from the trial (Церковь, Ковен, Школа Путей, дома ард-баронов) are not factions.
- Archive (`archive_articles`, `archive_categories`, locations-service) — read-only source for the content agent; no code link needed.
- RBAC: new permissions via user-service migration (pattern `0038_quest_monitor_perm.py`, idempotent SELECT-then-INSERT); `test_rbac_permissions.py` seeds each module explicitly (`_seed_*_permissions` + `Test*Permissions`).
- Frontend: `NpcAiMemoryPanel.tsx` (tab «Память ИИ») embeds `NpcAiPinnedFacts.tsx` (player picker `EntityPicker kind="character"`; `kind="npc"` exists). `/admin/npc-ai` page = `NpcAiAdminPage` (settings, style, journal), entry in `adminSections.ts`. Admin lists use `Admin/ExpandableList`.
- Text «Chaldea» appears in `RULES` (line 157) and `MEMORY_RULES` (line 249) of `npc_ai_prompts.py`; `RULES` currently says to dodge unknowns «уклончиво… не моё дело, спроси у старосты».

### Cross-Service Dependencies
- locations-service reads `characters` (character-service) by raw SQL — unchanged pattern; new reads: acquaintance name / role / biography / current location.
- character-service `DELETE /admin/npcs/{id}` does not clean `npc_ai_pinned_facts` today (orphans are harmless; ids are not reused).
- No new HTTP calls, queues or Redis keys.

### DB Changes
- New tables in locations-service (Alembic 094): knowledge topics, cards, NPC tags (see 3.2).
- `npc_ai_pinned_facts`: no schema change; NPC↔NPC rows become allowed.
- user-service Alembic 0040: 3 permission rows.

### Risks
- Static part grows → more input tokens every reply → Mitigation: hard caps per card / per NPC, cached system block, measured preview.
- Acquaintance lines are in the static (per NPC) part → cannot be filtered by FEAT-260 per-player secrets → Mitigation: author responsibility + visible warning listing that NPC's secret quests.
- Knowledge cards are said to any player → secret orders / god secrets must not be written → content rule + editor warning.
- Changing `RULES` text invalidates the shared cache once; tests asserting old wording may need updating.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Summary
Everything new lives in **locations-service** (it owns the NPC AI). Knowledge cards are rows keyed by `(layer, target)`; the NPC's craft and organisations are rows of a small tag table in the same service (no character-service change). At reply time `npc_knowledge.load()` picks the approved cards for the NPC's place + tags and its acquaintances, renders two tagged blocks and appends them to `static_text` (system[2], cached, identical for every player). Acquaintances reuse `npc_ai_pinned_facts` with an NPC as `character_id`. The admin preview calls the very same loader/formatter so it shows the exact text.

### 3.2 DB (locations-service, migration `094_npc_knowledge`, revision id ≤ 32 chars)
```sql
CREATE TABLE npc_knowledge_topics (            -- the «справочник»: crafts and organisations
  id INT AUTO_INCREMENT PRIMARY KEY,
  kind VARCHAR(12) NOT NULL,                   -- 'craft' | 'organization'
  name VARCHAR(100) NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL,
  UNIQUE KEY uq_nkt_kind_name (kind, name));
CREATE TABLE npc_knowledge_cards (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  layer VARCHAR(12) NOT NULL,                  -- 'world'|'country'|'region'|'craft'|'organization'
  target_id BIGINT NOT NULL DEFAULT 0,         -- 0 for world; Countries.id / Regions.id / npc_knowledge_topics.id
  title VARCHAR(100) NOT NULL,                 -- admin label only, never sent to the AI; bulk upsert key
  text VARCHAR(800) NOT NULL,
  source_note TEXT NULL,                       -- where the facts come from (Archive article etc.), admin only
  approved TINYINT(1) NOT NULL DEFAULT 0,
  approved_by_user_id INT NULL, approved_at DATETIME NULL,
  sort_order INT NOT NULL DEFAULT 0,
  updated_by_user_id INT NULL,
  created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
  UNIQUE KEY uq_nkc_target_title (layer, target_id, title),
  KEY ix_nkc_pick (layer, target_id, approved));
CREATE TABLE npc_knowledge_tags (              -- «ремесло» (≤1) and «организации» (≤3) of an NPC
  npc_id INT NOT NULL,                         -- characters.id, no FK (cross-service table)
  topic_id INT NOT NULL,
  PRIMARY KEY (npc_id, topic_id),
  KEY ix_nktag_topic (topic_id),
  CONSTRAINT fk_nktag_topic FOREIGN KEY (topic_id) REFERENCES npc_knowledge_topics(id) ON DELETE CASCADE);
```
- No polymorphic FK on `cards.target_id`: a card whose country / region / topic is gone is ignored at read time and shown «(цель удалена)» in the list. Deleting a topic that has cards → 409 (delete cards first); tags cascade.
- Idempotent migration (inspect before create, like 088). Downgrade drops the three tables. No backfill; nothing reads them until cards are approved → zero behaviour change on deploy.
- **Why not columns on `characters`:** the directory lives in locations-service; columns in character-service would need cross-service validation and a second migration, and the editor would still need locations-service for the directory. One service, one migration. The fields show up in the NPC editor anyway (3.7).
- **`npc_role` untouched.** Craft is knowledge only; innkeepers / guards / quartermasters keep working by `npc_role`. In the prompt head the craft name is added after the role label only when it differs (`(мужчина, 40 лет, стражник)` stays; `(…, маг)` for a mage with no role).
- **Organisations = a separate list, not factions (recommended).** Factions are a player mechanic (membership, points, ranks, limits, secret flag); tagging NPCs as members would leak into faction counts and leaders. Lore organisations are mostly not factions. If a faction needs a card, an organisation topic with the same name does it. No `faction_id` link (YAGNI).

### 3.3 Prompt assembly
New module `app/npc_knowledge.py` (readers + pure formatters, raw SQL like `npc_ai_context`):
- `load(session, npc, location_id, post_text, include_drafts=False) -> Knowledge` and `format_blocks(knowledge) -> str`.
- Place: `resolve_location(location_id)` → region, country. Header line, auto-generated, always first (fixes «Шиэр не знает, где живёт»): `Ты живёшь: край «{region}», страна «{country}».` (parts omitted when unknown).
- **Selection:** approved cards of layer `region` (that region), `country` (that country), `world`, `craft` (NPC's craft topic), `organization` (NPC's org topics). **Order = priority:** header, region, country, world, craft, organisations (topic sort_order), inside a layer `sort_order, id`.
- **Limits** (named constants in `schemas.py`): `NPC_KNOWLEDGE_CARD_MAX = 800` chars (validated on save), `NPC_KNOWLEDGE_NPC_MAX = 4000` chars of card text per NPC; a card that does not fit is skipped whole (never cut) and the next smaller one may still fit; `NPC_ORGANIZATIONS_MAX = 3`.
- **Hidden / WIP:** a hidden country (`Countries.is_hidden`, the seas) is a normal target — hidden from players' maps is not unknown to the NPC; cards appear only if someone writes them. A region whose name contains «WORK IN PROGRESS» (`WIP_MARKER`): its region cards are skipped and the header names only the country; the preview says why. NPC without location: world + craft + organisations only.
- **Rendering** (texts neutralised like other admin texts; titles not sent):
  ```
  <знания>
  Ты живёшь: край «Шепшир», страна «Империя Мидденгерд».
  — {card text}
  …
  </знания>
  <знакомые>
  — Имя (трактирщик), обычно: «Три Галки», Шепшир — сейчас рядом. {bio ≤150}
    Что ты о нём знаешь: {line}; {line}
  </знакомые>
  ```
  Both blocks are appended after `</контекст>` inside `static_text` (system[2]). An NPC with nothing gets no block (prompt byte-identical to now apart from RULES).
- Built only inside `npc_ai_context.build` (AI path) → an NPC without AI costs nothing.

### 3.4 Acquaintances (on `npc_ai_pinned_facts`)
- A row with `character_id` = another NPC is an acquaintance line of `npc_id` about that NPC. `source = 'admin'`. No schema change. Player rows and `pinned_facts_for` stay exactly as now (queried by the player's id, never matches an NPC id).
- **Validation** in `admin_pin`: holder is `is_npc=1`; counterpart either a player (`is_npc=0`, as now) or an NPC that is not the holder and `npc_role` is NULL or `<> 'mob'` → else 404/400 with Russian message («Житель не может знать сам себя», «Моб не может быть знакомым»).
- **Mutual tick:** `NpcAiPinnedFactCreate` gets `mutual: bool = False`, `mutual_fact: Optional[constr(max 300)]` (required when `mutual` and counterpart is NPC; 400 for a player counterpart). Both rows in one transaction; main row duplicate → 409; reverse duplicate silently ignored. Deleting deletes one row only (each side is edited on its own panel; UI says so).
- **Read for the prompt** (`npc_knowledge.load_acquaintances`): join `characters` → counterpart `is_npc=1`, not mob (deleted / turned-mob counterparts drop out silently). **Dead counterparts stay** (owner decision 2026-12-22: the resident remembers the dead): they are given with the mark «умер(ла)» / «погиб(ла)» and are not «nearby»; ordering among the 8 still puts mentioned first. Per acquaintance: name, role label (+craft), «обычно: location, region if different» = current location, «сейчас рядом» when same location, biography clip `NEARBY_BIO_MAX` (150), up to `NPC_ACQ_LINES_MAX = 2` newest lines (render oldest first).
- **Limit 8 and order:** if ≤ 8 acquaintances → all (the common case → static part stable → cached). If more: those whose name (full name, case-insensitive, after `post_plain_text`) occurs in the current post, then those at the same location, then by first-pinned id; take 8, then render sorted by row id so the same set gives byte-identical text. Also `NPC_ACQ_TOTAL_MAX = 3000` chars (whole entries skipped). An acquaintance standing nearby is removed from «Жители рядом» (no duplicate).
- Always shown, to any player (it is the NPC's own knowledge).
- **FEAT-260 secrets:** acquaintance lines and cards are per NPC, not per player, so they cannot be filtered by quest progress. **Author's responsibility**, made visible: the acquaintance form and card editor show a fixed warning («Эту строку житель знает всегда и может сказать любому скитальцу — не пишите сюда тайн заданий, богов и скрытых орденов»), and the NPC preview lists the quests that keep secrets from this NPC (`quests.npc_secrets` entries for `npc_id`, via `quest_secrets.parse`) with their titles. Quest fates never write NPC↔NPC rows.

### 3.5 RULES change (`npc_ai_prompts.py`)
- «браузерной ролевой игры Chaldea» → «браузерной ролевой игры Fall of Gods; мир называется Эйдонэя»; `MEMORY_RULES` «мира Chaldea» → «мира Эйдонэя».
- «Что ты знаешь» lists `<знания>` and `<знакомые>` among sources; the dodge rule becomes: «Чего нет ни в этих блоках, ни в биографии — того ты не знаешь: так и скажи, честно и в образе («не знаю», «не слыхал», «спроси у …» — только если такой житель есть в контексте). Не выдумывай лор: имён, истории, учений, обычаев, законов, устройства магии.» plus «Из <знания> бери один-два факта к вопросу, не пересказывай всё подряд.» The `<дела_скитальца>` detail rule keeps its wording.
- Style settings (`npc_ai_settings.style_text`, `reply_examples`) are a separate block and are not touched; admins may want to check their own texts for «Chaldea» (data, not code). The shared cache is rebuilt once after deploy.

### 3.6 Admin API (locations-service, prefix `/locations/admin/npc-knowledge`)
| Method / path | Permission | Notes |
|---|---|---|
| GET `/topics?kind=` | npc_knowledge:read | list with usage counts |
| POST `/topics`, PUT `/topics/{id}` | npc_knowledge:update | kind ∈ craft/organization, name 1–100, 409 duplicate |
| DELETE `/topics/{id}` | npc_knowledge:update | 409 if it has cards |
| GET `/cards?layer=&target_id=&approved=&q=&page=` | npc_knowledge:read | rows + `target_name`, `chars`, `updated_by_user_id`, `updated_at`, `target_missing` |
| POST `/cards`, PUT `/cards/{id}` | npc_knowledge:update | validate layer/target exists (world → 0), text 1–800, title 1–100; any text/target change sets `approved=0` |
| PUT `/cards/{id}/approve` `{approved: bool}` | npc_knowledge:approve | sets/clears approved_by/at |
| DELETE `/cards/{id}` | npc_knowledge:update | 204 |
| GET / PUT `/npcs/{npc_id}/tags` `{craft_topic_id: int|null, organization_topic_ids: int[≤3]}` | read / update | NPC must exist, not mob; kinds checked |
| GET `/npcs/{npc_id}/preview?include_drafts=false` | npc_knowledge:read | `{header, cards:[{id,layer,title,chars,included,reason}], acquaintances:[{counterpart_id,name,lines,included,reason}], wip_region, hidden_country, secret_quests:[{id,title}], knowledge_chars, acquaintance_chars, budget, est_tokens, text}` — `text` = exactly what goes into the prompt |
| POST `/bulk` `{dry_run, topics[], cards[], npc_tags[]}` | npc_knowledge:update | ≤ 500 items; cards targeted by id or exact name (`target_name`); upsert by `(layer, target, title)`; **always drafts** (an approved card with changed text goes back to draft, unchanged text stays approved); all-or-nothing: any error row → nothing written; returns `{created, updated, unchanged, errors[]}` |
- Acquaintances: existing `/locations/admin/npc-ai/pinned` (npcs:read / npcs:update) extended; `NpcAiPinnedFactRead` gets `counterpart_is_npc: bool`, `mutual: bool` (reverse row exists), `counterpart_location: Optional[str]`. Bulk loading of acquaintances = scripted POSTs (no new endpoint).
- Security: admin-only JWT via `require_permission`; Pydantic length limits; parameterised SQL; texts neutralised when rendered; no rate limit beyond the admin gateway (admin-only, low volume).
- **RBAC** (user-service `0040_npc_knowledge_perms`): `npc_knowledge:read`, `npc_knowledge:update`, `npc_knowledge:approve`; Admin automatically; Moderator and Editor: read + update (drafts); only Admin approves (owner decision 2026-12-22). Test section in `test_rbac_permissions.py`.

### 3.7 Frontend
- New page `/admin/npc-knowledge` «Знания жителей» (`ProtectedRoute npc_knowledge:read`, entry in `adminSections.ts`, group quests, module `npc_knowledge`): tab «Памятки» (filters layer / target / status, `ExpandableList` rows: title, target, chars, badge «Черновик» / «Одобрено»; editor: layer + target picker (country / region / topic), title, textarea with live counter 800, source note, sort; «Одобрить» toggle only with `npc_knowledge:approve`; the secrets warning), tab «Справочник» (crafts, organisations CRUD).
- NPC «Память ИИ» tab: new `NpcKnowledgeSection.tsx` — craft select, organisations multi-select (≤3), save; «Что будет знать житель» preview with char counts, skipped reasons, WIP / hidden notes, secret quests, `include_drafts` switch.
- `NpcAiPinnedFacts.tsx`: «О ком»: Персонаж игрока / Житель (`EntityPicker kind="npc"`), «Взаимно» checkbox + second textarea «Что он знает о {этом жителе}»; list split into «Знакомые (видят все)» and «О персонажах игроков»; mutual badge; warning text.
- Tailwind only, TS, no `React.FC`, design-system classes, 360px+, every API error shown in Russian.

### 3.8 Data flow
Player post → `npc_ai` pipeline → `npc_ai_context.build` → `npc_knowledge.load` (SQL: Locations/Regions/Countries, cards, tags/topics, pinned facts ⨝ characters) → `static_text` = `<контекст>` + `<знания>` + `<знакомые>` → `build_system` (system[2] cache breakpoint) → model. Admin edits → locations-service tables only.

### 3.9 Cost
Russian ≈ 3 chars/token. Typical NPC: cards ~2500 chars + 3 acquaintances ~1200 ≈ 1250 input tokens ≈ **$0.00006 per reply** at DeepSeek V4.1 Flash $0.05/1M (less on cache hits) ≈ +4% of the measured $0.0016 average; trial measured +3% for 2000 chars. Hard ceiling: 4000 + 3000 + header ≈ 2400 tokens ≈ $0.00012 (+7–8%). Output unchanged. On Haiku 5.5 the same ceiling is ≈ $0.00024 uncached, $0.000024 cached.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | RBAC: permissions `npc_knowledge:read/update/approve`; Moderator and Editor read+update, approve = Admin only | Backend Developer | DONE | `services/user-service/alembic/versions/0040_npc_knowledge_perms.py` | — | idempotent like 0038, downgrade removes only these rows; `py_compile` passes |
| 2 | Migration 094: tables `npc_knowledge_topics`, `npc_knowledge_cards`, `npc_knowledge_tags` (3.2) | Backend Developer | DONE | `services/locations-service/app/alembic/versions/094_npc_knowledge.py`, `app/models.py` (ORM mirrors if the service keeps them) | — | upgrade/downgrade idempotent on MySQL and SQLite tests; revision id ≤ 32 chars; FK index present |
| 3 | `npc_knowledge.py`: loader + formatters (place header, selection, order, limits, WIP / hidden, acquaintances with 8-cap ordering, nearby dedupe, preview data); hook into `npc_ai_context.build`/`format_static` (craft in head) | Backend Developer | DONE | `app/npc_knowledge.py` (new), `app/npc_ai_context.py`, `app/schemas.py` (constants) | 2 | approved cards only; same text for every player of an NPC with ≤ 8 acquaintances; budgets respected (whole-card skip); NPC with nothing → static text unchanged |
| 4 | RULES / MEMORY_RULES: Fall of Gods / Эйдонэя, `<знания>`/`<знакомые>` as sources, «не знаю» rule, «один-два факта» | Backend Developer | DONE | `app/npc_ai_prompts.py` | — | no «Chaldea» in prompts; existing NPC AI tests updated only where they assert the old wording |
| 5 | Admin API 3.6: topics, cards, approve, NPC tags, preview, bulk (dry_run, all-or-nothing, drafts) | Backend Developer | DONE | `app/main.py`, `app/schemas.py`, `app/npc_knowledge.py` | 1, 2, 3 | contracts as in 3.6; Russian error messages; preview `text` equals what `build` puts in the prompt |
| 6 | Acquaintances: `admin_pin` accepts NPC counterpart (not self, not mob), `mutual` + `mutual_fact`, `NpcAiPinnedFactRead` new fields; `list_pinned` marks NPC rows | Backend Developer | DONE | `app/npc_fates.py`, `app/schemas.py`, `app/main.py` | 3 | player rows behave exactly as before; mutual writes two rows in one transaction |
| 7 | Docs: NPC AI knowledge section + endpoints + tables | Backend Developer | DONE | `docs/services/locations-service.md` | 5, 6 | documented |
| 8 | Frontend: API + types; page `/admin/npc-knowledge` (Памятки, Справочник), admin section entry, route | Frontend Developer | DONE | `src/api/npcKnowledge.ts`, `src/types/npcKnowledge.ts`, `src/components/Admin/NpcKnowledgePage/*`, `adminSections.ts`, `App.tsx` | 5 | approve control only with `npc_knowledge:approve`; counters; errors shown; `tsc --noEmit` + `npm run build` pass; usable at 360px |
| 9 | Frontend: `NpcKnowledgeSection` (craft, orgs, preview) in «Память ИИ»; `NpcAiPinnedFacts` NPC counterpart + «Взаимно» + split list + warning | Frontend Developer | DONE | `src/components/AdminNpcsPage/NpcKnowledgeSection.tsx` (new), `NpcAiMemoryPanel.tsx`, `NpcAiPinnedFacts.tsx`, `src/api/npcAi.ts`, `src/types/npcAi.ts` | 5, 6 | as 3.7; Tailwind, TS, no React.FC; checks pass |
| 10 | QA locations-service: CRUD / approve / permissions (401/403), bulk (dry_run, upsert, draft reset, all-or-nothing, 500 cap), preview; prompt: approved-only, order, card and NPC budgets, WIP skip, hidden country, no location, craft in head; acquaintances: validation (self, mob, unknown), mutual, player lines unchanged, dead / deleted excluded, ≤8 with post-mention and nearby priority, stable text, nearby dedupe; RULES has no «Chaldea»; SQL injection / XSS-like text neutralised | QA Test | DONE | `app/tests/test_npc_knowledge.py` (new), `app/tests/test_npc_fates.py`, `app/tests/test_npc_ai_pipeline.py` | 3–6 | all pass in the container; existing NPC AI tests green |
| 11 | QA user-service: `_seed_npc_knowledge_permissions` + `TestNpcKnowledgePermissions` (admin auto-gets, moderator 3, editor 2, user none) | QA Test | DONE | `services/user-service/tests/test_rbac_permissions.py` | 1 | passes |
| 12 | Review: all checks, live check (preview for 124/186/843 locally, a reply with cards, acquaintance mutual), RBAC, rules compliance | Reviewer | DONE | — | 1–11 | PASS with automated + live results |

---

### Owner decisions 2026-12-22
- Approval of knowledge cards: **Admin only** (`npc_knowledge:approve` not granted to Moderator or Editor; they may write drafts).
- Dead acquaintances: **kept** and shown to the AI as dead («умер / погиб»), so the resident remembers who it was and that the person died; if the NPC fate (FEAT-252) recorded how, use that text. Deleted characters still drop out.

### Backend implementation notes (Backend Developer, 2026-12-22)
- `<знания>` appears only when at least one card is included; an NPC with no cards gets no header either (acceptance «NPC with nothing → static text unchanged»). The header is still shown in the preview.
- Acquaintance entry of a dead NPC: no «обычно / сейчас рядом»; «умер(ла)», or «погиб(ла): {bio_append}» when an applied fate with `die` exists (`npc_fate_events`).
- `PUT /topics/{id}` cannot change `kind` (tags and cards depend on it). `PUT /cards/{id}` changing the layer to a non-world one requires `target_id` (400).
- `bulk.dry_run` defaults to `true`; `npc_tags` items set the NPC's tags completely; response also has `written`.
- `NpcAiPinnedFactRead.counterpart_dead` added at the frontend's request.
- Preview extras: `notes[]`, `acquaintance_budget`, `region_name`, `country_name`, `craft_name`, `organization_names`.
- Existing tests updated deliberately: Alembic head 093 → 094 in 10 test files; `test_npc_fates.test_add_refusals` — an NPC counterpart is now allowed (case replaced by «himself → 400» and «mutual with a player → 400»).

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-22 — PASS

Scope: whole uncommitted diff (locations-service module/API/prompt/acquaintances/migration 094/tests, user-service 0040 + RBAC tests, frontend page/section/pinned facts/api/types/routes, docs).

**Correctness / design**
- Loader + formatters match 3.3/3.4: approved-only, layer order, whole-card skip within 800/4000, WIP region, hidden country, no location, ≤8 acquaintances (mentioned → nearby → oldest, rendered by first id), 3000-char block budget, nearby dedupe, dead kept with fate text, mobs/deleted dropped. `load()` never raises (empty `Knowledge` on failure).
- «No cards → unchanged»: `append_to_static` adds nothing when both blocks are empty; `format_static(craft=None)` is byte-identical; nearby list untouched without included nearby acquaintances. Static block stays per-NPC (post matters only with > 8 acquaintances).
- Mutual pin: `INSERT IGNORE` (no rollback of the main row), one commit. Player rows / `pinned_facts_for` unchanged; the only other readers of `npc_ai_pinned_facts` (`quest_choices` delete) are keyed by player id.
- RULES/MEMORY_RULES: no «Chaldea» left.

**Security**: every new endpoint has `require_permission` (read/update/approve); approve = `npc_knowledge:approve`, granted only to Admin (0040 assigns read+update to roles 3/2). Create/bulk always draft; text/target change resets approval, so an Editor cannot alter an approved text. Pydantic length limits, parameterised SQL, texts neutralised (`<b>` → `‹b›` confirmed live). Secrets warning on card editor and acquaintance form + secret-quest list in the preview. No secrets in code/logs.

**Migrations**: 094 idempotent (inspect-before-create), revision id 17 chars, FK index `ix_nktag_topic`, downgrade drops the three tables. 0040 idempotent SELECT-then-INSERT, downgrade removes only its rows; chains on 0039.

**Frontend**: TS only, Tailwind + design-system classes, no `React.FC`, no SCSS, `sm:` breakpoints / single-column at 360px, every API error shown in Russian (toast / inline), route under `ProtectedRoute npc_knowledge:read`, approve button only with `npc_knowledge:approve`.

**Non-blocking notes (LOW, no fix required)**
1. `npc_ai_context.build`: `SQL_NEARBY_NPCS LIMIT 8` is applied before the acquaintance dedupe, so «Жители рядом» can show fewer than 8 when acquaintances stand nearby.
2. Acquaintance lines are written with `npcs:update` (Editor too) and reach the AI without Admin approval — same model as the existing player lines; by design, worth knowing.
3. Mention matching is a substring of the full name; only matters with > 8 acquaintances.
4. An acquaintance's «обычно … / сейчас рядом» changes when he moves → the cached static block is rebuilt then (same as the existing «Жители рядом»).

#### Automated Check Results
- [x] `py_compile` (all changed/new .py incl. migrations and tests) — PASS
- [x] `pytest` locations-service, 4 parallel Docker shards: npc_knowledge + smoke 50 passed; npc_ai_admin/pipeline/purposes/rumours + handover_ai 246 passed; npc_fates/secrets/choice_reaction + quest_leads_routes/letters_routes/escort 350 passed; the other 7 head-bumped files 488 passed — 0 failed
- [x] `pytest` user-service `test_rbac_permissions.py` — 165 passed
- [x] `npx tsc --noEmit` (frontend container) — PASS (exit 0)
- [x] `npm run build` / `vite build` (frontend container) — PASS (exit 0). Note: on the host both fail only because host `node_modules` lacks `react-icons` (pre-existing, unrelated).
- [ ] `docker-compose config` — N/A (no compose changes)

#### Live Verification Results (localhost)
- `/admin/npc-knowledge` renders; created a world card (draft), approved it from the editor — toast shown, API `approved=true`.
- NPC 124 «Память ИИ»: «Знания» section and preview show header «Ты живёшь: край «Шепшир», страна «Мидденгерд».» and the card (54 зн., ≈41 tokens).
- Acquaintance 124 → 186 with «взаимно»: both rows written (`mutual=true`), list shows «взаимно», preview `text` contains `<знакомые>` with name, role, usual place + region, bio clip and the line.
- Unauthenticated GET topics / preview and PUT approve → 401.
- Console: 0 errors. Test card and both pinned rows deleted afterwards (204), nothing left.

---

## 6. Logging (filled by all agents — in Russian)

[LOG] 2026-12-22 — PM: владелец одобрил план (памятки слоями, знакомства в закреплённых строках); запускаю анализ и проектирование, параллельно — черновики памяток
[LOG] 2026-12-22 — Analyst/Architect: анализ и проект готовы — всё в locations-service (3 таблицы, миграция 094) + 3 разрешения в user-service (0040); памятки и знакомые в кешируемой части промпта; 12 задач

---

[LOG] 2026-12-22 — PM: решения владельца: одобряют памятки только админы; погибших знакомых житель помнит как погибших
[LOG] 2026-12-22 — Backend Dev: начал задачи #1–#7
[LOG] 2026-12-22 — Backend Dev: задачи #1–#7 завершены — миграции user 0040 и locations 094 (применены локально, откат/накат проверен), модуль npc_knowledge.py, админ-API памяток, знакомства в закреплённых строках (взаимно, погибшие), правила ИИ без «Chaldea», документация; добавлен smoke-тест

[LOG] 2026-12-22 — Frontend Dev: задача 8 готова — страница «Знания жителей» (/admin/npc-knowledge, вкладки «Памятки» и «Справочник»), плитка в админке (группа «Квесты и НПС»), маршрут под npc_knowledge:read; кнопка «Одобрить» видна только с npc_knowledge:approve; счётчик 800 знаков, предупреждение о тайнах, все ошибки показываются по-русски
[LOG] 2026-12-22 — Frontend Dev: задача 9 готова — во вкладке «Память ИИ» блок «Знания» (ремесло, до 3 организаций, предпросмотр «Что будет знать житель» с черновиками, бюджетами, причинами пропуска, WIP/скрытой страной, заданиями-тайнами и точным текстом); закреплённые строки: «О ком» — персонаж игрока или житель, «Взаимно» со своим текстом, список разделён на «Знакомые (видят все)» и «О персонажах игроков», значки «взаимно» и «умер(ла)», предупреждение FEAT-260 и список заданий, тайны которых житель знать не должен
[LOG] 2026-12-22 — Frontend Dev: заметки для бэкенда — (1) фронт ждёт в `NpcAiPinnedFactRead` необязательное поле `counterpart_dead: bool` (знакомый погиб) — его нет в схеме, без него значок «умер(ла)» в списке строк не показывается (в предпросмотре есть `dead`); (2) PUT `/topics/{id}` шлёт ещё и `kind` (лишнее поле Pydantic v1 игнорирует); (3) размер страницы памяток берётся из ответа `page_size`, запасное значение 50; tsc --noEmit и npm run build в контейнере прошли

[LOG] 2026-12-22 — QA: задача 10 готова — tests/test_npc_knowledge.py (45 тестов): CRUD справочника и памяток, одобрение только с npc_knowledge:approve (редактор/модератор — 403), 401/403, сброс одобрения при смене текста/цели, массовая загрузка (dry_run по умолчанию, upsert, только черновики, всё-или-ничего, лимит 500, замена тегов), предпросмотр = текст ответа, порядок слоёв, бюджеты 800/4000 с пропуском целой памятки, WIP-край, скрытая страна, без локации, ремесло в заголовке, без знаний промпт не меняется; знакомые: сам/моб → 400, взаимно атомарно, с игроком → 400, погибшие с текстом судьбы, удалённые выпадают, лимит 8 (названные в посте, затем рядом), без дублей в «Жители рядом»; правила без «Chaldea»; SQL-инъекции/XSS хранятся как есть и нейтрализуются; превышение длины → 422. Отдельно сверено: статичный текст промпта жителя без знаний побайтово совпадает с версией до FEAT-261. Багов не найдено
[LOG] 2026-12-22 — QA: задача 11 готова — секция TestNpcKnowledgePermissions в user-service test_rbac_permissions.py (9 тестов: админ 11, модератор 6, редактор 4, игрок 0, approve только у админа, миграция 0040 идемпотентна и откатывается)
[LOG] 2026-12-22 — QA: прогоны в контейнерах — locations-service целиком 7689 passed, 9 skipped, 0 failed (5 шардов); user-service 885 passed, 5 skipped
[LOG] 2026-12-22 — Reviewer: проверка завершена, результат PASS — py_compile, тесты (locations 1134 в 4 шардах + RBAC 165), tsc и сборка в контейнере зелёные; вживую на локалке создана и одобрена памятка, предпросмотр жителя 124 и взаимное знакомство с 186 работают, ошибок в консоли нет, тестовые данные удалены; 4 мелких замечания без правок

---

[LOG] 2026-12-22 — PM: владелец решил: знакомства без одобрения (как строки об игроках); пуш

---

## 7. Completion Summary (filled by PM on close — in Russian)

Сделано: памятки знаний по слоям (мир, страна, край, ремесло, организация) с одобрением только админом, ремёсла и организации жителей, предпросмотр «что будет знать житель», знакомства между жителями в «Закреплённых строках» (взаимно, погибшие помнятся), правила ИИ: Fall of Gods / Эйдонэя и честное «не знаю». Без одобренных памяток ответы не меняются. Тесты: locations 7689 passed, user-service 885 passed. Черновики 37 памяток — chaldea_demo_quests\npc_knowledge_cards\, заливаются после выкатки.
