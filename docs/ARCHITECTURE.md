# Chaldea - Architecture Overview

## What is Chaldea?

Chaldea - это браузерная RPG-игра с микросервисной архитектурой. Игроки создают персонажей, исследуют мир, прокачивают навыки, экипируют предметы и сражаются друг с другом в пошаговых PvP-боях.

## Tech Stack

| Компонент | Технология |
|-----------|-----------|
| **Backend** | Python 3, FastAPI (все 10 сервисов) |
| **Frontend** | React 18 + Vite + Redux Toolkit |
| **Основная БД** | MySQL 8.0 (единая для всех сервисов) |
| **Документная БД** | MongoDB 6.0 (логи боёв, снапшоты) |
| **Кэш/Стейт** | Redis 7 (состояние боёв, Pub/Sub) |
| **Очереди** | RabbitMQ (уведомления, Celery broker) |
| **Фоновые задачи** | Celery (worker + beat) + in-process asyncio-цикл свипера таймаутов в battle-service (FEAT-163) |
| **API Gateway** | Nginx |
| **Хранилище файлов** | S3-совместимое (s3.twcstorage.ru) |
| **Оркестрация** | Docker Compose (single instance) |

## Service Map

```
                          +-----------+
                          |   Nginx   |
                          | (port 80) |
                          +-----+-----+
                                |
        +-----------+-----------+-----------+-----------+
        |           |           |           |           |
   +----+----+ +----+----+ +----+----+ +----+----+ +----+----+
   |Frontend | |  User   | | Battle  | |AutoBattle| |  Photo  |
   | :5555   | | :8000   | | :8010   | | :8011    | | :8001   |
   +---------+ +----+----+ +----+----+ +----+----+ +----+----+
                    |           |           |           |
        +-----------+-----------+-----------+-----------+
        |           |           |           |
   +----+----+ +----+----+ +----+----+ +----+----+
   |Character| |Char Attrs| | Skills | |Inventory|
   | :8005   | | :8002    | | :8003  | | :8004   |
   +---------+ +----------+ +--------+ +---------+
        |
   +----+----+ +----+----+
   |Locations| |Notific. |
   | :8006   | | :8007   |
   +---------+ +---------+

   Infrastructure:
   [MySQL :3306] [MongoDB :27017] [Redis :6379] [RabbitMQ :5672]
   [Adminer :8081] [MongoExpress :8082] [RedisInsight :5540]
```

## API Gateway Routes (Nginx)

| Path | Service | Port |
|------|---------|------|
| `/users/` | user-service | 8000 |
| `/photo/` | photo-service | 8001 |
| `/attributes/` | character-attributes-service | 8002 |
| `/skills/` | skills-service | 8003 |
| `/inventory/` | inventory-service | 8004 |
| `/characters/` | character-service | 8005 |
| `/locations/` | locations-service | 8006 |
| `/notifications/` | notification-service | 8007 |
| `/battles/` | battle-service | 8010 |
| `/media/` | Static files | - |
| `/` (catch-all) | frontend (Vite dev) | 5555 |

Специальная настройка для `/notifications/` - streaming (SSE), без буферизации, таймаут 3600s.

## Database Architecture

**Единая MySQL-база `mydatabase`** - все сервисы подключаются к одной БД, но работают со своими таблицами:

### Таблицы по сервисам

