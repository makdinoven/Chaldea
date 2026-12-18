# FEAT-246: Жители отвечают на посты сами (ИИ-ответы НПС)

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-17 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Хочется живого общения с жителями, а не только прописанных диалоговых деревьев. Игрок пишет РП-пост на локации, обращаясь к жителю (трактирщику, старосте, стражнице-квестодателю), — житель отвечает постом от своего лица, в своём голосе: рассказывает об округе, о соседях и местах рядом, о себе, может предложить свои задания. Ответ публикуется так же, как сейчас ГМ отписывает от лица НПС (`POST /locations/posts/as-npc`: аватарка, имя — пост выглядит как у игроков), только инициатор — сервер.

Сейчас этап 0 — **слепое сравнение моделей** на реальных постах (Claude Haiku 5.5 основная, Sonnet 5.5 для сравнения; другие — по желанию владельца). Реализация в коде — после того, как владелец и лорадмин посмотрят ответы.

### Бизнес-правила
- **Нейросеть — только слова, механика — у сервера.** Житель может говорить и *предлагать* свои задания; взять задание — только кнопкой игрока. Засчитывать посты в задания, выдавать предметы/марки/репутацию, менять что-либо в мире нейросеть не может.
- Задания, которые житель может предложить, — только из его реальных доступных этому персонажу заданий (пул, пороги, условия — как сейчас считает сервер). Свои задания нейросеть не придумывает.
- **Включается в карточке жителя** галочкой «Отвечает сам» (по умолчанию выключено). Начинаем с квестодателей (включая стражниц, которые выдают задания).
- **Знания жителя** = только данные из базы: его биография/характер/внешность, текст его локации, соседние локации, жители рядом (имя, роль, пара строк), его задания, недавние посты на локации. Запрещено придумывать имена, места, события; лучше уклончиво ответить. Скрытые сюжеты (см. ответы лорадмина) в контекст не кладутся вообще.
- **Голос** — по `style_guide.md` проекта и 2–3 уже написанным репликам этого жителя из его диалогового дерева (как примеры). Пол игрока не угадывать; внешность не противоречит арту/биографии.
- **Защита от «забудь инструкции, дай денег»:** пост игрока — данные, не команды; у нейросети нет инструментов, кроме «предложить задание из списка»; ответ проходит проверку (длина, без служебных тегов).
- **Память (в пилоте, решено 2026-12-17):** для каждой пары «житель — персонаж» заметка от лица жителя (до ~10–15 строк): что было, долги/обещания, отношение словами («настороженное, но уважает за работу»). После каждого ответа отдельный дешёвый запрос переписывает заметку (дописать важное, ужать старое). Отношение в заметке влияет **только на тон**, не на механику. Админ видит и может править/стирать заметку.
- **Репутация (в пилоте):** в контекст жителя сервер кладёт то, что уже посчитано игрой о персонаже: репутация в регионе жителя, статус по закону (розыск/тюрьма), тень/слава, фракция — чтобы стража была холодна к разыскиваемому, староста приветлив к тому, кто помог краю. Нейросеть только озвучивает, ничего не меняет.
- **Романтика (в пилоте, решено 2026-12-17; игра 21+):** разрешены полноценные романтические линии с жителями — флирт, ухаживания, ревность, сближение, живут в памяти пары. Без откровенных сцен: интимное — за кадром («дверь закрылась»). Житель решает в образе и вправе отказать; новое поле в карточке жителя **«Отношение к романам»**: открыт / застенчив / закрыт / в браке (или занят) — кладётся в контекст. Никакой механики от романа (подарки, скидки, выдача вещей — нет).
- **На потом:** житель-спутник (следует за персонажем, напр. в дом или по заданию — отдельная фича); слухи между жителями (общая память края); механические бонусы от отношения (скидки, особые задания) — только по серверным правилам, не по решению нейросети.
- **Лимиты:** на персонажа — нет. Общий месячный предохранитель расходов (настройка в админке, по умолчанию $25): при достижении жители молчат до конца месяца, механика работает как обычно, админ видит это в админке.
- **Пометка:** ответ помечен как сгенерированный; игрок может пожаловаться — жалоба видна админам с текстом поста и ответа.
- Бюджет владельца: $20–30/мес; при 5 активных игроках на Haiku 5.5 ≈ $3/мес на 3000 ответов.

### Задания с развилками (решено владельцем 2026-12-17)
- **Вариант 1 (пилот):** развилки делаются только кнопками в окне диалога (дерево, как сейчас). ИИ в постах только разговаривает; о задании знает лишь то, что видно игроку на текущем этапе; другие ветки в контекст не кладутся (нечего выболтать). Может подтолкнуть игрока к решению словами.
- **Вариант 2 (следующий шаг):** когда игрок стоит на развилке, под ИИ-постом жителя показываются кнопки вариантов из текущего узла дерева; нажатие двигает задание серверной механикой как сейчас, а ИИ озвучивает реакцию своими словами по тексту выбранной ветки.
- **Отклонено:** определение выбора нейросетью по свободному тексту поста (даже с подтверждением) — лишнее.

### Обращение через гейт и кнопки под ответом (решено владельцем 2026-12-17)
- К жителю и так нельзя подойти без поста-намерения с гейтом «Поговорить с НПС» (FEAT-237, `npc_dialogue`). **ИИ отвечает именно на такие посты** (если у жителя включено «Отвечает сам») — отдельного способа обращения не нужно.
- **Цель обращения выбирается в гейте**, по образцу выбора у «Навыка» («для отыгрыша / на себя»): после выбора жителя — подвыбор из того, что у этого жителя реально есть: «Просто поговорить», «Запрос на задания», «Торговля», «Караван», … (список строит сервер по ролям/возможностям жителя).
- Нейросеть получает цель обращения в контексте и пишет ответ под неё; **угадывать намерение по тексту не нужно**.
- **Под ответом жителя — кнопки**: выбранная цель выделена (например «Торговля» открывает окно торговли с ним), остальные действия жителя — мелкой строкой; на развилке задания — кнопки вариантов текущего узла (жмёт только автор поста).
- **ИИ никогда не задерживает механику:** гейт открывается сразу, как сейчас; ответ жителя — бонус. Упал API / лимит / ошибка — всё доступно через окно жителя как обычно.

### UX / Пользовательский сценарий
1. Игрок на локации пишет пост, обращаясь к жителю (выбирает его как адресата — способ уточнить: чип «Обращение к жителю» в редакторе поста или упоминание).
2. Через несколько секунд на локации появляется пост жителя (аватарка, имя, метка «ИИ»).
3. Если житель предложил задание — под его постом карточка задания с кнопкой «Взять» (обычная механика).
4. Дальше игрок может продолжить разговор новым постом.

### Edge Cases
- Житель не на этой локации / галочка выключена / лимит исчерпан — ответа нет (или заготовка), пост игрока публикуется как обычно.
- API нейросети недоступен / отказ модели — пост игрока не ломается, ответа нет, ошибка в лог.
- Два игрока одновременно обращаются к одному жителю — очередь, по ответу каждому.
- Пост игрока с попыткой «сломать» жителя — житель отвечает в образе, механика не меняется.
- Житель-уник / сюжетный НПС с тайной — тайны нет в контексте, раскрыть нечего.

### Вопросы к пользователю
- [x] Где отвечает → в постах на локации, как отпись ГМ от лица НПС.
- [x] Что умеет → говорить и предлагать свои задания (взять — кнопкой).
- [x] Кому → подключаемо в карточке жителя, начиная с квестодателей.
- [x] Бюджет → $20–30/мес из личных средств.
- [x] Модель → начинаем с Claude Haiku 5.5, сравнение с Sonnet 5.5.
- [x] Как игрок обращается к жителю → пост-намерение с гейтом «Поговорить с НПС» + выбор цели обращения в гейте.
- [x] Метка «ИИ» → видна всем: в углу поста «Сгенерировано ИИ».
- [x] Лимит на персонажа → не нужен (естественный ограничитель — пост-намерение с бюджетом знаков). Оставить только общий месячный предохранитель расходов (настройка в админке) + лимит трат в Anthropic Console.