| Сервис | Таблицы |
|--------|---------|
| user-service | `users`, `users_character`, `users_avatar_preview`, `users_avatar_character_preview` |
| character-service | `characters` (+ `reputation_min_tier`, `reputation_kill_points` — FEAT-197), `character_requests`, `races`, `subraces`, `classes`, `starter_kits`, `titles`, `character_titles`, `level_thresholds`, `econ_*` (экономика, FEAT-181…194; `econ_banks` + `loan_min_reputation_tier`), `teleport_links` (+ `min_reputation_tier`), репутация FEAT-197: `character_reputation`, `reputation_log`, `reputation_settings`, `reputation_tiers`, `reputation_actions`, `reputation_npc_role_weights` (читаются locations-service напрямую SQL), закон FEAT-198 (миграция `039_law`): `character_wanted`, `law_settings`, `law_levels`, `law_crimes`, `law_encounters`, `law_jail_terms`, `law_log` + `characters.jailed_until`, `jail_region_id`, `law_encounter_id` (две из них читаются остальными сервисами как блокировка активности), тень FEAT-199 (миграция `040_shadow_renown`): `shadow_settings`, `region_suspicion`, `character_renown`, `renown_tiers`, `renown_log` + колонки снимка в `law_crimes` (`character_renown` / `renown_tiers` читает locations-service SQL-ом); скрытность FEAT-201 (миграция `041_stealth`): новые поля в `shadow_settings`, `law_crimes.stealth_reduction_pct`; тюрьма страны FEAT-202 (миграция `042_country_prison`): 3 поля в `law_settings`, `law_jail_terms.facility` / `country_id` / `district_id`, `characters.jail_district_id` (читается locations-service SQL-ом для перемещений внутри тюрьмы); патрули стражи FEAT-204 (миграция `044_guard_patrols`): `guard_patrols`, `guard_patrol_points`, `law_settings.patrols_enabled` / `patrol_encounter_hold_min` (читает `LocationNeighbors` / `Locations` / `Districts` locations-service SQL-ом); физические караваны и налёты FEAT-211 (миграция `050_physical_caravans`): `econ_caravans` + `is_physical`, `route`, `route_index`, `current_location_id`, `next_move_at`, `hold_started_at`, `guard_count`, `stolen_units`, `raid_paid` и др. (читает locations-service SQL-ом для гейта поста «caravan»), `econ_regions.trade_gate_location_id`, `econ_caravan_raids`, `econ_caravan_raid_shares`, `econ_caravan_guard_templates`, `econ_fences` (настройки скупщика; читает locations-service SQL-ом). Сам character-service для маршрутов и удержания читает SQL-ом `LocationNeighbors` / `Locations` / `action_gates` / `post_gate_requests`, для восстановления итога налёта — `battles.caravan_raid_id` / `battle_participants`, для тюков — `items.is_stolen` / `bale_group`; охрана караванов из игроков FEAT-212 (миграция `051_caravan_escorts`): `characters.escort_caravan_id` (пишет только character-service; battle-, locations-, inventory-service читают как причину блокировки `caravan_escort`, party-service — чтобы не показывать охранника в отрядах на локации; у всех откат на старую схему без колонки), `econ_caravan_escorts` (найм, статус, плата/надбавка), `econ_caravan_messages` (караванный канал), `econ_caravan_raids` + `escort_ids`, `faction_done`, действия репутации `caravan_escort` / `caravan_defense`; морские пути FEAT-213 (миграция `052_sea_ships`): `sea_ships` (корабль = локация-палуба + НПС-капитан, состояние у причала / в море по морским зонам), `sea_ship_stops`, `sea_passes` (билет / матрос / заяц по рейсам), `sea_settings` — locations-service читает `sea_ships` / `sea_passes` / `sea_ship_stops` SQL-ом (`sea_read.py`) для прохода порт↔палуба и страницы локации; сам character-service читает `Locations.is_port` / `is_sea_zone` / `port_sea_zone_id`, `LocationNeighbors` между зонами и `posts` (пост матроса) SQL-ом; шторма и морские монстры FEAT-214 (миграция `053_sea_storms_raids`): `sea_storm_seas` (настройка шторма по морю = региону LS), `sea_storms` + `sea_storm_zones` (активные/закончившиеся шторма и накрытые зоны; locations-service читает SQL-ом для «В море неспокойно»), `sea_raids` (налёт монстров, строка на группу боя), новые колонки `sea_settings` (шторма/сезоны/налёты) и `sea_ships` (`hold_until`, `storm_hold_since`, `storm_extra_minutes`, `storm_post_floor_id`); character-service читает `location_mob_spawns` зоны (шансы нападения) и `battles.sea_raid_id` |
| character-attributes-service | `character_attributes` (+ `stealth` — FEAT-201, миграция `009_add_stealth`, читается character-service SQL-ом) |
| skills-service | `skills`, `skill_ranks`, `skill_rank_damages`, `skill_rank_effects`, `character_skills` |
| inventory-service | `items` (+ `is_mask` — FEAT-199, читается character-service SQL-ом; + `stealth_modifier` — FEAT-201, миграция 035; + `is_stolen`, `bale_group` — FEAT-211, миграция 037, 12 краденых тюков), `character_inventory`, `equipment_slots`, `gathering_skills`, `gathering_skill_ranks`, `character_gathering_skills` (FEAT-128) |
| locations-service | `Countries`, `Regions`, `Districts`, `Locations`, `LocationNeighbors`, `posts`, `gathering_nodes`, `gathering_sessions` (FEAT-128), `origin_countries` (FEAT-154), `post_drafts` (FEAT-156), `post_gate_requests` (FEAT-159), `post_versions` (FEAT-160), `quests` (+ `reputation_reward`, `min_reputation_tier` — FEAT-197), `house_plots` (+ `min_reputation_tier` — FEAT-197), `Regions.jail_location_id` (FEAT-198, отделение стражи края), `quests` + `min_fame_tier`, `fame_reward` (FEAT-199), `Countries.prison_district_id` (FEAT-202, миграция 057, тюрьма страны; читается character-service SQL-ом) |
| notification-service | `notifications` |
| battle-service | `battles` (+ `pause_reason`, `paused_by_admin`, `dungeon_session_id`, `law_encounter_id` — FEAT-198; `caravan_raid_id` — FEAT-211, миграция 010; `sea_raid_id` — FEAT-214, миграция 011), `battle_participants` (+ `dropped_out_at` — читается ещё тремя сервисами как снятие блокировки боя), `battle_turns` |

**MongoDB** (`mydatabase`):
- `battle_logs` - логи ходов боёв
- `battle_snapshots` - снапшоты персонажей на момент начала боя

**Redis**:
- `battle:{id}:state` - текущее состояние боя (JSON)
- `battle:{id}:snapshot` - кэш снапшота
- `battle:{id}:turns` - ZSET номеров ходов
- `battle:deadlines` - ZSET дедлайнов всех боёв
- Pub/Sub: `battle:{id}:your_turn` - оповещение о ходе

## Time & Timezones

**Инвариант: все контейнеры работают в UTC. Переменная `TZ` не задана нигде и задаваться не должна.**

Проверяется так (должно не выводить ничего):

```bash
grep -nE "^[[:space:]]*-?[[:space:]]*TZ[=:]" docker-compose.yml docker-compose.prod.yml
```

(Простой `grep -n "TZ"` теперь находит сами предупреждающие комментарии в обоих compose-файлах —
поэтому проверять надо именно присваивание переменной.)

Почему это важно, а не просто «принято»:

- Колонки `created_at` / `updated_at` / `deadline_at` — это MySQL `DATETIME`/`TIMESTAMP`, у них
  **нет часового пояса**. Значение в них правильное только потому, что и `NOW()` в MySQL, и
  `datetime.utcnow()` в Python дают UTC.
- Pydantic v1 сериализует наивный `datetime` без смещения: клиент получает
  `"2026-03-23T10:23:58"` — строку, по которой невозможно понять пояс.
- Поэтому клиент (`services/frontend/app-chaldea/src/utils/serverDate.ts`) по договорённости
  трактует строку без смещения как **UTC**. Строку со смещением (`Z`, `+03:00`) он разбирает как
  есть и повторно не сдвигает.

**Что сломается, если кто-нибудь задаст `TZ` любому сервису.** MySQL и Python начнут писать в те
же колонки местное время, но метка уедет клиенту всё так же без смещения — и клиент всё так же
прочитает её как UTC. Каждая дата в игре сместится на величину пояса: возраст постов и лента
локации, онлайн-статус игроков, кулдауны сбора и перемещения, таймер хода в бою, игровой
календарь. **Ни исключения, ни ошибки в логах, ни падения теста** — цифры просто станут неверными,
и обнаружит это только игрок. Хуже того, сместятся только новые записи: база окажется смесью
UTC и местного времени без признака, где что.

Это же относится к `ENV TZ` в Dockerfile, монтированию `/etc/localtime` и `default-time-zone`
в конфиге MySQL.

**Как сделать правильно, если пояс всё-таки понадобится.** Сначала бэкенд должен начать отдавать
смещение явно (FEAT-161 Stage 2 — бэкенд эмитит UTC-offset во всех сервисах, включая ~22 места с
ручным `.isoformat()`), и только после этого `TZ` перестанет быть опасным. Клиентский парсер
написан терпимым к смещению заранее, ровно ради этого перехода.

Отдельно: **игровой календарь — это не часовые пояса.** Игровое время (196 реальных дней = 1
игровой год) считается в `locations-service` как разность двух наивных UTC-меток. Пояс на него не
влияет и влиять не должен.

## Inter-Service Communication

### HTTP (синхронно)