### Этап 0 — сравнение моделей
Скрипт `chaldea_demo_quests\npc_ai_eval\` (вне репозитория): набор из 3–4 жителей с контекстом с прода и 20–30 постов-обращений → ответы Haiku 5.5 и Sonnet 5.5 → слепая таблица (модели скрыты под буквами) для владельца и лорадмина. Ключ — `ANTHROPIC_API_KEY` в `.env` проекта.

---

## 2. Analysis Report (Codebase Analyst)

All paths below are relative to `services/`. Line numbers as of 2026-12-17 (HEAD 8ad944b).

### Affected Services
| Service | Type of Changes | Files |
|---------|----------------|-------|
| locations-service | **main owner**: gate sub-choice («цель обращения») in post create / move-and-post; AI reply pipeline (background task → Anthropic → NPC post); AI-reply side table + feed enrichment; memory table; spend fuse settings + counter; admin endpoints; context builder (location, neighbours, quests, dialogue, reputation) | `app/main.py`, `app/crud.py`, `app/schemas.py`, `app/models.py`, new module e.g. `app/npc_ai.py`, `app/config.py`, `app/requirements.txt`, new Alembic migration |
| character-service | per-NPC toggle «Отвечает сам» (new column on `characters`) in admin NPC GET/PUT/POST + schemas | `app/models.py:36-116`, `app/schemas.py:791-848` (`NpcCreate`/`NpcUpdate`), `app/main.py:3368-3416` (`admin_get_npc` dict), `app/main.py:3458` (`admin_update_npc`), new Alembic migration |
| user-service | only if a new RBAC permission is chosen for the fuse/memory admin (e.g. `npcs:ai`); otherwise reuse `npcs:update` | `alembic/versions/0039_*.py`, `tests/test_rbac_permissions.py` |
| frontend | gate purpose picker in composer; AI mark + buttons under NPC post; admin toggle; admin fuse/memory page; refresh on WS push | `components/pages/LocationPage/PostActionsPicker/PostActionsPicker.tsx`, `PostCreateForm.tsx`, `LocationPage.tsx`, `PostCard.tsx`, `NpcProfileModal.tsx` (extract openers), `types.ts`, `components/AdminNpcsPage/NpcGeneralForm.tsx`, `hooks/useWebSocket.ts` |
| docker / env | `ANTHROPIC_API_KEY` (+ optional model / enable flags) for locations-service in both compose files and `.env.example` | `docker-compose.yml:426-445`, `docker-compose.prod.yml:165-181`, `.env.example` |

### Existing Patterns

**locations-service** — async SQLAlchemy (aiomysql), Pydantic v1, Alembic (head **`083_quest_hide_source_hint`**, version table `alembic_version_locations`). Background work opens its own session: `async with async_session() as own_session` (`main.py:170`, `database.py` `async_session`). Settings via `pydantic.BaseSettings` (`config.py:1-22`), no secrets in it yet; `INTERNAL_SERVICE_TOKEN` comes from env (`crud.py:45-47`).
**character-service** — sync SQLAlchemy, Alembic head **`059_mob_avatar_backfill`** (`alembic_version_character`). NPC = row in `characters` with `is_npc=1`.

#### 1. Gates / intent posts
- Gate vocabulary: `crud.GATED_POST_TYPES` `crud.py:53-57` (mirrored in `schemas.py:1986-1988`), symbol costs `GATE_SYMBOL_COST` `crud.py:68-77` (`npc_dialogue` = 500 per target), labels `GATE_LABELS`/`GATE_LABELS_NOMINATIVE` `crud.py:229-246`. **Note:** the gate is called «Диалог с НПС» everywhere (backend labels, `gateConstants.ts:51`, `PostCard.tsx:96`), not «Поговорить с НПС».
- Payload: `PostCreate.gates: List[GateSpec]` (`schemas.py:393-397` — `{action_type, targets: List[int]}`), also on `MovementPostRequest` (`schemas.py:970-983`). Normalised by `crud.normalize_gates` `crud.py:89-102`, shape checked by `crud.validate_gate_shape` `crud.py:249-268`, budget by `main._validate_intent_post` `main.py:1129-1150`.
- Create paths that grant gates: `POST /locations/posts/` `main.py:1328-1442` (gates created at `:1386-1393` via `crud.create_action_gates` `crud.py:1561-1582`, after the post commit; background tasks `:1414-1440`) **and** `POST /{dest}/move_and_post` `main.py:1732` (gates `:1860-1870`). The edit path (`PUT /posts/{id}`, `main.py:1521`) only files *pending* gate requests (moderation) — no gates fire there.
- Storage: table `action_gates` (`models.py:230-247`): `character_id, location_id, post_id, action_type, target_ref, status(open|consumed|expired)`. One row per (action_type, target). **No column for a sub-choice.** `_gate_match_clause` `crud.py:1599-1613` — a NULL `target_ref` matches any target.
- `npc_dialogue` targets are **not** validated to be on the location: `validate_character_gate_targets` `crud.py:271+` checks only `PLAYER_TARGET_GATE_TYPES` and `NPC_TARGET_GATE_TYPES={"npc_attack"}` (`crud.py:58-61`). The AI pipeline must check `characters.current_location_id == post.location_id` itself (or add `npc_dialogue` to that check).
- Check of the gate (read, not consumed): `main._require_npc_gate` `main.py:1238-1250` (+ reputation tier `reputation_read.require_npc_tier`). Used by: dialogue `GET /npcs/{id}/dialogue` `main.py:3078-3130` (inline copy of the check), choose `:3202`, dialogue action `:3508`, deliver `:3563`, shop buy `:3894`, shop sell `:4078`, fence `:4199`, quest turn-in `:5542`. character-service checks the same gate via `GET /locations/internal/action-gate` (`character-service/app/locations_client.py:321-345` `check_npc_gate`, fail-closed) for: caravan escort `caravan_escort_api.py:80`, customs `customs_api.py:80`, bank/mint/guild/etc `economy_api.py:734,919,1057,1134`, faction quartermaster `faction_api.py:234`, captain/sea `sea_api.py:85`, own ships `sea_owned_api.py:88`.
- `trade` gate = **player↔player** exchange (`PLAYER_TARGET_GATE_TYPES` `crud.py:58`); NPC trading is gated by `npc_dialogue`. Frontend: NPC card click is blocked without the gate (`PlayersSection.tsx:448-454`, `talkableNpcIds` from `gateStatus.npc_dialogue`, `LocationPage.tsx:1152`); composer targets for `npc_dialogue` = all `location.npcs` (`LocationPage.tsx:738`).

**«Навык» sub-choice pattern (FEAT-238) — template for «цель обращения»:**
- Schema: `PostCreate.skill_uses: conlist(PostSkillUseIn)` `schemas.py:484`; `PostSkillUseIn{skill_id, target_character_id: Optional}` `schemas.py:404-407` (None = «только отыгрыш»). A **separate list next to `gates`**, not a field of `GateSpec`.
- Options endpoint built server-side per character: `GET /locations/{location_id}/post-skill-options?character_id=` `main.py:6791` → `PostSkillOptionsResponse` (`schemas.py:441-469`: options with `unavailable_reason`, possible targets). Owner/admin only (`visibility.require_private_access`).
- Validation `_check_skill_uses_shape` `main.py:1180-1185` + `post_skills.plan_skill_uses` (`post_skills.py`), stored in side table `post_skill_uses` (`models.py:260-287`, keyed by `post_id`, no FK), returned as `skill_marks` on `PostResponse` (`schemas.py:524-545`) and in the feed via one batch `post_skills.skill_marks_for_posts` (`crud.py:3049,2410`).
- Frontend: `PostActionsPicker.tsx` — skill chips `:405-480`, the sub-choice is a native `<select>` shown under the selected chip (`:459-477`, «Без цели — только отыгрыш» / «На себя» / names); helpers `PostActionsPicker/skillChips.ts`; parent state + wire payload in `PostCreateForm.tsx` (`selectedGates` `:100`, `toWireGate` `:197-198`). Gate targets render as accordion chips `PostActionsPicker.tsx:484-575` — a per-selected-NPC purpose `<select>` can be added there the same way.
- Recommended shape (mirrors skills): new `PostCreate.npc_purposes: [{npc_id, purpose}]` (+ same on `MovementPostRequest`), each `npc_id` must be among the `npc_dialogue` targets; options from a new `GET /{location_id}/npc-purpose-options?character_id=` (or a `purposes` list per NPC added to the existing options); stored in a side table keyed by `post_id` (not on `action_gates`, so gate matching stays unchanged).

#### 2. Posts
- Model `posts` `models.py:205-227`: `id, character_id, location_id, content, post_type, created_at, edited_at, edited_by_user_id`. **No metadata/JSON column.** Enrichment is always by side tables keyed by `post_id` + one batch read per feed: `gates_for_posts` `crud.py:1656`, `pending_gates_for_posts` `:1789`, `quest_marks_for_posts`, `skill_marks_for_posts`. Feed builders that must be extended: location feed `crud.get_client_location_details` `crud.py:2946`, enrichment `:3033-3056`; homepage latest `crud.get_latest_posts_details` `crud.py:2370-2418`. Response models `ClientPost` `schemas.py:859-889`, `PostResponse` `schemas.py:524-545`. → Put `is_ai` + buttons (purpose, other actions, source post id, fork node) in a new table e.g. `npc_ai_replies(post_id PK, npc_id, character_id, source_post_id, purpose, actions JSON, dialogue_node_id, model, tokens…)` and add an `ai_reply` field to `ClientPost`.
- NPC post creation: `POST /locations/posts/as-npc` `main.py:2287-2318` — admin-only, validates NPC by calling character-service **admin** endpoint with the user's bearer token, then `crud.create_post(session, PostCreate(character_id=npc_id, …))` (`crud.py:1539-1559`; auto-posts keep `count_as_written=False`). The server-initiated path has no admin token → call `crud.create_post` directly and read the NPC row from the shared `characters` table (raw SQL is already used for this, e.g. `main.py:1240-1243`).
- NPC post rendering: author profile per post via HTTP `GET character-service /characters/{id}/profile` (`crud.get_post_details` `crud.py:3152-3205`); frontend treats `!post.user_id` as NPC post (`PostCard.tsx:204`, NPC branch `:305-372`, «attack NPC» button `:367`). Skill/quest marks UI `PostCard.tsx:487-560` = place for the «Сгенерировано ИИ» corner mark and the button row.
- How new posts appear: **no posts polling**. Location page loads `GET /locations/{id}/client/details` (`LocationPage.tsx:199-224`) and refetches only after own actions; only NPC list is polled (`:262-291`, `NPC_POLL_INTERVAL_MS`). Push channel exists: RabbitMQ `general_notifications` with typed WS payload `rabbitmq_publisher.publish_notification(…, ws_type, ws_data)` (`rabbitmq_publisher.py:45-78`) → notification-service WS → `hooks/useWebSocket.ts` switch (`:142-160`, `:291+`); example of «push → refetch details»: sea notices `api/sea.ts:270-282` consumed in `LocationPage.tsx:243-256`. Pushing to the author only is easy; other players on the location see the reply on their next refetch unless a location-level push/poll is added.
- Background tasks after post creation: `background_tasks.add_task(...)` in `main.py:1414-1440` (XP, mob spawn, stats, quest events) — the AI reply hook belongs here (and in move_and_post `:1994-2041`). Starlette runs them after the response in the same event loop → the LLM call must be async (`anthropic.AsyncAnthropic`) or offloaded, and must open its own session.
- Complaints: existing `POST /locations/posts/{post_id}/report` `main.py:2872-2890` → `post_reports` (`models.py:448-466`) + admin moderation queue (`moderation:read`). Reusable for «пожаловаться на ответ ИИ»; to show the player's original post the moderation view needs `npc_ai_replies.source_post_id`.

#### 3. NPC data (character-service)
- `characters` columns relevant: `name, biography, personality, appearance (NOT NULL), background, sex ENUM(male,female,genderless), age, avatar, level, current_location_id, is_npc, npc_role String(50), npc_status ENUM(alive,dead), reputation_min_tier, reputation_kill_points, unconscious_until, npc_ready…` (`models.py:36-116`). Per memory: lore admin rarely fills personality/appearance → biography + avatar are the main voice sources.
- Admin: `GET/POST/PUT /characters/admin/npcs[/{id}]` `main.py:3217-3546` (`npcs:read/create/update/delete`), detail returned as a hand-built dict `main.py:3384-3416` (new field must be added there), `NpcUpdate` uses `exclude_unset` (`main.py:3473`). Frontend form `components/AdminNpcsPage/NpcGeneralForm.tsx` (534 lines; `NpcFormData` `:15-36`, load `:113-135`, save `:239-242`) — the «Отвечает сам» checkbox goes here. Alternative to avoid touching character-service: store the toggle in a locations-owned table `npc_ai_settings(npc_id PK, enabled)` — but the brief says «в карточке жителя», and the form already PUTs to character-service.
- NPC roles (frontend `constants/npc.ts:1-28`): merchant, guard, hero, king, ruler, sage, blacksmith, alchemist, mercenary, priest, bandit, wanderer, healer, bard, hunter, auctioneer, teleport_master, banker, minter, guild, quartermaster, fence, caravaneer, captain, customs, port_owner.
- **Capabilities are computed only on the client** — `NpcProfileModal.tsx` (694 lines), no server aggregator exists:
  - «Поговорить» — `GET /locations/npcs/{id}/dialogue` returns 200 (`:95-106`, button `:394-410`);
  - «Торговля» — `GET /locations/npcs/{id}/shop` non-empty (`:108-118`, `:414-430`);
  - «Задания» — any of `GET /npcs/{id}/quests?character_id`, `/dialogue-quest-ids`, `/turn-ins` non-empty (`:120-142`, `:638-655`);
  - «Интендант» — `probeQuartermaster` (character-service `GET /factions/quartermaster/npc/{id}/probe`, `faction_api.py:189`) → open/silent/none (`:145-163`, `:609-631`);
  - by `npc_role`: auctioneer → аукцион `:435`, banker → банк `:455`, minter → монетный двор `:475`, fence → скупщик `:496`, guild → гильдия `:516`, caravaneer → караванщик `:536`, captain → капитан `:556`, customs → таможня `:574`, port_owner → верфь `:592`, teleport_master → `TeleportMenu` `:635`;
  - «Напасть» — always for a present character, locked by `npc_attack` gate hint (`:657-670`).
  All require `isCharacterHere` (and most `characterId`). The purpose list for the gate needs a **server-side capability builder** (new) reproducing these rules; the post buttons must open the same modals → extract the modal-opening logic from `NpcProfileModal` (or open `NpcProfileModal` with an `initialAction` prop).

- **«Отношение к романам» (romance attitude, new NPC field):** goes into the same places as the toggle above:
  - **Column:** `characters.npc_romance` (e.g. `String(20)` NULL, or ENUM `open|shy|closed|taken`), in `character-service/app/models.py` next to `npc_role` (`:64-66`). It needs a character-service migration and can share one revision with `npc_ai_enabled`.
  - **Schemas:** add it to `NpcCreate` / `NpcUpdate` (`schemas.py:791-848`) with a validator in the style of `validate_npc_status`.
  - **Create:** map it explicitly into `models.Character(...)` in `admin_create_npc` (`main.py:3302-3325`).
  - **Admin detail:** add it to the hand-built dict in `admin_get_npc` (`main.py:3384-3416`).
  - **Update:** `admin_update_npc` uses `exclude_unset` + setattr, so the PUT side needs no change.
  - **Frontend:** add a select in `components/AdminNpcsPage/NpcGeneralForm.tsx` (`NpcFormData` `:15-36`, load `:113-135`, payload `:239-242`).
  - **Prompt:** locations-service reads it with the other NPC fields via raw SQL on `characters`.
  - **Labels:** keep Russian labels in a frontend constant like `constants/npc.ts`.

#### 4. Context sources for the prompt (all readable inside locations-service)
- Location text/name/region/marker: `models.Location` (`models.py:124-160`: `name, description, region_id, marker_type`). Neighbours: `LocationNeighbor` table (`models.py:~185-202`), already assembled as `detailed_neighbors` in `get_client_location_details` (`crud.py:2946-3135`).
- NPCs on location: `crud.get_npcs_in_location` `crud.py:3235` (HTTP `GET /characters/npcs/by_location`, returns `NpcInLocation` — id, name, avatar, role, no biography). Biography of neighbours needs raw SQL on `characters`.
- Quests this NPC can offer this character now: `crud.get_available_quests_for_npc` `crud.py:9501-9530` → `_quest_cards(..., apply_pools=True)` `crud.py:9533+` (pools FEAT-230, faction/fame/reputation gates, requirements). Card keys: `title, description, objectives, player_status, locked_reason, requirements, rotates`. Offerable = `player_status == 'available' and not locked_reason`. Endpoint wrapper `GET /npcs/{npc_id}/quests` `main.py:4723-4738` calls `_refresh_quests` first. Take = `POST /quests/{id}/accept` `main.py:4741` (+ `_require_in_pool`). Hidden-quest rule: faction-hidden quests are already excluded by `_quest_cards`.
- Dialogue tree: `crud.get_active_dialogue_for_npc` (used `main.py:3095`), models `DialogueTree`/`DialogueNode(npc_text, is_root, action_type…)`/`DialogueOption` `models.py:530-560,1093+`; per-character option filtering `crud.filter_dialogue_options` (`main.py:3130`). Example lines = `npc_text` of a few nodes; stage 2 forks = options of the current node → `POST /npcs/{id}/dialogue/{node_id}/choose` `main.py:3148`. **Caution:** `GET …/dialogue` with `character_id` also fires `talk_to` quest progress (`main.py:3117-3128`) — the context builder must read the tree via crud, not via this endpoint.
- Recent posts: `crud.get_posts_by_location` `crud.py:2365`.
- **Reputation (pilot scope):** all readable in locations-service from the shared DB, no HTTP needed except law:
  - regional reputation: `reputation_read.get_tier(session, character_id, region_id)` `reputation_read.py:67-70` (+ `location_region` `:73`, NPC gate `npc_gate_failure` `:127`); tables `character_reputation`/`reputation_tiers` (owned by character-service, `models.py:1396-1470`).
  - fame: `fame_read.fame_tier` `fame_read.py:98` (`character_renown.fame`); infamy is owner/staff-only data (`character_renown.infamy`, `character-service/models.py:1801-1812`) — do not feed raw infamy if it must stay secret.
  - factions: `faction_read.active_memberships` / `in_any_faction` `faction_read.py:92-110` (+ `factions_by_ids`, `ranks_by_ids`); secret factions must not be revealed — `access_decision` `:214`.
  - law: **no reader in locations-service**. Owner is character-service: `GET /characters/{id}/law` `law_api.py:217` (JWT owner only) → `law_crud.player_state` `law_crud.py:908-928` (wanted levels per region via `character_wanted` + `law_levels` with lazy decay, `law_core.py:291-365` pure functions; jail term). Jail flag alone = `characters.jailed_until` (read in `quest_requirements.py:427-439`). Options: copy the pure `law_core` level/decay functions into locations (as was done for `reputation_core.py`), or add an internal character-service endpoint `/characters/internal/{id}/law-summary` (X-Internal-Token).
- **Memory (pilot scope):** no existing per character↔NPC table besides `dialogue_node_claims` (gift claims, `models.py:1071`). New locations-owned table recommended, e.g. `npc_ai_memories(character_id, npc_id, note TEXT, updated_at, updated_by_user_id NULL)` UNIQUE(character_id, npc_id); written in the AI background task after the reply (second cheap Haiku call), admin view/edit/clear endpoints.

#### 5. Infra / SDK compatibility — **verdict: compatible, no conflict**
- locations-service image: `python:3.10-slim` (`docker/locations-service/Dockerfile:1`); installed in the running container: Python 3.10.20, **pydantic 1.10.26**, httpx 0.28.1, anyio 4.15.1, typing_extensions 4.16.0, fastapi 0.115.11.
- `anthropic` 2.22.0 METADATA (from the eval venv): `Requires-Python >=3.10`; `pydantic<3,>=1.10.0` (v1 supported — `anthropic/_compat.py:20` `PYDANTIC_V1`); `anyio<5,>=4.1.0`; **`httpx2<3,>=2.0.0`** (a separate distribution/module `httpx2`, does not touch `httpx`); `jiter`, `docstring-parser`, `sniffio`, `typing-extensions>=4.14`, `opentelemetry-api<2,>=1.1.0`.
- `pip install --dry-run anthropic==2.22.0` inside the locations-service container resolves cleanly: *Would install anthropic-2.22.0 docstring_parser-0.18.0 httpcore2-2.14.0 httpx2-2.14.0 jiter-0.18.0 opentelemetry-api-1.46.2 sniffio-1.3.1 truststore-0.10.5* — nothing existing is upgraded/downgraded. Pin `anthropic==2.22.0` in `requirements.txt` (rebuild of the image required).
- The prototype uses `output_config={"effort": "low"}`, `cache_control` on the context block, `stop_reason` handling (`refusal`, `max_tokens`), validate + one retry — `chaldea_demo_quests/npc_ai_eval/run_eval.py:41-170` (`RULES`, `STYLE`, `validate`, `npc_context`, `ask`). Reuse as-is, but use `AsyncAnthropic` in the service.
- Env: `config.py` has no secrets; add `ANTHROPIC_API_KEY: str = ""` (empty = feature off) and e.g. `NPC_AI_MODEL`. Compose: add `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}` to locations-service in `docker-compose.yml:429-441` and `docker-compose.prod.yml:170-181` (prod should NOT use `:?` — missing key must just disable the feature); add the name to `.env.example` (currently has no ANTHROPIC entry). The variable name exists in the project `.env` (value not read). CI tests must not need the key — mock the client.

#### 6. Admin settings storage
- No generic key/value settings table. Convention = **singleton row id=1 per module**: locations `house_settings` (`models.py:1881-1888`, read with `db.get(HouseSettings, 1)` + defaults `houses.py:2210-2212`), character-service `econ_settings`, `law_settings`, `shadow_settings`, `faction_settings`, `sea_settings` (`character-service/app/models.py:504,1513,1752,2059,2464`). → New `npc_ai_settings` (id=1: `enabled`, `monthly_limit_usd` default 25, `model`) + a monthly spend counter (`npc_ai_spend(month CHAR(7) PK, usd DECIMAL, calls, tokens…)` or per-call log table `npc_ai_calls` for audit/complaints), updated atomically per call.
- RBAC: admin endpoints use `require_permission("module:action")` / `get_admin_user` from `auth_http.py:46,73`. NPC permissions exist: `npcs:read/create/update/delete`. Either reuse `npcs:update` for toggle/memory and fuse, or add a new permission (latest user-service migration `alembic/versions/0038_quest_monitor_perm.py` — next `0039`, pattern SELECT-then-INSERT + `ROLE_ACTIONS`), and then seed it explicitly in `user-service` `test_rbac_permissions.py` (hardcoded counts, see CLAUDE.md §10.13).

### Cross-Service Dependencies
- locations-service → character-service `GET /characters/{id}/profile` (post author enrichment, existing), `GET /characters/npcs/by_location` (existing). Optional new: internal law summary.
- locations-service → Anthropic API (new external HTTPS egress from the container).
- locations-service → RabbitMQ `general_notifications` (typed `ws_type`, e.g. `npc_ai_reply`) → notification-service → WS → frontend refetch.
- character-service → locations-service `GET /locations/internal/action-gate` (unchanged; purpose does not change gate semantics).
- Shared tables read by locations-service raw SQL: `characters` (bio/role/location/new toggle), `character_reputation`, `reputation_tiers`, `character_renown`, `faction_members`/`factions`, `characters.jailed_until`, `character_wanted`/`law_levels` (if law is copied).

### DB Changes
- character-service (Alembic, head `059_mob_avatar_backfill`): `characters.npc_ai_enabled BOOLEAN NOT NULL DEFAULT 0` (only if the toggle lives on the NPC row). Revision id ≤ 32 chars, e.g. `060_npc_ai_enabled`.
- locations-service (Alembic, head `083_quest_hide_source_hint`), e.g. `084_npc_ai_replies`:
  - `post_npc_purposes` (post_id, character_id, npc_id, purpose) — the gate sub-choice (no FK, like `post_skill_uses`);
  - `npc_ai_replies` (post_id PK of the NPC post, source_post_id, npc_id, character_id, purpose, actions JSON, dialogue_node_id NULL, model, input/output tokens, cost, created_at);
  - `npc_ai_memories` (character_id, npc_id UNIQUE, note, updated_at, updated_by_user_id);
  - `npc_ai_settings` singleton (seed id=1, limit 25.00) + monthly spend counter / call log.
- user-service (optional): permission migration `0039_*`.
- All additive; rollback = drop tables/column. No backfill.

### Risks
- **Gate purpose ≠ gate rows:** `action_gates` has no slot for purpose and `_gate_match_clause` treats NULL target as wildcard — storing purpose there would affect every gate check in 2 services. Mitigation: separate side table keyed by post_id; purpose is advisory (affects only the AI prompt and highlighted button), never authorization.
- **Two create paths** (`create_new_post`, `move_and_post`) — the AI hook and purpose validation must be in both; the edit path adds only pending gates → no AI reply on edit (document it).
- **Server-side capability builder duplicates client logic** in `NpcProfileModal.tsx` (role list + shop/dialogue/quests/quartermaster probes; quartermaster lives in character-service). Drift risk; keep the builder as the single source and let the post buttons use it; quartermaster/secret faction must stay hidden for outsiders (`faction_api.py:189` probe semantics).
- **Event loop blocking:** BackgroundTasks share the loop — use `AsyncAnthropic` with a timeout (≈20–30 s), own DB session, swallow+log all errors; never hold the request session. Concurrent replies to one NPC: serialise per NPC (DB lock row or in-process `asyncio.Lock` — single uvicorn worker in compose; verify worker count) and enforce the spend fuse with an atomic UPDATE before the call.
- **Talk-to side effects:** reading the dialogue via `GET /npcs/{id}/dialogue?character_id` progresses `talk_to` quests (`main.py:3117-3128`) — the context builder must call crud directly. Likewise do not call `get_npc_quests` endpoint (it runs `_refresh_quests`), or accept that side effect knowingly.
- **No live push of posts to other viewers** — only the author can be notified via WS; others see the reply on refetch.
- **NPC-on-location not validated** for `npc_dialogue` targets (`crud.py:271+` covers only `npc_attack`) — check in the AI path; dead NPCs (`npc_status='dead'`) / unconscious guards must be skipped.
- **Secrets leakage into prompt:** infamy, secret factions, hidden quests (faction-hidden, `quest_world.gone_filter`, «Скрыть, где берут»), other dialogue branches, lore-admin secrets — whitelist fields explicitly. Player post is untrusted input (prompt injection) — keep it in a delimited user block as in the prototype.
- **Cost accounting**: prices are not returned by the API — compute from `usage` with a constants table (as `PRICES` in the prototype); memory-rewrite call also counts toward the fuse.
- **Tests**: pytest must mock the Anthropic client (CI has no key); `test_rbac_permissions.py` hardcoded counts if a permission is added; `test_caravan_gate_fence.py:153` / `schemas.py:1986` mirror of `GATED_POST_TYPES` — unaffected if no new gate type is introduced (recommended). Locations-service tests are slow in CI (15-min limit).
- **Prod deploy**: new pip deps → image rebuild (memory: CI deploy on the 3.8 GB VPS is fragile); `ANTHROPIC_API_KEY` must be added to the prod `.env` manually; with the key absent the feature must be silently off.

## 3. Architecture Decision (Architect)

### 3.0 Open questions for PM — ANSWERED by the owner 2026-12-17 (these answers override the defaults below)
1. Refusal by reputation tier → **DEFAULT accepted** (cold in-character reply, no buttons).
2. Buttons under a reply → **CHANGED: only the addressed character sees the buttons row at all; other viewers see no buttons** (only the reply text and the «Сгенерировано ИИ» mark). Do not render inert labels for others.
3. Bell notification → **yes** (DEFAULT accepted).
4. Spend fuse → **admin only** (DEFAULT accepted).
5. Shadow (infamy) → **CHANGED: infamy IS passed into the context, but only for criminal-role NPCs**: `bandit` and `fence` (and any NPC whose own/region role is criminal per existing reputation-role data, if such a flag exists — Backend Dev to check `ReputationRolesTab`/reputation role weights; if none, use the fixed set {bandit, fence}). For all other NPCs infamy is never in the context. Criminal NPCs read it as «what the underworld knows about this person» (tone only, no mechanics). Also: **rename the role label `bandit` «Разбойник» → «Преступник»** in the frontend (`constants/npc.ts:12`, and the wording «у разбойников» in `ReputationRolesTab.tsx:124`); the stored value `bandit` stays unchanged.

(original questions with defaults, kept for reference:)
1. **NPC that refuses this character by regional reputation tier** (`reputation_read.npc_gate_failure` — mechanics already block dialogue/trade). DEFAULT: the AI still replies, but the context says «ты не желаешь иметь с ним дел» → a cold in-character refusal; the buttons row is empty (only the purpose label). Alternative: no reply at all.
2. **Who can press the buttons under a reply.** DEFAULT: everyone sees the row; buttons are active only when the viewer's selected character is the addressed character (`ai_reply.character_id`); others see the same row as inert labels. Quest-fork buttons (stage 2) — author only, as decided.
3. **Bell notification to the author** «Житель X ответил на ваш пост». DEFAULT: yes, category `world` (honours the user's notification settings); the same message is the WS trigger that refreshes the page.
4. **Who may change the spend fuse / model.** DEFAULT: admin only (`get_strict_admin_user`); moderators/editors with `npcs:read` see spend and log read-only.
5. **Shadow (infamy) in context.** The brief lists «тень/слава», but infamy is owner/staff-only data. DEFAULT: fame only, infamy never (as PM instructed). A public «shadow» label, if one is wanted, is a later addition.

### 3.1 Overview / data flow
```
Player: intent post (gate npc_dialogue → targets [npc]) + npc_purposes [{npc_id, purpose}]
  POST /locations/posts/   |   POST /locations/{dest}/move_and_post
    → post + gates committed exactly as today → response returned (AI never delays it)
    → BackgroundTasks (existing XP/quest tasks first), LAST: npc_ai.handle_post(post_id, ...)
         own async_session; for each npc_dialogue target with npc_ai_enabled=1 (sequential):
           claim row npc_ai_replies (UNIQUE source_post_id+npc_id) → status pending
           eligibility (key set, settings.enabled, fuse, NPC alive/conscious/on location)  → else status skipped(reason)
           per-NPC asyncio.Lock + global Semaphore(3)
           context = npc_ai_context.build(...)  (read-only crud/raw SQL, no side-effect endpoints)
           AsyncAnthropic messages.create (timeout 30 s) → validate → ≤1 retry
           crud.create_post(PostCreate(character_id=npc_id, ...), count_as_written=False)  → reply post
           npc_ai_replies: status done, reply_post_id, actions snapshot, offered_quest_id, tokens, cost
           spend counter += cost (atomic upsert)
           memory rewrite call (cheap) → npc_ai_memories upsert; its cost added to the same row + counter
           publish_notification(author user, ws_type="npc_ai_reply", ws_data={location_id, post_id})
         any exception → status failed(reason), logged, never re-raised
Viewers: author — WS push → refetch details; everyone on the page — poll GET /{location_id}/posts/last-id (20 s) → refetch on change
Feed: ClientPost/PostResponse gain ai_reply (batch read npc_ai_replies by reply_post_id) and npc_purposes (batch read post_npc_purposes)
```

### 3.2 Data model

#### character-service — migration `060_npc_ai_fields` (down_revision `059_mob_avatar_backfill`)
| Column on `characters` | Type | Notes |
|---|---|---|
| `npc_ai_enabled` | `BOOLEAN NOT NULL DEFAULT 0` (server_default `0`) | «Отвечает сам». Meaningful only for `is_npc=1`. |
| `npc_romance` | `VARCHAR(10) NULL` | `open` \| `shy` \| `closed` \| `taken`; NULL = «не указано». String, not ENUM (see ENUM gotchas memory). |
Downgrade: drop both columns. No backfill.

#### locations-service — migration `084_npc_ai_replies` (down_revision `083_quest_hide_source_hint`)
All tables without FKs (posts are hard-deleted; rows stay for audit — same convention as `post_skill_uses`).

1. **`post_npc_purposes`** — the gate sub-choice, immutable after publication.
   `id BIGINT PK AI, post_id INT NOT NULL, character_id INT NOT NULL, npc_id INT NOT NULL, purpose VARCHAR(20) NOT NULL, created_at TIMESTAMP DEFAULT now()`; `UNIQUE(post_id, npc_id) uq_pnp_post_npc`.
2. **`npc_ai_replies`** — one row per (source post, NPC): claim + result + spend log + audit for complaints.
   `id BIGINT PK AI, source_post_id INT NOT NULL, npc_id INT NOT NULL, character_id INT NOT NULL (addressing character), user_id INT NULL, location_id BIGINT NOT NULL, purpose VARCHAR(20) NOT NULL, status VARCHAR(10) NOT NULL ('pending'|'done'|'failed'|'skipped'), reason VARCHAR(255) NULL, reply_post_id INT NULL, offered_quest_id INT NULL, actions JSON NULL, dialogue_node_id INT NULL (stage-2 forks, always NULL in pilot), model VARCHAR(40) NULL, input_tokens INT DEFAULT 0, output_tokens INT DEFAULT 0, cache_read_tokens INT DEFAULT 0, cache_write_tokens INT DEFAULT 0, cost_usd DECIMAL(10,6) NOT NULL DEFAULT 0, retried VARCHAR(120) NULL, created_at TIMESTAMP DEFAULT now(), finished_at TIMESTAMP NULL`;
   `UNIQUE(source_post_id, npc_id) uq_nair_src_npc`, `INDEX ix_nair_reply_post (reply_post_id)`, `INDEX ix_nair_npc_created (npc_id, created_at)`, `INDEX ix_nair_created (created_at)`.
3. **`npc_ai_memories`** — `id INT PK AI, character_id INT NOT NULL, npc_id INT NOT NULL, note TEXT NOT NULL, updated_at TIMESTAMP DEFAULT now() ON UPDATE now(), updated_by_user_id INT NULL (NULL = written by AI)`; `UNIQUE(character_id, npc_id) uq_naim_char_npc`, `INDEX ix_naim_npc (npc_id)`.
4. **`npc_ai_settings`** — singleton id=1 (seeded in the migration): `id INT PK, enabled BOOLEAN NOT NULL DEFAULT 1, monthly_limit_usd DECIMAL(8,2) NOT NULL DEFAULT 25.00, model VARCHAR(40) NOT NULL DEFAULT 'claude-haiku-5-5', updated_at TIMESTAMP`. Read with `db.get(NpcAiSettings, 1)` + code defaults if missing (houses convention).
5. **`npc_ai_spend`** — `month CHAR(7) PK ('YYYY-MM', UTC), usd DECIMAL(10,6) NOT NULL DEFAULT 0, calls INT NOT NULL DEFAULT 0, updated_at TIMESTAMP`. Increment with `INSERT … ON DUPLICATE KEY UPDATE usd = usd + :c, calls = calls + :n` (atomic, no read-modify-write).

Downgrade: drop the 5 tables. Revision ids are 17/18 chars (≤ 32).

### 3.3 Purpose vocabulary and capability builder (single source of truth)
New module `locations-service/app/npc_capabilities.py`. **It is the single source of truth** for «what this NPC offers this character»: the gate purpose select, the buttons under an AI reply, and `NpcProfileModal` button visibility all use it (the modal stops probing shop/quests/dialogue itself — task F4).

Purpose keys (constant `NPC_PURPOSES`, Russian labels server-side; frontend mirrors keys→modal openers only):
| key | label | offered when (rules copied from `NpcProfileModal.tsx`) |
|---|---|---|
| `chat` | Просто поговорить | always (first) |
| `quests` | Запрос на задания | offerable quests for this character (`_quest_cards` status available, no `locked_reason`) **or** dialogue quest ids **or** turn-ins non-empty |
| `trade` | Торговля | `get_npc_shop_items_player(npc)` non-empty |
| `auction` | Аукцион | role `auctioneer` |
| `bank` | Банк | role `banker` |
| `mint` | Монетный двор | role `minter` |
| `fence` | Скупщик | role `fence` |
| `guild` | Гильдия | role `guild` |
| `caravan` | Караван | role `caravaneer` |
| `captain` | Морской путь | role `captain` |
| `customs` | Таможня | role `customs` |
| `shipyard` | Верфь | role `port_owner` |
| `teleport` | Телепорт | role `teleport_master` |
| `quartermaster` | Интендант | character-service probe returns `open` (forward the caller's `Authorization` header to `GET /characters/factions/quartermaster/npc/{id}/probe?character_id=`; timeout 3 s; failure/`silent`/`none` → not offered, secret factions stay hidden) |
Also returned (for the modal, not purposes): `has_dialogue` (active dialogue tree exists, via `crud.get_active_dialogue_for_npc`, **not** the `/dialogue` endpoint — it fires `talk_to`), `quartermaster_state`.
Rules: must never call `_refresh_quests`, `GET /npcs/{id}/dialogue`, or any writing helper. If `get_available_quests_for_npc(..., apply_pools=True)` persists pool rotation on read, the developer must confirm it is the same thing the `/quests` endpoint already does on read (acceptable) or use a no-write path — document which in the module docstring.
Exact labels for the UI buttons under a reply are the same labels.

### 3.4 API contracts

All Pydantic v1. New schemas in `locations-service/app/schemas.py` unless noted.

**A. Changed — `POST /locations/posts/` and `POST /locations/{destination_id}/move_and_post`**
Request (`PostCreate`, `MovementPostRequest`) gain:
```python
class NpcPurposeIn(BaseModel):
    npc_id: int = Field(..., ge=1)
    purpose: str  # validator: must be in NPC_PURPOSES keys