```
user-service ──> character-service (профиль персонажа)
               ──> locations-service (детали локации)
               ──> character-service (FEAT-212: публичные `/users/{id}/characters` и чужой
                      `/users/{id}/profile` берут внутренний `short_info?masked=true` — у охранника
                      каравана локация застывает на месте найма, блокировка охраны скрыта)

party-service (FEAT-212, без HTTP: `/party/by-location` читает `characters.escort_caravan_id`
                      SQL-ом и прячет охранников каравана; без колонки — запрос без фильтра)
party-service ──> locations-service (FEAT-237: `GET /locations/internal/action-gate` — гейт
                      `party_invite` лидера при приглашении в отряд; env `LOCATIONS_SERVICE_URL`)
inventory-service ──> locations-service (FEAT-237: тот же маршрут, гейт `trade` при предложении обмена)

character-service ──> inventory-service (создание инвентаря)
                  ──> skills-service (назначение навыков)
                  ──> character-attributes-service (создание атрибутов)
                  ──> user-service (привязка персонажа к юзеру)
                  ──> locations-service (FEAT-154: проверка стартовой точки при подаче и
                      одобрении заявки, текущий игровой год из /locations/game-time;
                      FEAT-156: DELETE /locations/admin/drafts/by_character/{id} —
                      очистка черновиков постов при удалении персонажа, шаг 4.5 в
                      delete_character;
                      все ссылки graceful — недоступность сервиса не блокирует заявку
                      и не отменяет удаление персонажа)
                  ──> battle-service (FEAT-198: POST /battles/internal/guard — бой со стражей;
                      проход закона опрашивает GET /battles/internal/{id}/result)
                  ──> locations-service (FEAT-198: _prepare_move при переводе в тюрьму и
                      возврате после бегства — отмена добычи, намерений, группы)
                  ──> battle-service (FEAT-211: POST /battles/internal/caravan-raid — бой налёта
                      на караван (команда 0 — налётчики, 1 — охрана; гейт поста «caravan» тратит
                      battle-service); проход караванов опрашивает GET /battles/internal/{id}/result
                      для налётов в статусе fighting — страховка от потерянного колбэка;
                      FEAT-212: + `escort_character_ids` — игроки-охранники в команду 1, ответ
                      возвращает реально поставленных; итог читает `fallen_character_ids`)
                  ──> inventory-service (FEAT-211: POST /inventory/internal/characters/{id}/items —
                      краденые тюки налётчикам после победы; повтор при сбое в проходе караванов)
                  ──> battle-service (FEAT-214: POST /battles/internal/sea-raid — бой морских
                      монстров на палубе (команда 0 — игроки, 1 — скрытые мобы, ≤ 5 на сторону);
                      проход кораблей опрашивает GET /battles/internal/{id}/result для налётов
                      в статусе fighting)
                  ──> character-attributes-service (FEAT-214: POST /attributes/internal/storm-damage —
                      урон шторма по HP/выносливости после коммита прохода; сбой → WARNING)

locations-service ──> character-service (игроки в локации)
                  ──> character-attributes-service (стамина для перемещения, refund_stamina при cancel/battle-interrupt — FEAT-128)
                  ──> character-service (FEAT-212: GET /characters/internal/{id}/profile +
                      X-Internal-Token — реальная локация/блокировка для move, move_and_post,
                      drop, pickup; публичный /characters/{id}/profile маскирует охранника;
                      при 404 — откат на публичный)
                  ──> inventory-service (FEAT-128: gathering/award на finalize, free_slots_check на старте, gathering-skills на старте для расчёта бонусов)

                  ──> character-service (FEAT-197: /characters/internal/reputation/apply —
                      репутация за задание после коммита)
                  ──> character-service (FEAT-199: /characters/internal/fame/apply —
                      слава за задание после коммита)
                  ──> character-service (FEAT-198: update_location получает source; его 409
                      «в тюрьме / остановлен стражей» пробрасывается игроку, из ответа —
                      law_encounter; FEAT-202: перемещение заключённого внутри района тюрьмы
                      страны тоже идёт через update_location)
                  ──> inventory-service (FEAT-211: DELETE /inventory/{character_id}/items/{item_id}
                      с JWT игрока — продажа краденого тюка скупщику, A14
                      POST /locations/npcs/{npc_id}/fence/sell; при сбое зачисления тюк возвращается)
                  (FEAT-211, без HTTP: гейт поста «caravan» и цены скупщика читают таблицы
                      character-service `econ_caravans`, `econ_fences`, `econ_goods_groups` SQL-ом)
                  (FEAT-213, без HTTP: проход порт↔палуба корабля и отметки на странице локации читают
                      character-service `sea_ships`, `sea_passes`, `sea_ship_stops` SQL-ом; character-service
                      перепроверяет переход в update_location под блокировкой корабля;
                      FEAT-214: «В море неспокойно» у порта — `sea_storm_zones` ⋈ `sea_storms`)

inventory-service ──> character-attributes-service (модификаторы при экипировке)

battle-service ──> locations-service (FEAT-128: /internal/cancel-gathering при pvp_attack — отменяет добычу victim перед созданием боя)

battle-service ──> character-attributes-service (боевые характеристики)
               ──> character-service (профиль)
               ──> skills-service (данные навыков)
               ──> inventory-service (экипировка, предметы)
               ──> character-service (FEAT-197: /characters/internal/npc-status/{id} с battle_id
                      и killer_character_ids — смерть NPC и репутация за убийство;
                      FEAT-198: стражник не умирает, а оглушается, + преступление/розыск;
                      FEAT-199: контракт тот же, внутри — бросок свидетелей)
               ──> character-service (FEAT-198: /characters/internal/law/battle-result — итог
                      боя со стражей после цикла смерти NPC; aborted при принудительном завершении)
               ──> character-service (FEAT-211: POST /characters/internal/caravans/raid-result —
                      итог боя с тегом battles.caravan_raid_id при завершении и aborted при
                      принудительном завершении; fire-and-forget, сбой не ломает конец боя;
                      FEAT-212: + `fallen_character_ids` — выбывшие охранники; то же поле в
                      GET /battles/internal/{id}/result)
               ──> character-service (FEAT-214: POST /characters/internal/sea/raid-result — итог
                      боя с тегом battles.sea_raid_id, aborted при принудительном завершении;
                      3 повтора, сбой не ломает конец боя)

dungeon-service ──> character-service (FEAT-212: профиль для входа в данж — GET
                      /characters/internal/{id}/profile + X-Internal-Token, при 404 — публичный)

autobattle-service ──> battle-service (состояние боя, отправка действий; FEAT-212: флаг
                      участника `autobattle_forbidden` в состоянии боя (охранник каравана в налёте)
                      → /register отвечает 403; /unregister и /speed — только владелец персонажа)

notification-service ──> user-service (список юзеров для рассылки)
```