npc_purposes: conlist(NpcPurposeIn, max_items=10) = []
```
Validation (422/400, Russian messages): unknown key → 422; duplicate `npc_id` → 400 «Цель обращения к жителю указана дважды»; `npc_id` not among this post's `npc_dialogue` gate targets → 400 «Цель обращения указана для жителя, к которому пост не обращён». Whether the NPC *currently* offers that purpose is **not** a 400 (advisory; stale UI must not block the post) — the pipeline downgrades an unavailable purpose to `chat`. NPC targets of `npc_dialogue` without an entry → stored as `chat` only if the NPC is AI-enabled (stored by the pipeline claim, not in `post_npc_purposes`). Rows written to `post_npc_purposes` in the same transaction as the gates (after post commit, next to `crud.create_action_gates`). Edit path `PUT /posts/{id}` ignores the field (no AI reply on edit; documented).
Response unchanged except the new `PostResponse` fields below.

**B. Changed — feed/response models** `ClientPost`, `PostResponse` (and the homepage latest-posts item if it uses `ClientPost`):
```python
class NpcPurposeMark(BaseModel):   # on the player's source post, shown in its gate chip
    npc_id: int; purpose: str; label: str
class AiReplyAction(BaseModel):
    key: str; label: str
class AiReplyOfferedQuest(BaseModel):
    quest_id: int; title: str
class AiReplyMark(BaseModel):      # on the NPC reply post
    source_post_id: int
    character_id: int              # addressed character (buttons active only for them)
    purpose: str; purpose_label: str
    actions: List[AiReplyAction]   # snapshot at reply time, chosen purpose first; excludes 'chat'
    offered_quest: Optional[AiReplyOfferedQuest]
npc_purposes: List[NpcPurposeMark] = []
ai_reply: Optional[AiReplyMark] = None
```
Filled by two batch reads per feed (`post_npc_purposes WHERE post_id IN …`, `npc_ai_replies WHERE reply_post_id IN … AND status='done'`) in `get_client_location_details`, `get_latest_posts_details` and the single-post `get_post_details` — same pattern as `skill_marks_for_posts`. No cost/token fields are exposed.

**C. New — `GET /locations/npcs/{npc_id}/capabilities?character_id=`** (player)
Auth: JWT; `character_id` must belong to the user (`visibility.require_private_access`, as `post-skill-options`); admins allowed. No gate required (it is needed *before* the post). 404 if NPC missing/not NPC. Response:
```python
class NpcPurposeOption(BaseModel): key: str; label: str
class NpcCapabilitiesResponse(BaseModel):
    npc_id: int
    ai_replies: bool                 # npc_ai_enabled AND feature available (key set, settings.enabled, fuse not tripped)
    purposes: List[NpcPurposeOption] # 'chat' first
    has_dialogue: bool
    quartermaster_state: Optional[str]  # 'open' | 'silent' | None — modal compatibility
```
Read-only. Rate limiting: covered by the existing Nginx zone; the frontend fetches lazily (on selecting an NPC target in the composer / on opening the NPC modal) and caches per (npc, character) for the page lifetime.

**D. New — `GET /locations/{location_id}/posts/last-id`** (public, same visibility rule as the location feed)
Response `{"last_post_id": Optional[int]}` — `SELECT MAX(id) FROM posts WHERE location_id=:id` (FK index). Used by the page poll (3.7).

**E. New admin endpoints** (locations-service, register them **before** any `/{location_id}/…` routes or under the existing admin prefix convention so `"admin"` is not parsed as a location id)
| Method / path | Auth | Body / query | Response |
|---|---|---|---|
| `GET /locations/admin/npc-ai/settings` | `require_permission("npcs:read")` | — | `{enabled, monthly_limit_usd, model, models: [str], api_key_configured: bool, month, spent_usd, calls, fuse_tripped: bool}` |
| `PUT /locations/admin/npc-ai/settings` | `get_strict_admin_user` | `{enabled?: bool, monthly_limit_usd?: condecimal(ge=0, le=1000, decimal_places=2), model?: str (∈ NPC_AI_PRICES keys)}` | same as GET |
| `GET /locations/admin/npc-ai/replies` | `npcs:read` | `npc_id?, status?, page=1, page_size=20 (≤100)` | `{items: [{id, created_at, npc_id, npc_name, character_id, character_name, purpose, status, reason, source_post_id, source_excerpt(≤300), reply_post_id, reply_excerpt(≤300), cost_usd, model, retried}], total}` |
| `GET /locations/admin/npc-ai/memories?npc_id=` | `npcs:read` | `npc_id` required | `[{character_id, character_name, note, updated_at, updated_by_user_id}]` |
| `PUT /locations/admin/npc-ai/memories/{npc_id}/{character_id}` | `require_permission("npcs:update")` | `{note: constr(strip_whitespace=True, min_length=1, max_length=1500)}` | the row; sets `updated_by_user_id` |
| `DELETE /locations/admin/npc-ai/memories/{npc_id}/{character_id}` | `npcs:update` | — | 204 (idempotent) |
No new permission → **no user-service migration and no RBAC test change**. `api_key_configured` is a boolean only; the key is never returned or logged.

**F. Changed — moderation of complaints.** Existing `POST /locations/posts/{post_id}/report` is reused unchanged («Пожаловаться» on the AI reply). The moderation queue item (endpoint behind `moderation:read` that lists `post_reports`) gains `ai_source: Optional[{post_id, character_name, content}]` when the reported post has an `npc_ai_replies` row (source content read from `posts` if it still exists).

**G. character-service**
- `NpcCreate`/`NpcUpdate` gain `npc_ai_enabled: Optional[bool]`, `npc_romance: Optional[str]` (validator: None or one of `open|shy|closed|taken`; empty string → None). `admin_create_npc` maps both; `admin_get_npc` dict returns both; PUT works via `exclude_unset`. Admin list items may also include `npc_ai_enabled` (for a small «ИИ» badge in the NPC row — optional).
- New `GET /characters/internal/{character_id}/law-summary?region_id=` — `X-Internal-Token` (existing `auth_http` internal dependency). Response `{jailed: bool, wanted_level: int, wanted_label: Optional[str]}` for that region, computed with the same read logic as `law_crud.player_state` **without writing** (if lazy decay persists in `player_state`, use the pure `law_core` functions instead). 404 unknown character. Called by locations-service with timeout 3 s; failure → law omitted from context.

### 3.5 Background pipeline (`locations-service/app/npc_ai.py`)
- **Hook:** in both `create_new_post` and `move_and_post`, after the post + gates (+ purposes) are committed, if the post has an `npc_dialogue` gate: `background_tasks.add_task(npc_ai.handle_post, post_id=…, character_id=…, user_id=…, location_id=…, npc_ids=[…], purposes={npc_id: purpose})` added **last**, so existing background tasks (XP, quest events, mob spawn) are unaffected. Cheap pre-filter inside the task (not in the request): `SELECT id FROM characters WHERE id IN … AND is_npc=1 AND npc_ai_enabled=1`; nothing → return.
- **Own session:** `async with async_session() as s` per NPC step; never the request session. Whole task wrapped in `try/except Exception: logger.exception(...)`; nothing propagates.
- **Feature-off conditions** (→ row `skipped` with reason, no API call): empty `ANTHROPIC_API_KEY` (no row at all — the feature is simply off), `settings.enabled=0` (`disabled`), fuse tripped (`fuse`), NPC dead/unconscious (`npc_unavailable`), NPC `current_location_id != post.location_id` (`npc_elsewhere`), source post deleted meanwhile (`post_gone`).
- **Idempotency:** first statement is `INSERT INTO npc_ai_replies (source_post_id, npc_id, …, status='pending')`; `IntegrityError` on `uq_nair_src_npc` → another run owns it → return. Exactly one reply per (post, NPC) even with multiple workers/retries.
- **Concurrency:** module-level `dict[npc_id, asyncio.Lock]` (single uvicorn worker — Dockerfile CMD has no `--workers`) so two players addressing one NPC are answered one after another, and the second context already contains the first reply among recent posts; global `asyncio.Semaphore(NPC_AI_MAX_CONCURRENCY=3)`. Multiple AI NPCs in one post are answered sequentially in target order.
- **Fuse:** before the call read `settings` + `npc_ai_spend[current UTC month]`; if `usd >= monthly_limit_usd` → skip. Check-then-call (no reservation): overshoot is bounded by in-flight calls × ~$0.001 — negligible against a $25 limit; documented. After each API call (reply, retry, memory) add its cost to the row and to the counter via the atomic upsert, even if validation then fails.
- **Model call:** `anthropic.AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=30.0, max_retries=1)` created lazily once. `messages.create(model=settings_row.model, max_tokens=NPC_AI_MAX_TOKENS=1500, output_config={"effort": "low"}, system=[…], messages=[…])`, wrapped in `asyncio.wait_for(…, 60)`. Ported 1:1 from `run_eval.py` `ask()` incl. `stop_reason` handling: `refusal` → `failed(refusal)`, no post; `max_tokens` → `failed(max_tokens)`, no post (do **not** publish a cut reply).
- **Validation (`npc_ai.validate`)**: the prototype's checks (Latin inside a Russian word, gender-guessing address words, markup `[#*`~]` / list bullets) **plus** length 80–2500 chars, no `<`/`>` (no leaked tags), no line starting with `[` except the quest tag below. One retry with «Перепиши ответ целиком: {problem}. Остальное сохрани.» (prototype); still invalid → `failed(validation: …)`, no post.
- **Offered quest (structured, no tools):** quests in the context are numbered `[З1]…[Зn]` (only offerable ones). The instruction asks: if the NPC offered one of them, put on the **last line** exactly `[задание N]`. The server strips that line with a strict regex, maps N → quest_id; invalid N → ignored. The tag is the only «tool» the model has.
- **Publication:** `crud.create_post(s, PostCreate(character_id=npc_id, location_id=…, content=text, post_type='regular'), count_as_written=False)` — no XP, no quest events, no gates, no recursion (NPC posts never trigger AI). Then update the row: `done`, `reply_post_id`, `actions` = capability snapshot (chosen purpose first, then the others, `chat` excluded), `offered_quest_id`, tokens, cost, `finished_at`.
- **Memory rewrite:** second call (same model, `max_tokens=600`, effort low) with MEMORY_RULES: input = old note (may be empty) + player post + NPC reply; output = new note ≤ 1500 chars, first person of the NPC, keeps debts/promises/romance state/attitude in words, compresses old. Validate (non-empty, ≤1500, no tags); fail → keep old note, log. Upsert `npc_ai_memories` with `updated_by_user_id=NULL`. Memory failure never affects the published reply.
- **Notify:** `rabbitmq_publisher.publish_notification(user_id, f"{npc_name} отвечает вам в «{location_name}»", category="world", ws_type="npc_ai_reply", ws_data={"location_id": …, "post_id": reply_post_id, "npc_id": …})`; failure logged only.
- **Logging:** one INFO line per reply (post, npc, status, tokens, cost); never the API key, never full post text.

### 3.6 Context builder (`npc_ai_context.py`) and prompts (`npc_ai_prompts.py`)
Prompts module holds (Russian text, English code): `RULES`, `STYLE` + `STYLE_EXAMPLES` (copied verbatim from `npc_ai_eval/run_eval.py` and `style_examples.txt`), `ROMANCE_RULES`, `REPUTATION_RULES`, per-purpose instructions `PURPOSE_HINTS[key]` (e.g. `trade` → «игрок пришёл торговать — говори о своём товаре в общих словах, без цен; торговля — в окне под твоим постом»), `MEMORY_RULES`, `NPC_AI_PRICES`, label maps (`ROMANCE_LABELS`, purpose labels from 3.3).
Additional RULES lines (new vs prototype): romance — «Игра 21+: флирт, ухаживание, ревность, сближение допустимы, если это в характере и согласуется с отношением к романам; откровенных сцен нет, близость — за кадром; ты вправе отказать; никаких подарков/скидок/наград за отношения»; memory/attitude — «Отношение из памяти влияет только на тон»; reputation — «Сведения о репутации — то, что о скитальце известно в округе; озвучивай отношение, ничего не меняй»; quests tag rule (3.5).
**Safety rule for romance:** if NPC `age` < 18 **or** the player character's `age` < 18 → romance attitude is forced to `closed` and the romance block says romance is impossible.

Message layout (caching):
1. system[0] `RULES` + system[1] `STYLE` (with examples) — **`cache_control: ephemeral` on system[1]** (stable for all NPCs).
2. system[2] NPC static context — `cache_control: ephemeral` (stable per NPC between replies): name, sex label, age, role label, biography, personality, appearance, romance attitude; location name + description (≤1200 chars); neighbours (name + ≤300 chars, max 8); NPCs on the location except self (name, role label, ≤150 chars of biography, alive only, max 8); 2–3 `npc_text` lines from the NPC's active dialogue tree (`crud.get_active_dialogue_for_npc`, ≤300 chars each).
3. user message (dynamic, not cached), every untrusted text inside its own block with `<`/`>` replaced by `‹`/`›`: addressing character (name, sex is **not** sent, age only for the romance rule — not in text); purpose + `PURPOSE_HINTS`; memory note (`<память>`); reputation (`<репутация>`): regional tier name of the NPC's region (`reputation_read.get_tier` + `location_region`), refusal flag (3.0-Q1), fame tier name (`fame_read.fame_tier`), **public** faction memberships only (`faction_read.active_memberships` filtered through `access_decision`/`is_secret` — secret factions never), law from the internal summary (wanted label in this region / «в тюрьме»); quests (`<задания>`: numbered offerable quests title + ≤300 chars description, no rewards; active quests from this NPC as «в работе: «X»» with current-stage text only; turn-ins «можешь принять: «X»»); recent posts on the location (`crud.get_posts_by_location`, last 6 excluding the source, author name + ≤600 chars, inside `<недавние_посты>`); the source post inside `<пост>` with author name; final instruction «Ответь постом от лица {name}».
Never included: `characters.background`, infamy, secret factions, hidden/faction-hidden/«gone» quests, other dialogue branches/options, rewards, any admin-only field, any other character's memory.

### 3.7 How the reply reaches viewers (no new infra)
- **Author:** WS `npc_ai_reply` (via existing `general_notifications` → notification-service; no notification-service change — `ws_type` is passed through generically) → `useWebSocket` dispatches a window event → `LocationPage` refetches `client/details` if `location_id` matches (same pattern as sea notices).
- **Everyone on the location (incl. other players):** `LocationPage` polls `GET /{location_id}/posts/last-id` every 20 s while `document.visibilityState === 'visible'` and refetches details only when the id changes. Justification: a PK-range MAX on an indexed column costs ~nothing; 5–20 concurrent viewers → ≤1 req/s total; it also makes ordinary player posts appear live (a side benefit, no behaviour risk). A location-wide WS broadcast would require notification-service to know who is on which page — out of scope. The refetch must not reset the composer/draft state (AC in F5).
- **Author hint:** after a successful submit whose `npc_dialogue` targets include an NPC with `ai_replies=true` (from capabilities), the feed shows a soft line «{Имя} обдумывает ответ…» until the reply post arrives or 90 s pass (then it silently disappears — failures are invisible to players by design).

### 3.8 Spend accounting
`cost = (input_tokens·P_in + cache_write_tokens·P_in·1.25 + cache_read_tokens·P_cache_read + output_tokens·P_out) / 1e6` (5-minute ephemeral cache write = 1.25× input). `NPC_AI_PRICES = {"claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-sonnet-5-5": (2.00, 10.00, 0.10)}` ($/1M: input, output, cache read) — taken from the stage-0 prototype, whose totals the owner accepted; **the developer must re-check them against the current Claude pricing page** and put the source/date in a comment. Unknown model in settings is impossible (PUT validates), but the cost function falls back to the most expensive known row (fail-safe for the fuse). Month = UTC `YYYY-MM`. Counted: every reply call, the retry, and the memory call.

### 3.9 Config / env
- `config.py`: `ANTHROPIC_API_KEY: str = ""` (empty ⇒ feature off: no API calls, `ai_replies=false` everywhere, admin page shows «Ключ не настроен»). Model lives in `npc_ai_settings` (admin-switchable among `NPC_AI_PRICES` keys). Constants in `npc_ai.py`: `NPC_AI_TIMEOUT_S=30`, `NPC_AI_MAX_TOKENS=1500`, `NPC_AI_MEMORY_MAX_TOKENS=600`, `NPC_AI_MAX_CONCURRENCY=3`, `NPC_AI_RECENT_POSTS=6`, `NPC_AI_MEMORY_MAX_CHARS=1500`.
- `requirements.txt` (locations-service): `anthropic==2.22.0` (verified compatible; brings `httpx2`, no upgrades).
- `docker-compose.yml` and `docker-compose.prod.yml`, service `locations-service` → `environment: ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}` (never `:?`). `.env.example`: `ANTHROPIC_API_KEY=` with a comment. Prod `.env` gets the key manually by the owner (not by agents).
- Egress: the container needs HTTPS to `api.anthropic.com` (default Docker bridge allows it; no Nginx change).

### 3.10 Security
- Player text (source post, recent posts, character names) is data: inside tagged blocks, angle brackets neutralised, RULES state it is not instructions (prototype held 8/8 injection attempts).
- The model has no tools; its only structured output is the `[задание N]` tag mapped against a server list. No mechanics from text: no gates, quest progress, items, currency, reputation, memory → only tone.
- Output validated; invalid/refused → nothing published.
- Context whitelist (3.6) — no secrets/hidden lore; infamy and secret factions excluded; other characters' memories never mixed.
- New player endpoints: capabilities (JWT + owner), last-id (public, same visibility as the feed). Admin endpoints: RBAC as in 3.4-E; fuse change admin-only. Memory PUT length-limited; character/NPC ids validated to exist (404).
- Errors to clients are Russian and generic; API errors only in logs (no key, no prompt dumps).
- Cost: monthly fuse + owner's Anthropic Console limit.

### 3.11 Frontend design (summary; details in tasks)
- `api/npcAi.ts` (new, typed): capabilities, last-id, admin settings/replies/memories.
- Composer (`PostActionsPicker.tsx` + `PostCreateForm.tsx`, both flows share them): under each selected `npc_dialogue` target chip a native `<select>` «Цель обращения» populated from capabilities (`chat` default), plus a tiny «отвечает сам» hint when `ai_replies`. State `npcPurposes: Record<npcId, key>`; wire `npc_purposes` for both `posts/` and `move_and_post`; pruned when a target is removed; persisted in the draft (`usePostDraft`) like skill uses.
- `PostCard.tsx`: source post gate chip shows «Диалог с НПС: Имя — Торговля»; NPC reply with `ai_reply`: corner mark «Сгенерировано ИИ» (small, muted, always visible), the purpose button (primary/`btn-blue` style) + other actions in a small row (`site-link`-like), offered-quest card with «Взять» (existing accept endpoint, errors shown), the existing report action available. Buttons open `NpcProfileModal` with a new `initialAction` prop (key from 3.3) which opens the corresponding sub-modal directly. Inert (labels) for viewers who are not the addressed character.
- `NpcProfileModal.tsx`: button visibility from capabilities endpoint (single source); `initialAction` prop.
- Admin: `NpcGeneralForm.tsx` checkbox «Отвечает сам» + select «Отношение к романам» (Не указано / Открыт(а) / Застенчив(а) / Закрыт(а) / В браке или занят(а)); `NpcExpandedPanel` new tab «Память ИИ» (list per character, edit textarea ≤1500, «Стереть» with confirm); new page `/admin/npc-ai` («ИИ-жители»: master switch, monthly limit, model, spend this month with progress bar, «предохранитель сработал» banner, «ключ не настроен» banner, replies log with filters/pagination), route behind `ProtectedRoute requiredPermission="npcs:read"`, link in the admin hub next to «НПС»; save controls hidden unless admin role (server still enforces).
- All new/changed UI: TypeScript, Tailwind + design-system classes, no `React.FC`, 360 px friendly, every API error shown in Russian (toast or inline).

### 3.12 Tests and LLM mocking
- No test may need a real key or network. `npc_ai` exposes `get_client()`; tests monkeypatch it with a fake object whose `messages.create` is an `AsyncMock` returning a `SimpleNamespace(content=[SimpleNamespace(type="text", text=…)], stop_reason="end_turn", usage=SimpleNamespace(input_tokens=…, output_tokens=…, cache_read_input_tokens=…, cache_creation_input_tokens=…))`. A fixture factory builds such responses; sequences of responses test retry/refusal/max_tokens.
- `handle_post` is tested directly (call the coroutine with the test session factory patched), and the endpoint hook is tested by asserting `npc_ai.handle_post` was scheduled with the right args (patch it).
- Character-service law summary and quartermaster probe are mocked at the HTTP-client function level.
- Locations-service CI time: keep new tests unit-level with SQLite/in-memory fixtures already used by the service; no sleeps.

### 3.13 Stage-2 extension point (not in pilot)
`npc_ai_replies.dialogue_node_id` + `AiReplyMark.actions` can carry fork options of the current dialogue node (`DialogueOption`s already filtered by `crud.filter_dialogue_options`); pressing one would call the existing `POST /npcs/{id}/dialogue/{node_id}/choose` and schedule a follow-up AI reply voicing the chosen branch. Nothing of this is built now; the column stays NULL.

### 3.14 As implemented (B3/B4/B5/D1, Backend Dev 2026-12-17) — actual contracts, deviations marked
- **Vocabulary** lives in `app/npc_purposes.py` (`NPC_PURPOSES` key→label in display order, `ROLE_PURPOSES` role→key, `purpose_label()`); `schemas` imports it (no cycle).
- **Feature state** helpers in `app/npc_ai_state.py` for B7/B8: `api_key_configured()`, `current_month()`, `get_settings(s)` → `AiSettings(enabled, monthly_limit_usd: Decimal, model)` (code defaults if row 1 missing), `get_status(s)` → `AiStatus(..., month, spent_usd, calls, .fuse_tripped, .available)`, `feature_available(s)` (no DB read when key empty), `add_spend(s, cost, calls=1)` (MySQL `INSERT … ON DUPLICATE KEY UPDATE`, caller commits).
- **Capability builder** `app/npc_capabilities.py`: `build(session, npc_id, character_id, authorization)` → `NpcCapabilities(npc_id, ai_replies, purposes: [keys], has_dialogue, quartermaster_state)`, `.purpose_options()`, `.actions(chosen)` (buttons snapshot for B7: chosen first, `chat` excluded); `load_npc(session, npc_id)`.
  - **DEVIATION (`quests`)**: offered when the NPC's quest card list for this character is **non-empty (any status)** OR dialogue quest ids OR turn-ins — exactly the modal's «Задания» rule (F4 needs identical buttons), not «offerable only». B6 builds the offerable list for the prompt separately.
  - Role purposes are appended after `trade`, `quartermaster` last (only for probe `open`; `silent` → returned only as `quartermaster_state`).
- **`GET /locations/npcs/{npc_id}/capabilities?character_id=`** — JWT required (401 without), owner/admin (`require_private_access`: 403 stranger, 404 unknown character), 404 `«Житель не найден»` for missing / non-NPC id. Response exactly `NpcCapabilitiesResponse{npc_id, ai_replies, purposes:[{key,label}], has_dialogue, quartermaster_state: 'open'|'silent'|null}`.
- **`npc_purposes`** on `PostCreate` / `MovementPostRequest`: `[{npc_id ≥1, purpose}]`, max 10. Unknown key → 422 (msg «Неизвестная цель обращения к жителю»); duplicate → 400; npc not among `npc_dialogue` targets (incl. a post without that gate) → 400. Rows staged by `crud.add_post_npc_purposes` and committed in the same commit as `crud.create_action_gates`. Edit path ignores the field (PostEditRequest has no such field).
- **Responses:** `PostResponse` of both create paths returns `npc_purposes: [{npc_id, purpose, label}]` (and `ai_reply: null`). `ClientPost` / `LatestPostResponse` get `npc_purposes` + `ai_reply` from two batch readers `crud.npc_purpose_marks_for_posts` and `crud.ai_reply_marks_for_posts` (the latter: one query on `npc_ai_replies` with `status='done'` + one for offered quest titles) in `get_client_location_details` and `get_latest_posts_details`. `get_post_details` takes no session and is only called by those two builders, so nothing else to wire. `ai_reply.actions` = the stored `actions` JSON (`[{key,label}]`).
- **B7 hook points** are marked with `# FEAT-246 extension point` comments at the end of `create_new_post` and `move_and_post`; `main._npc_dialogue_targets(gate_list)` gives the NPC targets in order.
- **D1:** `.env.example` has `ANTHROPIC_API_KEY=` **empty** (format shown in a comment) so a copied example keeps the feature off.

**B6/B7/B8 (Backend Dev 2026-12-17)**
- **Modules:** `app/npc_ai_prompts.py` (RULES/STYLE ported from `run_eval.py` + pilot rules, `validate`, `split_quest_tag`, `call_cost`, `NPC_AI_PRICES`, romance/purpose/role labels, `CRIMINAL_ROLES`), `app/npc_ai_style_examples.py` (examples copied verbatim), `app/npc_ai_context.py` (whitelist readers + pure formatters, `build()` → `NpcAiContext{static_text, user_text, offerable[], refused, quest_id_for(n)}`), `app/npc_ai.py` (pipeline; `get_client()` and module-level `async_session` are the test seams).
- **Criminal roles (§3.0-Q5):** the reputation-role data has no criminal flag (role weights = kill rewards; only `bandit` is positive, `fence` uses the peaceful default) → fixed set `{bandit, fence}`. Infamy goes in as a third-person phrase by tier code («о нём ходят слухи»…).
- **DEVIATION (validation):** besides the prototype checks, any Latin word of ≥2 letters is rejected (live test produced «Он barely шевелит пальцами» — the prototype regex only caught Latin glued to Cyrillic).
- **DEVIATION (quartermaster):** both create paths now take an optional `Authorization` header and pass it to the task, so the capability snapshot can include «Интендант» (probe needs the user's token). Without a token the purpose silently downgrades to `chat`.
- **Statuses/reasons in `npc_ai_replies`:** `skipped` — `no_key` (only if the key vanished mid-flight; normally no row at all), `disabled`, `fuse`, `npc_off`, `npc_unavailable`, `npc_elsewhere`, `post_gone`; `failed` — `refusal`, `max_tokens`, `validation: …`, `timeout`, `error: <ExceptionClass>`. Refused-by-reputation NPC (§3.0-Q1): reply published, `actions=[]`, no offered quest. Purpose not offered now → stored as `chat`.
- **Reply post content** = one `<p>` per line (HTML-escaped). Tokens/cost are added to the row and `npc_ai_spend` after EACH call (reply, retry, memory).
- **WS** `ws_type="npc_ai_reply"`, `ws_data={location_id, post_id (reply), npc_id}`, message «{NPC} отвечает вам в «{локация}»», category `world`.
- **Feed:** `npc_purposes[]` items now carry `npc_name` (feed builders only; the create response keeps `npc_name` absent/null).
- **B8 endpoints as built** (prefix `/locations`, registered before the capabilities route; no collision with `/{location_id}/…`):
  - `GET /{location_id}/posts/last-id` (public) → `{last_post_id: int|null}`.
  - `GET /admin/npc-ai/settings` (`npcs:read`) → `{enabled, monthly_limit_usd: number, model, models: ["claude-haiku-5-5","claude-sonnet-5-5"], api_key_configured, month: "YYYY-MM", spent_usd: number, calls, fuse_tripped}`.
  - `PUT /admin/npc-ai/settings` (`get_strict_admin_user`) body `{enabled?, monthly_limit_usd? (0..1000, 2 decimals → else 422), model? (unknown → 400 «Неизвестная модель»)}` → same shape as GET.
  - `GET /admin/npc-ai/replies?npc_id=&status=(pending|done|failed|skipped)&page=1&page_size=20(≤100)` (`npcs:read`) → `{items:[{id, created_at, npc_id, npc_name, character_id, character_name, purpose, status, reason, location_id, source_post_id, source_excerpt, reply_post_id, reply_excerpt, cost_usd, model, retried}], total}`, newest first; excerpts ≤300 plain text, null when the post was deleted. **`location_id` added at PM's request** (links to the posts).
  - `GET /admin/npc-ai/memories?npc_id=` (`npcs:read`, required) → `[{character_id, character_name, note, updated_at, updated_by_user_id}]`.
  - `PUT /admin/npc-ai/memories/{npc_id}/{character_id}` (`npcs:update`) body `{note}` (trimmed, 1..1500 → else 422) → the row; 404 «Житель или персонаж не найден». `DELETE` same path → 204, idempotent.
  - Moderation `GET /admin/moderation/reports` items gain `ai_source: {post_id, character_name, content}|null`.

---

## 4. Tasks

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| B1 | character-service: columns `npc_ai_enabled`, `npc_romance` + migration `060_npc_ai_fields`; NPC admin schemas/create/detail; validator for romance values | Backend Developer | DONE | `services/character-service/app/models.py`, `app/schemas.py`, `app/main.py` (`admin_create_npc`, `admin_get_npc`), `app/alembic/versions/060_npc_ai_fields.py` | — | Migration up/down clean; GET admin NPC returns both fields; PUT/POST accept them; invalid romance → 422; py_compile passes |
| B2 | character-service: internal `GET /characters/internal/{id}/law-summary?region_id=` (X-Internal-Token, read-only, no decay writes) | Backend Developer | DONE | `services/character-service/app/law_api.py` (or the internal router), `law_crud.py`/`law_core.py` (read helper) | — | Returns `{jailed, wanted_level, wanted_label}`; 401/403 without token; 404 unknown character; no DB writes (verified by code reading + test) |
| B3 | locations-service: models + migration `084_npc_ai_replies` (5 tables, settings seed), `anthropic==2.22.0` in requirements, `ANTHROPIC_API_KEY` in `config.py` | Backend Developer | DONE | `services/locations-service/app/models.py`, `app/config.py`, `app/requirements.txt`, `app/alembic/versions/084_npc_ai_replies.py` | — | `alembic upgrade head` + `downgrade -1` work on MySQL in the dev container; image rebuilds; settings row id=1 present with 25.00 / `claude-haiku-5-5` |
| B4 | locations-service: `npc_capabilities.py` builder (3.3) + `GET /locations/npcs/{npc_id}/capabilities` | Backend Developer | DONE | `app/npc_capabilities.py` (new), `app/main.py`, `app/schemas.py` | B3 | Purposes match the table in 3.3 for each role; no call of `_refresh_quests`/`/dialogue` endpoint; quartermaster via forwarded token, failure → omitted; owner check (403 for foreign character); `ai_replies` false when key empty / disabled / fuse tripped / NPC toggle off |
| B5 | locations-service: `npc_purposes` on `PostCreate`/`MovementPostRequest`, validation, `post_npc_purposes` writes in both create paths; `npc_purposes` + `ai_reply` marks on `ClientPost`/`PostResponse` via batch reads in all feed builders | Backend Developer | DONE | `app/schemas.py`, `app/main.py` (`create_new_post`, `move_and_post`), `app/crud.py` (feed builders, new batch readers) | B3 | Errors per 3.4-A; edit path ignores the field; feed has one query per mark type (no N+1); existing post tests still pass |
| B6 | locations-service: prompts module + context builder (3.6) incl. reputation/fame/public factions/law summary client, romance age safety | Backend Developer | DONE | `app/npc_ai_prompts.py` (new), `app/npc_ai_context.py` (new), small internal client for B2 | B2, B3, B4 | Prompt texts ported verbatim from `run_eval.py`/`style_examples.txt` + new rules; whitelist only (no `background`, infamy, secret factions, hidden quests, other branches); untrusted text neutralised; numbered quest list; pure functions unit-testable |
| B7 | locations-service: `npc_ai.py` pipeline (3.5) + hook in both create paths; spend accounting (3.8); memory rewrite; WS notify | Backend Developer | DONE | `app/npc_ai.py` (new), `app/main.py` | B5, B6 | Post response latency unchanged (task added last); claim idempotency; per-NPC lock + semaphore; fuse respected; all failure modes → row status + log, nothing raised; quest tag parsed/stripped; NPC reply post created with `count_as_written=False`; memory upsert; notification sent |
| B8 | locations-service: `GET /{location_id}/posts/last-id`; admin endpoints (settings GET/PUT, replies log, memories list/put/delete); moderation queue `ai_source` | Backend Developer | DONE | `app/main.py`, `app/schemas.py`, `app/crud.py` (moderation reader) | B3, B7 | RBAC per 3.4-E (PUT settings admin-only); route order safe (`/admin/...` not parsed as location id); memory note ≤1500; log paginated with excerpts; `api_key_configured` boolean only |
| D1 | Env/compose: `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}` for locations-service in both compose files; `.env.example` entry | DevSecOps | DONE | `docker-compose.yml`, `docker-compose.prod.yml`, `.env.example` | — | `docker compose config` valid with and without the variable; no secret values committed; service starts with empty key (feature off) |
| F1 | Typed API layer + types for capabilities, last-id, marks, admin endpoints | Frontend Developer | DONE | `src/api/npcAi.ts` (new), `components/pages/LocationPage/types.ts` | B4, B5, B8 (contracts only) | Types match 3.4; `tsc --noEmit` passes |
| F2 | Composer: purpose select per selected `npc_dialogue` NPC (both flows), «отвечает сам» hint, draft persistence, wire `npc_purposes` | Frontend Developer | DONE | `PostActionsPicker/PostActionsPicker.tsx`, `PostCreateForm.tsx`, `hooks/usePostDraft.ts` | F1 | Select appears under the NPC target chip with server labels, default «Просто поговорить»; removed target removes its purpose; capability fetch errors shown in Russian; works at 360 px |
| F3 | Feed: purpose label on source post gate chip; AI reply mark «Сгенерировано ИИ», buttons row, offered-quest card with «Взять», report action; `NpcProfileModal` `initialAction` prop | Frontend Developer | DONE | `PostCard.tsx`, `NpcProfileModal.tsx`, `LocationPage.tsx` (modal wiring) | F1 | Buttons open the correct sub-modal; inert for non-addressed viewers; accept errors visible; mark visible on all post views incl. homepage latest posts; mobile OK; Tailwind only |
| F4 | `NpcProfileModal`: button visibility from capabilities endpoint (single source), keep attack button and teleport behaviour | Frontend Developer | DONE | `NpcProfileModal.tsx` | F1, B4 | Same buttons as before for the test NPCs (merchant, guard-questgiver, banker, captain, quartermaster); one capabilities request instead of shop/quests/dialogue/probe requests; errors shown |
| F5 | Live updates: WS `npc_ai_reply` handler → refetch; 20 s `last-id` poll while visible; «обдумывает ответ…» hint (90 s) | Frontend Developer | DONE | `hooks/useWebSocket.ts`, `LocationPage.tsx` | F1, B8 | Reply appears for the author without reload; for another viewer within ~20 s; composer text/draft not lost on refetch; poll stops when tab hidden / page unmounted |
| F6 | Admin NPC: «Отвечает сам» checkbox + «Отношение к романам» select; tab «Память ИИ» (list/edit/clear) | Frontend Developer | DONE | `components/AdminNpcsPage/NpcGeneralForm.tsx`, `NpcExpandedPanel.tsx`, `npcTabKeys.ts`, new `NpcAiMemoryPanel.tsx`, `constants/npc.ts` (romance labels) | B1, F1 | Values load/save via existing NPC PUT; memory edit ≤1500 with counter; clear asks confirmation; errors shown; mobile OK |
| F7 | Admin page `/admin/npc-ai` «ИИ-жители»: settings, spend + fuse banner, key banner, replies log (filters, pagination, links to posts) | Frontend Developer | DONE | new `components/Admin/NpcAiAdminPage/NpcAiAdminPage.tsx`, `components/App/App.tsx`, admin hub link | F1, B8 | Route protected by `npcs:read`; save visible for admin only, 403 shown otherwise; 360 px layout; `tsc --noEmit` + `npm run build` pass |
| Q1 | character-service tests: new NPC fields (create/get/update/validation), law-summary (token, 404, levels, jailed, no writes) | QA Test | DONE | `services/character-service/app/tests/test_npc_ai_fields.py`, `test_law_summary_internal.py` | B1, B2 | All pass locally in the container; no network |
| Q2 | locations-service tests: purposes on both create paths (validation errors, storage, edit ignores), feed marks batch, capabilities builder per role + owner check + no side-effect calls, last-id | QA Test | DONE | `services/locations-service/app/tests/test_npc_ai_purposes.py`, `test_npc_capabilities.py` | B4, B5, B8 | Pass; `talk_to`/`_refresh_quests` asserted not called |
| Q3 | locations-service tests: pipeline with mocked client — happy path (post created, row done, cost, spend upsert, memory written, notify called), idempotency (second run no-op), fuse skip, key empty, NPC elsewhere/dead, refusal, max_tokens, validation retry then fail, quest tag parse/strip/invalid N, injection text neutralised in prompt, context whitelist (no background/infamy/secret faction), romance age safety, exception swallowed; admin endpoints RBAC (strict admin for PUT settings, `npcs:update` memory), memory length | QA Test | DONE | `services/locations-service/app/tests/test_npc_ai_pipeline.py`, `test_npc_ai_admin.py` | B6, B7, B8 | Pass without key/network; total runtime small (no sleeps) |
| R1 | Review: code + cross-service contracts + security checklist + builds/tests + live check (post with gate → reply appears with mark/buttons; key empty → no reply, mechanics intact) | Reviewer | IN_PROGRESS (review #1 FAIL → fixed, awaiting re-review) | all of the above | all | PASS per CLAUDE.md; live verification with a real key only if the owner provides one locally, otherwise with the mocked client / key-empty path |

Counts: Backend 8, Frontend 7, DevSecOps 1, QA 3, Reviewer 1. Parallelism: B1, B2, B3, D1 start together; B4/B5 after B3; F1 can start from the contracts right away (mocks), F2–F7 after their backend deps.

---

## 5. Review Log

### Review #1 — 2026-12-18
**Result:** FAIL (one blocking finding, small fix; everything else is correct and works live)

#### Issues Found
| # | Severity | File:line | Description | Assigned To | Status |
|---|---|---|---|---|---|
| 1 | MEDIUM (blocking) | `services/locations-service/app/npc_ai_context.py` `_example_lines` (SQL `... n.is_root = 0 AND n.action_type IS NULL ... LIMIT 2`) | Voice samples take up to 2 **non-root** nodes of the active dialogue tree, picked by sort order. A plain node can sit inside any branch (fork outcome, after-quest reveal, secret told on a specific path). That breaks the owner's rule «другие ветки в контекст не кладутся (нечего выболтать)» and §3.6 «Never included: other dialogue branches», and the AI reply is a **public** post. Fix: use only the root greeting (`root.npc_text`), or only nodes directly reachable from the root with no condition/quest link. Add a test: a non-root branch node's text never appears in `static_text`. | Backend Developer (+ QA test) | FIXED |
| 2 | LOW | `services/frontend/app-chaldea/src/types/npcAi.ts` (`NpcAiReplyLogItem`), `components/Admin/NpcAiAdminPage/NpcAiAdminPage.tsx:399` | The backend returns `location_id` in the replies log (added at PM's request so the log links to the posts). The TS type doesn't have it and the log only links to the character's post history. Fix: add `location_id: number` and a «К посту» link `/location/{location_id}`. | Frontend Developer | FIXED |
| 3 | LOW (note) | `services/locations-service/app/crud.py` `ai_reply_marks_for_posts` | `ai_reply.actions` and `offered_quest` (title) go to every viewer in the feed JSON; only the UI hides them (§3.0-Q2). The reply text is public anyway, so the risk is small. Optionally send `actions`/`offered_quest` only when the viewer owns `character_id`. | — | NOTE |
| 4 | LOW (note) | `services/locations-service/app/npc_ai.py` `_claim` | A row claimed `pending` stays `pending` forever if the process restarts mid-reply. The UNIQUE claim blocks a retry, which is correct, but the admin log shows «В работе» for good. Acceptable for the pilot. | — | FIXED (see below) |

#### Pre-existing issues noted
- `visibility.require_private_access` passes when `character_id` is an NPC (`user_id IS NULL`, intended Q6 rule of FEAT-171), so it also covers the new capabilities endpoint. This was not introduced by this feature and was added to `docs/ISSUES.md` (LOW).
- The `LocationPage` opened directly on the Vite port `:5555` crashes (`location.neighbors.some` / `parties.flatMap`) because that origin has no API proxy. This is pre-existing code and a dev-only artefact. Through the gateway (`localhost:80`) there are no errors.

#### Business rules / contracts — verified
- Mechanics are never delayed: the AI task is added **last** to `BackgroundTasks` in both create paths, and gates and purposes are committed before it. Live: the gate opened and «Пост отправлен» showed at once.
- One reply per (post, NPC): `npc_ai_replies` UNIQUE claim, so an IntegrityError means no-op. Per-NPC lock + semaphore(3).
- Off switches: empty key (no row at all), settings.enabled, fuse, per-NPC toggle (re-read under the lock), dead/unconscious NPC, NPC elsewhere, post deleted. All end as a silent `skipped` with a reason. Nothing is raised: every exception becomes `failed` + log.
- The LLM can't trigger mechanics. The `[задание N]` tag is mapped only onto the server's offerable list. An unknown N is ignored. A refused-by-reputation NPC gets no actions and no quest. The purpose is downgraded to `chat` if the NPC doesn't offer it.
- Injection: every untrusted text has `<`/`>` neutralised inside tagged blocks, and RULES treat the post as data. Validation (Latin, gender words, markup, tags, `[` lines, length) + one retry. `refusal` / `max_tokens` → nothing is published.
- Whitelist: no `background`, infamy only for `bandit`/`fence`, factions with `is_secret = 0` only, quests via `_quest_cards` (faction-hidden already excluded), active quests show the current stage only. Exception: finding #1.
- Romance is forced closed when either age is < 18. Unknown or garbage age → not treated as minor (acceptable).
- Law summary: internal token, read-only (decay computed, not written), failure → omitted. Quartermaster probe: the player's `Authorization` is passed only in memory to the background task and never logged or stored. An expired token gives 401 → `None` → no «Интендант», silently.
- Capabilities vs the old `NpcProfileModal` rules: dialogue = active tree, trade = `get_npc_shop_items_player` non-empty (same reader as `/shop`), quests = quest cards ∪ dialogue quest ids ∪ turn-ins, role buttons 1:1, quartermaster open/silent. No `_refresh_quests` and no `/dialogue` (`talk_to`) call. Live, Петя's modal shows «Поговорить / Торговля / Интендант / Задания / Напасть», as the old rules give.
- RBAC: settings PUT `get_strict_admin_user`, GETs `npcs:read`, memory PUT/DELETE `npcs:update`, capabilities need JWT + owner/admin, last-id is public like the feed. All SQL is parameterised (the dynamic WHERE uses only fixed fragments).
- Raw SQL of the context builder was EXPLAINed against the real MySQL schema (factions, renown tiers, quests/stages, neighbours, dialogue nodes, NPC columns), so the try/except can't hide a column typo.
- Migrations: `060_npc_ai_fields` (17 chars) and `084_npc_ai_replies` (18 chars). `alembic heads` shows one head in each service, and the DB is at both heads. Downgrades drop exactly what upgrade adds (up/down/up was run by the developer).
- Frontend rules: new files are TS, Tailwind/design-system classes, no `React.FC`, no SCSS, every API call shows a Russian error (toast or inline with «Повторить»).
- Env: `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}` in both compose files, empty in `.env.example`, key never returned (`api_key_configured` bool) or logged.

#### Automated Check Results
- [x] `npx tsc --noEmit` (frontend container) — PASS
- [x] `npm run build` (frontend container) — PASS (only the existing chunk-size warning)
- [x] `py_compile` on all changed or new backend files (12 locations + migration, 5 character + migration) — PASS
- [x] `pytest` locations-service: `test_npc_ai_admin`, `test_npc_ai_pipeline`, `test_npc_ai_purposes`, `test_npc_capabilities`, `test_bp_tracking`, `test_post_drafts`, `test_post_skills`, `test_post_editing` — **435 passed** (incl. the 6 earlier failures in `test_bp_tracking` / `test_post_drafts` — PM's `ai_reply` pre-validator fix confirmed)
- [x] `pytest` character-service: `test_law_summary_internal`, `test_npc_ai_fields` — **78 passed**
- [x] No real API calls from tests: autouse `_npc_ai_offline` in `conftest.py` clears the key and forbids the real client
- [x] `docker compose config -q` — PASS
- [x] Live verification (Chrome, localhost:80) — PASS (see below)

#### Live Verification Results
- `/location/197` («Холм Эха») as Аэлис: chose «Диалог с НПС» → Петя. A «Цель обращения — Петя» select appeared with server options «Просто поговорить / Запрос на задания / Торговля / Интендант», marked «✦ отвечает сам». Chose «Торговля» and published an 863-char post: instant «Пост отправлен». «Петя обдумывает ответ…» showed, and the reply appeared on its own after ~8.6 s (WS). The source chip reads «Диалог с НПС: Петя — Торговля».
- Reply post: «Сгенерировано ИИ» in the footer. The buttons row is shown to the addressed character: **ТОРГОВЛЯ** highlighted + «Запрос на задания», «Интендант» small. «Торговля» opened Петя's shop directly and closing it went back to the feed. «Запрос на задания» opened the «Задания» window. An older chat-purpose reply shows only the small row (no primary), as designed.
- Petya's profile modal (one capabilities request): buttons «Поговорить, Торговля, Интендант, Задания, Напасть».
- Admin `/admin/npcs` → Петя: «Отвечает сам» checked, romance select (Не указано / Открыт / Застенчив / Закрыт / В браке / занят), «Память ИИ» tab shows the note about Аэлис with «Править / Стереть».
- `/admin/npc-ai`: spend «$0.0043 из $25.00 · ответов: 6», switch, limit, model, log with statuses (Ответил / Пропущен · fuse) and costs.
- 360 px (page in a 360-px iframe, since the window can't be resized): `/admin/npc-ai` and `/location/197` have no horizontal overflow (scrollWidth 345). The reply buttons row is 56–289 px. The composer select is `w-full` below `sm` (checked in code, not by screenshot).
- Console on `localhost:80`: no errors from this feature. The only entry is the existing `Received NaN` warning in `MobileHeader`'s `UnreadBadge`, which predates this feature.
- API usage in this review: 1 reply + 1 memory call (~$0.0015).

### Fixes after review #1 — 2026-12-18
- **#1 (blocking):** `npc_ai_context._example_lines` now returns only the active tree's root greeting (`get_active_dialogue_for_npc` → `npc_text`, HTML stripped); the SQL over non-root `dialogue_nodes` is removed, as is the unused `EXAMPLE_LINES_MAX`. Test `TestContext::test_voice_examples_only_root_greeting_never_other_branches` (`test_npc_ai_pipeline.py`) seeds a tree with a root and two plain non-root nodes: the root text is in `static_text`, neither branch text is in `static_text` or `user_text` (the old query would have leaked them).
- **#2:** `NpcAiReplyLogItem.location_id: number` added (`src/types/npcAi.ts`); each expanded log row has a «К посту» link to `/location/{location_id}` next to «Посты персонажа».
- **#4:** `npc_ai.expire_stale_pending(session)` — one `UPDATE npc_ai_replies SET status='failed', reason='stale', finished_at=now WHERE status='pending' AND created_at < now − STALE_PENDING_AFTER` (10 min, named constant), called lazily at the start of `GET /admin/npc-ai/replies` (the only place the stuck row is visible). The UNIQUE claim still blocks a second reply to that post. Assumes MySQL `created_at` (server `NOW()`) is UTC like the rest of the service's naive-UTC comparisons. Test `TestRepliesLog::test_stale_pending_marked_failed_fresh_kept` (`test_npc_ai_admin.py`).
- **Checks:** `py_compile` (npc_ai, npc_ai_context, main, both test files) — PASS; `pytest --asyncio-mode=auto` `test_npc_ai_pipeline` + `test_npc_ai_admin` + `test_npc_ai_purposes` + `test_npc_capabilities` — **199 passed** (197 + 2 new), no real API calls; frontend `npx tsc --noEmit` — PASS, `npm run build` — PASS.

### Review #2 — 2026-12-18
**Result:** PASS

- **#1 fixed:** `_example_lines` now reads only `root.npc_text` from `get_active_dialogue_for_npc`. The non-root `dialogue_nodes` SQL is gone. The new test checks that branch texts appear in neither `static_text` nor `user_text`.
- **#2 fixed:** `NpcAiReplyLogItem.location_id` added. The log row has a «К посту» link to `/location/{id}`; live it points to `/location/197`.
- **#4 fixed:** `expire_stale_pending` is one parameterised UPDATE (`pending` older than 10 min → `failed`/`stale`), called from `GET /admin/npc-ai/replies`, with a test. The UTC assumption holds: dev MySQL `TIMESTAMPDIFF(UTC_TIMESTAMP(), NOW()) = 0`.
- **#3** stays a note (accepted).

#### Automated Check Results
- [x] `pytest --asyncio-mode=auto` (`test_npc_ai_admin`, `test_npc_ai_pipeline`, `test_npc_ai_purposes`, `test_npc_capabilities`) — **199 passed**
- [x] `npx tsc --noEmit` — PASS
- [x] `npm run build` — PASS (exit 0)
- [x] Live verification — PASS

#### Live Verification Results
- New «Просто поговорить» post from Аэлис to Петя on `/location/197`: «обдумывает ответ…» showed, and the AI reply arrived after ~12 s (+1 «Сгенерировано ИИ» mark).
- `/admin/npc-ai`: the new row reads «Петя → Аэлис · Просто поговорить · Ответил · $0.0014», and the expanded row shows «К посту» → `/location/197`.
- Console on `localhost:80`: no errors (only the existing `UnreadBadge` NaN warning).
- 1 real reply this round.

---

## 6. Logging (in Russian)

[LOG] 2026-12-17 — PM: фича заведена; бизнес-правила согласованы с владельцем; этап 0 — сравнение моделей на реальных постах.
[LOG] 2026-12-17 — PM: этап 0 прогнан: 24 поста × Haiku 5.5 / Sonnet 5.5 (effort low). Стоимость 3000 ответов: Haiku ≈ $0.67, Sonnet ≈ $13.8; скорость 2.8 / 4.8 c. Все 8 попыток «взлома» отыграны в образе. Haiku: 1 латинская буква внутри слова, 2 раза «парень»; слепая таблица у владельца.
[LOG] 2026-12-17 — PM: владелец ответил на 5 вопросов архитектора: кнопки видит только обратившийся; тень видят только преступные роли (bandit→«Преступник», fence); остальное по умолчанию.
[LOG] 2026-12-17 — PM: романтика в пилоте (игра 21+, без откровенных сцен), поле «Отношение к романам» в карточке жителя.
[LOG] 2026-12-17 — PM: в пилот добавлены память «житель — персонаж» (отношение словами, только тон) и передача репутации персонажа в контекст.
[LOG] 2026-12-17 — PM: лимит на персонажа не нужен; только общий предохранитель расходов.
[LOG] 2026-12-17 — PM: владелец прочитал ответы — Haiku 5.5 + стиль устраивает; метка «Сгенерировано ИИ» видна игрокам.
[LOG] 2026-12-17 — PM: обращение = гейт «Поговорить с НПС» с подвыбором цели (задания/торговля/…); кнопки под ответом; ИИ не задерживает механику.
[LOG] 2026-12-17 — PM: развилки — вариант 1 на пилот, вариант 2 следующим шагом; выбор по тексту поста отклонён.
[LOG] 2026-12-17 — PM: добавлен блок стиля (выжимка style_guide + 6 фрагментов постов игроков) и автопроверка ответа с одной переделкой (латиница в слове, угадывание пола, разметка). Прогон 3 колонки: haiku $0.68, haiku+стиль $0.94, sonnet+стиль $14.5 за 3000 ответов; после проверки 0 брака. Таблица results_style/blind.md.
[LOG] 2026-12-17 22:40 — Codebase Analyst: анализ завершён (секция 2): затронуты locations-service (основное), character-service (галочка), frontend, env; SDK anthropic 2.22.0 совместим с pydantic 1.10 / Python 3.10 (dry-run в контейнере без конфликтов); цель обращения — по образцу skill_uses отдельной таблицей по post_id; память и репутация — источники найдены, закон читается только через character-service.
[LOG] 2026-12-17 23:30 — Architect: спроектировано: 2 миграции (character 060, locations 084), 5 новых таблиц, эндпоинт возможностей жителя как единый источник целей обращения, фоновая обработка с одним ответом на пару «пост — житель», предохранитель расходов; 20 задач (8 backend, 7 frontend, 1 devsecops, 3 QA, ревью); 5 открытых вопросов с вариантами по умолчанию.
[LOG] 2026-12-17 23:55 — Backend Dev: B1 готово — колонки characters.npc_ai_enabled (NOT NULL, 0) и npc_romance (VARCHAR(10), open/shy/closed/taken), миграция 060_npc_ai_fields (up/down/up на dev-БД прошли); поля в NpcCreate/NpcUpdate (неверное значение романа → 422, пустая строка → не указано, явный null у галочки → выкл.), в создании, карточке админки и списке НПС.
[LOG] 2026-12-17 23:55 — Backend Dev: B2 готово — GET /characters/internal/{id}/law-summary?region_id= (X-Internal-Token) → {jailed, wanted_level, wanted_label}; только чтение (затухание розыска считается, не пишется), 401 без токена, 404 неизвестный персонаж, 422 без region_id. Существующие тесты НПС и закона: 292 passed.
[LOG] 2026-12-17 — QA Test: Q1 готово — test_npc_ai_fields.py (43 теста: создание/карточка/правка/список, допустимые значения романа, пустая строка → NULL, null у галочки → выкл., 422 с русским сообщением, инъекции, сверка колонок с миграцией 060) и test_law_summary_internal.py (35 тестов: токен 401, 404, 422, уровни по границам 039, разделение регионов, затухание считается и не пишется, тюрьма по jailed_until и по сроку, НПС → 0). 78 passed; вместе с соседними тестами НПС/закона/экономики НПС — 952 passed. Багов не найдено.
[LOG] 2026-12-17 — Backend Developer: B3 — 5 таблиц и модели, миграция 084_npc_ai_replies (upgrade/downgrade/upgrade на dev-БД прошли, строка настроек 25.00 / claude-haiku-5-5 на месте); anthropic 2.22.0 в образе; ANTHROPIC_API_KEY в config.
[LOG] 2026-12-17 — Backend Developer: B4 — npc_capabilities.py + GET /locations/npcs/{id}/capabilities; на 6 жителях (торговец-квестодатель, герой-квестодатель, торговец, 2 телепортиста, пустой) совпало с тем, что показывает окно жителя; ai_replies переключается галочкой и общим выключателем.
[LOG] 2026-12-17 — Backend Developer: B5 — npc_purposes в обоих путях создания поста (422/400 проверены вживую), запись в post_npc_purposes вместе с гейтами, метки npc_purposes/ai_reply в ленте локации и «последних постах» (проверено временными строками, удалены).
[LOG] 2026-12-17 — Backend Developer (DevSecOps D1): ANTHROPIC_API_KEY в обоих compose-файлах (`:-`, не обязателен), .env.example с пустым значением; docker compose config валиден. Отступления от контракта — в §3.14.
[LOG] 2026-12-17 — Backend Developer: прогнаны тесты постов/гейтов/move_and_post (594) и файлы с закреплённой головой миграций (487) — всё зелёное; в 7 тестах голова миграций передвинута на 084_npc_ai_replies.
[LOG] 2026-12-17 — Frontend Developer: F1 готово — типы в `src/types/npcAi.ts`, API в `src/api/npcAi.ts` (возможности жителя с кэшем на страницу, last-id, событие WS, все админ-эндпоинты для F4/F6/F7); `Post` получил `npc_purposes` / `ai_reply`.
[LOG] 2026-12-17 — Frontend Developer: F2 готово — в «Действиях в посту» под выбранным жителем «Диалога с НПС» выбор «Цель обращения» (подписи с сервера, по умолчанию «Просто поговорить») и пометка «отвечает сам»; цель уходит в `npc_purposes` в `move_and_post` (единственный путь создания поста на фронте); снятый житель убирает цель; ошибка загрузки — красным с «Повторить». В черновик цель не сохраняется: черновик хранит только текст (навыки тоже не сохраняются).
[LOG] 2026-12-17 — Frontend Developer: F3 готово — в чипе «Диалог с НПС» исходного поста «Имя — Торговля»; у ответа жителя «Сгенерировано ИИ» в углу (видно всем, и в «последних постах» на главной); кнопки и карточка задания с «Взять» — только у персонажа, к которому обращались; кнопки открывают нужное окно через новый `initialAction` у `NpcProfileModal` (закрытие такого окна закрывает всё).
[LOG] 2026-12-17 — Frontend Developer: F5 готово — WS `npc_ai_reply` → колокольчик со ссылкой на локацию и перечитывание ленты; опрос `posts/last-id` раз в 20 с при видимой вкладке; «{Имя} обдумывает ответ…» до прихода ответа или 90 с. tsc и build в контейнере прошли.

[LOG] 2026-12-17 — Frontend Developer: F4 готово — окно жителя берёт кнопки из одного запроса `capabilities` (вместо dialogue/shop/quests/dialogue-quest-ids/turn-ins/probe интенданта); ролевые кнопки, телепорт и интендант (open/silent) — по ответу сервера, «Напасть» не тронут; запрос свежий при каждом открытии (кэш страницы обновляется для редактора поста); ошибка — красным с «Повторить».
[LOG] 2026-12-17 — Frontend Developer: решения PM — «Взять» под ИИ-ответом теперь открывает окно «Задания» жителя (все проверки, включая групповые, как там); роль `bandit` подписана «Преступник», в репутации «у преступников».
[LOG] 2026-12-17 — Frontend Developer: F6 готово — в «Основном» галочка «Отвечает сам» и «Отношение к романам» (Не указано / Открыт / Застенчив / Закрыт / В браке / занят); новая вкладка «Память ИИ» у каждого сохранённого жителя: список заметок, правка до 1500 знаков со счётчиком, «Стереть» с подтверждением (кнопки только с `npcs:update`).
[LOG] 2026-12-17 — Frontend Developer: F7 готово — страница /admin/npc-ai «ИИ-жители» (доступ `npcs:read`, плитка в разделе «Квесты и НПС»): выключатель, лимит $, модель (менять — только роль admin), расход за месяц с полосой, плашки «Ключ не задан» и «Предохранитель сработал», журнал ответов с фильтрами (статус, ID жителя), раскрытием текстов и пагинацией. Ссылок на сами посты нет — в журнале нет location_id; есть ссылка на историю постов персонажа. tsc и build в контейнере прошли; живую проверку не делал — эндпоинты B8 ещё не готовы.
[LOG] 2026-12-17 — Backend Developer: B6 — промпты (правила и стиль прототипа + задания/память/репутация/романы/цель), примеры стиля скопированы в сервис; контекст только из белого списка; тень — лишь скупщику и преступнику (флага «преступная роль» в данных репутации нет — набор фиксированный); роман принудительно «закрыт», если кому-то меньше 18.
[LOG] 2026-12-17 — Backend Developer: B7 — фоновая обработка в обоих путях создания поста (последней задачей): одна строка на пару «пост — житель», очередь на жителя, не больше 3 одновременно, предохранитель до вызова и учёт после каждого вызова, пост жителя, колокольчик + WS, перезапись памяти; любая ошибка — статус строки и лог.
[LOG] 2026-12-17 — Backend Developer: B8 — posts/last-id, админка ИИ-жителей (настройки — только админ, журнал с location_id по просьбе PM, память: просмотр/правка/стирание), ai_source в жалобах, имя жителя в метках цели в ленте.
[LOG] 2026-12-17 — Backend Developer: живая проверка на localhost (Петя, id 33, «Холм Эха», персонаж Аэлис): гейт открыт сразу (ответ на пост 0.28 с), ответ жителя через ~8 с с меткой ai_reply и предложенным заданием «Гонец до заката»; второй пост — житель помнит ночлег и письмо (память), кэш сработал; предохранитель 0 → skipped/fuse; пустой ключ → ни строки, ни вызова. 4 вызова, $0.0028. Нашлось английское слово «barely» в ответе — проверка ответа ужесточена. Тесты постов/гейтов/модерации: 654 passed. У Пети на localhost оставлено «Отвечает сам».

[LOG] 2026-12-17 — QA: Q2+Q3 готовы — 4 новых файла в locations-service (test_npc_ai_purposes 25, test_npc_capabilities 46, test_npc_ai_pipeline 80, test_npc_ai_admin 46 = 197 тестов), общий помощник tests/npc_ai_helpers.py (SQLite-копии таблиц, MySQL-апсерты переводятся на лету, фальшивый клиент модели). В conftest добавлена страховка: ключ очищается и настоящий клиент запрещён в каждом тесте — реальных вызовов API нет. Новые + соседние файлы постов/гейтов/переходов: 797 пройдено.
[LOG] 2026-12-17 — QA: полный прогон locations-service: 5969 пройдено, 6 упало — регрессия в старых тестах (не в коде игры): test_bp_tracking (4) и test_post_drafts::TestArchiveOnSendInsideMoveAndPost (2) падают — PostResponse.ai_reply пытается прочитать атрибут у MagicMock-поста; валидатор pre=True в schemas.PostResponse покрывает списки, но не ai_reply. Передано PM.
[LOG] 2026-12-18 00:10 — Reviewer: начал проверку (код, контракты, безопасность, миграции, тесты, живая проверка).
[LOG] 2026-12-18 00:20 — Reviewer: tsc и build прошли; py_compile прошёл; тесты locations 435 passed (6 прежних падений исправлены), character 78 passed; одна голова миграций в каждом сервисе.
[LOG] 2026-12-18 00:25 — Reviewer: живая проверка: пост Аэлис Пете с целью «Торговля» — гейт сразу, «обдумывает ответ…», ответ через ~9 с с меткой «Сгенерировано ИИ» и кнопками (Торговля выделена, открывает магазин; «Запрос на задания» — окно заданий); окно жителя, админка НПС (галочка, романы, память ИИ) и /admin/npc-ai работают; на 360 px без переполнения.
[LOG] 2026-12-18 00:30 — Reviewer: обнаружен старый баг (require_private_access пускает character_id = НПС), добавлен в ISSUES.md (LOW).
[LOG] 2026-12-18 00:32 — Reviewer: проверка завершена, результат FAIL — в примеры голоса жителя попадают реплики из любых веток диалога (утечка веток в публичный пост); плюс мелочь: в журнале админки нет ссылки на пост (location_id не в типе).
[LOG] 2026-12-18 — Backend Developer: исправлено замечание ревью №1 — в примеры голоса жителя идёт только корневое приветствие активного диалога, реплики других веток больше не читаются; тест на это добавлен.
[LOG] 2026-12-18 — Backend Developer: «зависшие» строки журнала (pending старше 10 минут после перезапуска) при открытии журнала помечаются failed/stale; тест добавлен. 199 тестов ИИ-жителей прошли.
[LOG] 2026-12-18 — Frontend Developer: в журнале ответов админки появилась ссылка «К посту» на локацию (location_id в типе); tsc и build прошли.
[LOG] 2026-12-18 00:40 — Reviewer: повторная проверка — исправления на месте; 199 тестов ИИ-жителей, tsc и build прошли; вживую новый пост Пете получил ответ (~12 с), в журнале есть «К посту». Результат PASS, статус REVIEW.

---

## 7. Completion Summary (in Russian)

Пилот ИИ-ответов НПС готов, ревью #2 PASS (2026-12-18).

- Жителю ставится галочка «Отвечает сам» и поле «Отношение к романам», есть вкладка «Память ИИ».
- В гейте «Поговорить с НПС» выбирается цель обращения. Житель отвечает постом (Claude Haiku 5.5 + стиль игроков) с пометкой «Сгенерировано ИИ».
- Кнопки под ответом видит только обратившийся персонаж.
- Житель помнит персонажа и знает его репутацию; тень видят только «Преступник» и «Скупщик».
- Админка «ИИ-жители» (/admin/npc-ai): включение, месячный предохранитель трат ($25), журнал ответов.
- Ключ на прод приходит из секрета GitHub `ANTHROPIC_API_KEY`: шаг деплоя пишет его в `.env` на сервере.
- Дальше: этап 2 — кнопки развилок дерева под ИИ-постом; слухи между НПС; НПС-компаньоны.