### RabbitMQ (асинхронно)

- `user_registration` queue: user-service -> notification-service (welcome-уведомление)
- `general_notifications` queue: notification-service -> notification-service consumer (рассылка)
- Celery broker: battle-service -> celery-worker (сохранение логов в MongoDB)
- Свипер таймаута хода (FEAT-163): фоновый asyncio-цикл **внутри** battle-service (`main.py:5379`), не Celery beat — у celery-worker нет реквизитов MySQL. За тик: разбор просроченных дедлайнов из Redis-ZSET `battle:deadlines`, keep-alive замороженных боёв, почасовая сверка с MySQL. Подробности — `docs/services/battle-service.md`.

**Примечание:** RabbitMQ consumers в character-service, skills-service, inventory-service и character-attributes-service **закомментированы**. Изначально планировалась асинхронная коммуникация, но сервисы перешли на HTTP.

## CI/CD Pipeline

GitHub Actions (`.github/workflows/ci.yml`):

```
Push to main
    ↓
[Test] — parallel pytest for each backend service
    ↓ all pass
[Deploy] — SSH to VPS → git pull → docker compose up --build -d
```

### Environments

- **Dev** (`docker-compose.yml`): Vite dev server, hot reload, exposed ports, dev tools (Adminer, MongoExpress, RedisInsight)
- **Prod** (`docker-compose.yml` + `docker-compose.prod.yml`): static frontend build in Nginx, HTTPS (Let's Encrypt), no volume mounts, no exposed service ports, no dev tools

### Секреты и fail-fast

Два секрета обязательны и **ни у одного больше нет публичного значения по умолчанию** (FEAT-169).
Оба генерируются одинаково: `openssl rand -hex 32`. Заглушки и комментарии — в `.env.example`;
реальные значения живут только в `.env`, который в `.gitignore`.

**`JWT_SECRET_KEY` — обязателен везде, включая локальную разработку.**
В `docker-compose.yml` он объявлен как `${JWT_SECRET_KEY}` без fallback'а. Если ключа нет в `.env`,
Compose подставит **пустую строку** (не «отсутствие переменной»), поэтому `user-service/auth.py`
проверяет значение на непустоту и падает с `RuntimeError` — пустой секрет считается таким же
отсутствующим, как и незаданный. Практический вывод: **после `git pull` добавьте `JWT_SECRET_KEY`
в локальный `.env` до следующего `docker compose up`**, иначе user-service уйдёт в crash-loop, а
вместе с ним перестанет работать всё, что проверяет JWT (остальные сервисы валидируют токен
через `GET /users/me`). Причина в `docker logs user-service` — одной строкой.
Форму `${JWT_SECRET_KEY:?err}` здесь намеренно **не** используем: она роняет `config`/`ps`/`down`
для всего стека, что хуже по эргономике, чем один контейнер с внятной ошибкой в логе.

**`INTERNAL_SERVICE_TOKEN` — общий секрет для вызовов сервис-сервис** (заголовок `X-Internal-Token`,
проверка `verify_internal_token`: пусто → 503, неверный → 401). Потребителей 13.
- **dev:** в `docker-compose.yml` сохранён fallback, свежий клон поднимается из коробки.
- **prod:** в `docker-compose.prod.yml` у каждого потребителя стоит строгая форма
  `${INTERNAL_SERVICE_TOKEN:?...}`. **Это роняет весь стек, а не один контейнер:** без переменной
  не отработают ни `up`, ни `config`, ни `ps`, ни `down`. Так и задумано — прод не должен
  подниматься на публично известном значении, — но помнить об этом нужно, потому что при пустом
  `.env` на VPS не получится даже остановить стек штатной командой.

**Пре-флайт перед пушем в `main`** (деплой на прод автоматический):
```
docker compose -f docker-compose.yml -f docker-compose.prod.yml config \
  | grep -E "JWT_SECRET_KEY|INTERNAL_SERVICE_TOKEN"
```
Оба должны резолвиться в реальные значения; строк `your-secret-key` и `dev-internal-token-change-me`
в выводе быть не должно ни одной.

### Prod Server

- Domain: `fallofgods.top`
- VPS path: `~/rpgroll`
- SSL: Let's Encrypt via certbot container (auto-renewal every 12h)

## Authentication

- **JWT tokens** (HS256) с access (20h) и refresh (7d) токенами
- Секретный ключ — **только из окружения** (`JWT_SECRET_KEY`), значения по умолчанию нет; без него user-service не стартует (см. «Секреты и fail-fast» выше). Прежняя запись про захардкоженный `"your-secret-key"` устарела: ключ ротирован на проде 2026-09-19, публичный fallback убран из compose в FEAT-169
- Токены хранятся в `localStorage` на фронтенде
- Аутентификация реализована **только в user-service** и **notification-service** (через HTTP-вызов к user-service)
- Большинство эндпоинтов других сервисов **не защищены** аутентификацией

## Game Domain

### Основные игровые сущности

1. **Расы (7):** Человек, Эльф, Драконид, Дворф, Демон, Бистмен, Урук
2. **Подрасы (16):** По 2-3 подрасы на расу (Норды, Ост, Ориентал и т.д.)
3. **Классы (3):** Воин, Ловкач, Маг
4. **Создание персонажа:** Заявка -> модерация (approve/reject) -> создание персонажа с инвентарём, навыками и атрибутами
5. **Мир:** Countries -> Regions -> Districts -> Locations (граф соседей с стоимостью перемещения)
6. **Бои:** Пошаговые PvP с навыками (атака/защита/поддержка), предметами, эффектами, кулдаунами
7. **Экономика регионов** (character-service, `econ_*`; подробно — `docs/services/character-service.md`): книга
   счетов, живые регионы (6-часовой пересчёт), торговцы, банки, события, монетный двор и квота, караваны, заказы
   гильдии. У каждого участвующего региона — доли классов жителей (бедные / зажиточные / богатые, FEAT-194): они
   задают спрос, налог, стабильность, покупательную способность и **норму богатства**; излишек денег сверх нормы
   облагается налогом с накоплений в казну (деньги не сжигаются), квота сезона и часть грантов страны идут регионам ниже
   нормы, доли медленно дрейфуют (мобильность). Игрок видит только слова и полоску без чисел.
8. **Репутация в регионах** (FEAT-197, character-service — владелец, locations-service читает SQL-ом): 8 ступеней от
   «Вне закона» до «Легенда края», источники — задания, сдача в гильдию, убийство NPC, ручные правки staff;
   отголосок в регионы той же страны, забывание отрицательной репутации. Гейты на NPC, задания, участки, займы и
   телепорты, скидки / наценки и срез скупки у торговцев, «Вне закона» — отказ в торговле. Игрок видит ступень и
   полоску без чисел; права `reputation:*` (user-service `0033`).
9. **Закон: розыск, стража, тюрьма** (FEAT-198, этап 2а; всё состояние — в character-service, остальные сервисы
   видят его только как блокировку активности `jail` / `law_encounter`). Убийство мирного NPC — преступление:
   розыск в крае (5 ступеней, линейный ленивый спад). Розыскиваемого или «вне закона» персонажа, вошедшего в локацию
   с живым стражником (перемещение, быстрое перемещение, Мастер Телепорта), стража останавливает в той же транзакции,
   что и вход: штраф в казну края, сдача (тюрьма края `Regions.jail_location_id`), бегство (возврат назад), бой
   (internal-бой battle-service с колбэком). Без ответа 24 ч — авторазрешение. Стражники не погибают — оглушаются
   на 6 ч. В тюрьме можно только писать посты в своей локации; выход — срок, побег (шанс, перерыв, продление) или
   залог у банкира. Деньги — операции книги `law_fine` / `law_bail`. Админка — права `reputation:*`.

   **FEAT-202 — два учреждения.** Отделение стражи края (`Regions.jail_location_id`, одна локация) и тюрьма страны
   (`Countries.prison_district_id` — район с вложенными подрайонами и их локациями). Ступень розыска ≥
   `law_settings.country_prison_min_level` (по умолчанию «Злодей») → тюрьма страны, ниже → отделение; нет
   предпочтительного — другое; нет обоих — сдаться нельзя. Выбор — один `law_facility.resolve_jail` в
   character-service. В тюрьме страны нет залога, шанс побега × 0.5, перерыв 12 ч, но можно ходить и писать посты
   по всему району (снимок района в `characters.jail_district_id` и сроке, переназначение тюрьмы на сидящих не
   влияет).

   Поток перемещения:
   ```
   Игрок → locations: move_and_post / quick_move → character: PUT update_location {new_location_id, source}
            TX: строка FOR UPDATE; тюрьма/встреча → 409; смена локации; evaluate_entry →
                law_encounters + characters.law_encounter_id → COMMIT → уведомление law_encounter
          ← пост + law_encounter → окно стражи
   Бой:   choice=fight → character: стражник лечится, встреча fighting → battle: POST /internal/guard
          конец боя → npc-status (нокаут, −300, розыск) → POST /characters/internal/law/battle-result
          проигрыш → _prepare_move (locations) → TX: перенос в тюрьму, jailed_until, розыск 0, срок
          (страховка — проход закона опрашивает /battles/internal/{id}/result)
   Тюрьма (FEAT-202): resolve_jail(край встречи, ступень) → Regions.jail_location_id | Countries.prison_district_id →
          проверка «район в этой стране, в поддереве есть локации» → камера (вход района или первая локация) →
          TX: перенос + срок (facility, country_id, district_id) + characters.jail_district_id
   Ход в тюрьме страны: locations move_and_post / quick_move → jail + цель в поддереве jail_district_id →
          PUT update_location → character: FOR UPDATE, та же проверка поддерева → смена локации (иначе 409)
   ```

   **FEAT-204 — патрули стражи.** Стражник ходит по маршруту (по кругу / туда-обратно) или по зоне (район или набор
   локаций, случайный сосед по `LocationNeighbors` внутри зоны), раз в 20 мин ± 25 % (у каждого свой интервал).
   Шаг делает проход закона; стражник стоит, пока оглушён / в бою / его держит встреча (`pending` — не дольше
   `patrol_encounter_hold_min` = 30 мин, `fighting` — до конца). Пришедший патруль бросает обнаружение FEAT-203 на
   каждого разыскиваемого в локации, **включая игроков не в сети**; игрок видит только «скоро уйдёт / ненадолго /
   надолго» (`patrol_departure`). Рубильник — `law_settings.patrols_enabled`.
   ```
   econ_scheduler (60 с) → law_pass.run_pass → _guard_patrols: guard_patrols.next_move_at ≤ now (≤ 200)
     Txn A: патруль FOR UPDATE → стражник FOR UPDATE → занят? (KO / мёртв / бой / встреча) → +2 мин
            → цель (маршрут / зона; точка погони _override_target) → UPDATE characters → next_move_at → COMMIT
     Txn B_i (каждый игрок в новой локации, ≤ 200): FOR UPDATE → check_patrol_arrival (блокировки, дом, бой →
            пропуск) → бросок FEAT-203 → law_encounters(source=patrol, стражник = пришедший) → COMMIT →
            «Вас заметил патруль стражи в «…»» (law_encounter) | slipped в law_log без уведомления
   Игрок: GET /characters/npcs/by_location (опрос 60 с) → patrol_departure; locations client/details — проброс поля
   Админ: GET/PUT /characters/admin/npcs/{id}/patrol, POST …/patrol/step («Шаг сейчас»; npcs:read / npcs:update)
   ```
10. **Тень: свидетели, маски, подозрение, слава** (FEAT-199, этап 2б; всё в character-service). Убийство мирного
    NPC (и нокаут стражника через «Нападение») сначала проходит **один бросок свидетелей на группу**. С FEAT-201
    формула мультипликативная: база по `Locations.marker_type` (100 / 70 / 40 / 25) × (1 − снижение от стата
    «Скрытность» `character_attributes.stealth`, эффективного через `stat_caps`, с очками подклассов Ассасин /
    Фокусник / Агент до капа) × узнаваемость славы × размер группы, зажим 5…100 %. Маска (`items.is_mask` на шлеме,
    в интерфейсе «Скрывает личность») — только анонимность. Бегство от стражи — скрытность + ловкость, побег из
    тюрьмы — скрытность; раскрытие дела × (1 − снимок снижения на строке преступления). В бою скрытность не действует.
    Замечено без маски — репутация и розыск сразу (как в 2а); незамечено / в маске — отложенное дело в `law_crimes`
    (снимок с теми же ключами), подозрение края растёт, проход закона раз в сутки бросает раскрытие (шанс растёт с
    подозрением), через 3 дня дело закрывается. Бой встречи со стражей и выключатель — всегда «замечено». Слава
    (публичная ступень; задания, положительная репутация) и дурная слава (скрытая; каждое преступление). Порог
    «Мин. слава» у заданий (locations-service). Игрок видит только слова, без чисел; админка — права `reputation:*`.

    ```
    Убийство: battle → PUT npc-status → character TX: переход alive→dead → shadow_crud.npc_kill_consequences
               ├─ не преступление → apply_reputation (+ слава)
               ├─ замечено без маски / принудительно → apply_reputation + register_crime(reported) + дурная слава
               └─ незамечено / в маске → register_crime(unwitnessed|masked, снимок) + дурная слава + подозрение края
              COMMIT → уведомления (ступень, розыск, law_unseen / law_masked, fame_tier)
    Раскрытие: econ_scheduler → law_pass._reveal_crimes (next_roll_at ≤ now) → TX: бросок →
               reveal_crime (условный UPDATE → apply_reputation по сохранённому ключу + apply_crime_wanted)
               или +1 сутки / закрыто после reveal_until → COMMIT → law_revealed
    Задание:   locations complete_quest COMMIT → POST /characters/internal/fame/apply {fame:quest:cq:N}
    ```

    **Общие байтовые копии кода** (сверяет `scripts/check_econ_copies.sh`): `econ_core.py` и
    `tests/econ_contract_cases.py` (character, inventory, locations, dungeon), `econ_ledger.py` sync (character,
    inventory) и async (locations, dungeon), `stat_caps.py` (канон character-attributes-service + battle, dungeon и с
    FEAT-199 character-service), `reputation_core.py` (character + locations). `shadow_core.py` копий не имеет.
    Вне скрипта: `activity_lock.py` (4 копии, сверяет тест паритета locations-service) и FEAT-202 SQL поддерева тюрьмы
    `SQL_PRISON_LOCATIONS` (character-service `law_facility.py` = locations-service `crud.py`, текст байт в байт).

### Character Progression

- Пассивный опыт -> уровни (по таблице LevelThreshold)
- 10 stat points за уровень
- Прокачка атрибутов: strength, agility, intelligence, endurance, health, mana, energy, stamina, charisma, luck, stealth (FEAT-201; только вне боя — свидетели, бегство, побег). Отрицательные значения в запросе прокачки → 422
- Дерево навыков с рангами (бинарное ветвление)
- Экипировка с модификаторами (13 типов слотов + 10 быстрых слотов)
