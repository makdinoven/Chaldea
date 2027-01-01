# character-service

**Порт:** 8005
**Технологии:** FastAPI, SQLAlchemy (sync), PyMySQL, httpx, aio_pika (не используется)
**Путь:** `/home/dudka/chaldea/services/character-service/`

## Назначение

Управление персонажами: создание (через заявки на модерацию), профили, уровни, титулы, расы/подрасы/классы.

## Структура файлов

```
character-service/app/
├── main.py               # FastAPI app, все эндпоинты
├── models.py             # SQLAlchemy модели (8 моделей)
├── schemas.py            # Pydantic схемы
├── crud.py               # CRUD и бизнес-логика
├── economy_api.py        # FEAT-181: роутер API экономики (публичная валюта + /admin/economy/*)
├── economy_crud.py       # FEAT-181: сводка, счета, журнал, эмиссия/корректировка, настройки
├── reputation_core.py    # FEAT-197: чистая математика репутации (байтовая копия в locations-service)
├── reputation_crud.py    # FEAT-197: apply_reputation, гейты, чтения игрока/админа, настройки
├── reputation_api.py     # FEAT-197: роутер репутации (игрок / админ / internal)
├── reputation_decay.py   # FEAT-197: почасовой проход забывания (из econ_scheduler)
├── reputation_notify.py  # FEAT-197: уведомления о смене ступени (sync pika)
├── law_core.py           # FEAT-198: чистая математика закона (розыск, ступени, шансы, залог, валидация)
├── law_crud.py           # FEAT-198: розыск, преступления, встреча со стражей, тюрьма, побег/залог, staff, настройки
├── law_flows.py          # FEAT-198: потоки с HTTP (выбор, отправка в тюрьму, итог боя, авторазрешение)
├── law_api.py            # FEAT-198: роутер закона (игрок / админ / internal)
├── law_pass.py           # FEAT-198: проход планировщика закона (из econ_scheduler)
├── law_notify.py         # FEAT-198: уведомления закона (sync pika)
├── law_facility.py       # FEAT-202: где держать осуждённого — отделение стражи края или тюрьма страны (resolve_jail)
├── patrol_core.py        # FEAT-204: чистая математика патрулей (валидация, интервал ± разброс, шаг маршрута/зоны, подсказка)
├── patrol_crud.py        # FEAT-204: шаг патрульного (step_guard), проверка прибывшим патрулём, подсказка, админ-конфиг
├── patrol_api.py         # FEAT-204: админ-роутер патрулей (GET/PUT /admin/npcs/{id}/patrol, POST …/step)
├── battle_client.py      # FEAT-198: HTTP-клиент к battle-service (бой со стражей, опрос итога)
├── shadow_core.py        # FEAT-199: чистая математика тени (свидетели, раскрытие, подозрение, слава; без копий)
├── shadow_crud.py        # FEAT-199: оркестратор преступления, раскрытие/закрытие, подозрение края, staff, настройки
├── renown_crud.py        # FEAT-199: слава и дурная слава (add_renown — единственная точка записи), чтения
├── shadow_api.py         # FEAT-199: роутер тени (игрок / админ / internal fame)
├── stat_caps.py          # FEAT-199: 4-я байтовая копия FEAT-195 (канон — character-attributes-service)
├── presets.py            # МЁРТВЫЙ КОД: реальный источник статов — колонка subraces.stat_preset
├── locations_client.py   # HTTP-клиент к locations-service (FEAT-154), всё graceful
├── config.py             # Настройки из env
├── database.py           # Подключение к БД
├── producer.py           # Публикация в RabbitMQ (уведомления)
├── rabbitmq_consumer.py  # ЗАКОММЕНТИРОВАН (в main.py не импортируется)
├── alembic/              # Миграции, version_table = alembic_version_character
├── tests/                # Pytest тесты
└── requirements.txt
```

## API Endpoints

⚠️ Ниже перечислены не все эндпоинты сервиса — только игровое ядро. Административные блоки (NPC, mob-templates, mob-packs, active-mobs, бестиарий, телепорты, логи) в этот документ не вынесены; источник истины — `app/main.py`.

**Уровни (2026-10-25).** `level_thresholds.required_experience` — опыт ВСЕГО для уровня (со 2-го); подъём уровня
(`crud.check_and_update_level`) сравнивает с ним суммарный пассивный опыт, несколько уровней за раз. Админка
«Уровни и опыт» (`/admin/levels`): `GET/PUT /characters/admin/levels/thresholds` (`characters:read` / `characters:update`),
PUT заменяет таблицу целиком (уровни подряд со 2-го, опыт строго растёт). Набранные уровни не отнимаются; игрокам, у
кого опыт ниже порога их уровня, он подтягивается до порога (`crud.raise_xp_to_level_thresholds`, пишет в
`character_attributes`). Полоска профиля (`main.level_progress`): набрано в уровне (не меньше 0) / шаг уровня,
`exp_to_next_level` — осталось, `max_level` — выше таблицы.

**Награды мобов (2026-10-25).** Мобы дают только опыт: `gold_reward` в `mob_templates` остаётся, но battle-service его
больше не выплачивает, а из админки поле убрано. `POST /characters/admin/mob-templates/fill-xp[?dry_run=true]`
(`mobs:manage`) ставит опыт по формуле шаблонам, у которых он 0: обычный 20 + 6 × уровень, элитный ×3, босс ×10
(`crud.default_mob_xp`); заданный вручную опыт не трогается.

### Валидация заявки (FEAT-154)

Общий валидатор используется и в `POST /requests/`, и в `PUT /requests/{id}`. Порядок: **владение (403) -> Pydantic (422) -> домен (400)** — он нагружен смыслом, тест на 403 при чужом `user_id` проверяет именно его.

- Существование `id_race`, `id_class`, `id_subrace` **и** принадлежность подрасы выбранной расе
- `name` — 1..20 символов после `strip()`; валидатор **записывает очищенное имя обратно** в payload, иначе `"   " + 20 символов` прошло бы проверку и упало на `String(20)` с MySQL 1406
- `appearance` непустой, `age` в 1..100000, `sex` из `male`/`female`/`genderless`
- `skitaltsy_since_segment` в 0..7; `skitaltsy_since_year` не позже текущего игрового года и не раньше рождения персонажа — **обе границы пропускаются**, если locations-service не ответил
- Лимит 5 персонажей: `users_character` (таблица user-service, при ошибке запроса — пропуск, как в claim) **плюс** свои заявки `creation` в статусе `pending`
- `origin_id` — только `> 0`; существование межсервисно **не проверяется**
- Рост вне диапазона подрасы и нехарактерная для подрасы страна **не блокируют** ничего — это подсказки на клиенте, решение принимает модератор


### Заявки на создание персонажа
| Метод | Путь | Auth | Описание |
|-------|------|------|----------|
| POST | `/characters/requests/` | игрок | Создать заявку. Порядок проверок: владение (403) -> Pydantic (422) -> доменная валидация (400). Проверяет существование расы/подрасы/класса, принадлежность подрасы расе, лимит 5 персонажей, стаж и стартовую точку |
| POST | `/characters/requests/claim` | игрок | Заявка на присвоение существующего персонажа (NPC) |
| GET | `/characters/requests/my` | игрок | Свои заявки со статусом и причиной отказа. **Объявлен ДО `/requests/{request_id}`**, иначе `my` парсится как int |
| PUT | `/characters/requests/{id}` | владелец | Отредактировать и переотправить отклонённую заявку. `status` -> `pending`, `rejection_reason` очищается. 403 не владелец · 404 нет заявки · 409 статус не `rejected` |
| POST | `/characters/requests/{id}/approve` | `characters:approve` | Одобрить заявку (полный workflow, см. ниже) |
| POST | `/characters/requests/{id}/reject` | `characters:approve` | Отклонить заявку. Тело `{"reason": "..."}` необязательно, ≤1000 символов (иначе **400** с русским текстом, не 422). Отклонить можно только `pending` — иначе **409**. Публикует уведомление игроку |
| GET | `/characters/moderation-requests` | админ | Все заявки на модерации (без пагинации) |
| GET | `/characters/moderation-requests/count` | `characters:approve` | FEAT-232: `{pending}` — число заявок (создание и присвоение) в статусе `pending`, счётчик плитки «Заявки» |

### Управление персонажами
| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/characters/{id}/full_profile` | Полный профиль с уровнем, атрибутами, титулом. **FEAT-171 (C1, optional-auth):** владелец, админ/модератор с `characters:read` и NPC получают прежнее тело; любой другой зритель — `PublicProfileResponse` (`id`, `name`, `level`, `active_title`, `active_title_rarity`, `avatar`). Ключей `currency_balance`, `stat_points`, `level_progress`, `attributes` в его ответе **нет** (именно отсутствуют, а не null). Несуществующий персонаж → 404 |
| GET | `/characters/{id}/profile` | Профиль с данными пользователя; `character_class_id` (1 воин, 2 плут, 3 маг) — для миниатюр на 3D-столе данжа ; FEAT-212: охранник каравана замаскирован (локация найма, без блокировки охраны) |
| GET | `/characters/internal/{id}/profile` | То же тело с реальными `current_location_id`/`activity_lock` (+ `X-Internal-Token`; locations, dungeon) |
| GET | `/characters/{id}/short_info` | Краткая инфо (имя, аватар, локация). **FEAT-171 (C4, D7):** `currency_balance` убран **безусловно, для всех** — маршрут читают сервис-в-сервис, поэтому optional-auth тут не годится. Баланс отдаёт только двойник `/characters/internal/{id}/short_info` |
| GET | `/characters/{id}/race_info` | Раса, подраса, класс, уровень |
| GET | `/characters/list` | Список всех персонажей |
| GET | `/characters/search?q=` | Поиск в шапке сайта (публично): до 8 персонажей игроков (никогда NPC и мобов — `is_npc`), по вхождению в имя, сначала совпадения с начала; `q` 2–50 символов (иначе 422), `%`/`_` экранируются. Поля: id, name, avatar, level, race_name, subrace_name, class_name. Один запрос, без обращений к соседям |
| DELETE | `/characters/{id}` | Удалить персонажа. **FEAT-181 C8:** весь баланс уходит проводкой `character_deleted` в казну его локации (иначе «Казна Скитальцев»), счёт персонажа помечается неактивным — в той же транзакции, что и удаление строки. То же делает `DELETE /characters/admin/npcs/{id}` |
| PUT | `/characters/internal/{id}/deduct_points` | Списать stat points (internal, `X-Internal-Token`) |
| GET | `/characters/internal/{id}/full_profile` | **FEAT-171 (C1i):** двойник `GET /characters/{id}/full_profile` для межсервисных вызовов. Тело общее с публичным маршрутом (общий хелпер `_build_full_profile`), но остаётся полным после того, как Pass B утончит публичный ответ. Требует `X-Internal-Token` (пустой env → 503, неверный заголовок → 401), nginx отдаёт 403 снаружи. Вызывающий — character-attributes-service (`perk_evaluator`, `/upgrade`) |
| GET | `/characters/internal/{id}/short_info` | **FEAT-171 (C4i):** двойник `GET /characters/{id}/short_info`, **всегда с `currency_balance`** — именно он питает `/users/me` и счётчик золота в шапке, когда Pass B уберёт баланс из публичного тела. Та же защита `X-Internal-Token`. Вызывающие — user-service (`_fetch_character_short`) и locations-service |

### Журнал и история постов (FEAT-095, приватность — FEAT-171)
| Метод | Путь | Auth | Описание |
|-------|------|------|----------|
| GET | `/characters/{id}/logs` | владелец / админ-модератор с `characters:read` / NPC | Журнал событий персонажа. **FEAT-171 (C8, Q4a):** в описаниях и `metadata` лежат лут, золото и опыт, поэтому маршрут закрыт жёстко: чужой и гость → **403** «Эти данные доступны только владельцу персонажа», несуществующий персонаж → **404** «Персонаж не найден» (проверка существования идёт раньше проверки владения, чтобы 403 vs 404 не работал оракулом) |
| GET | `/characters/{id}/post-history` | публично (optional-auth) | История отыгрышных постов. **FEAT-171 (C7, Q4b):** сами посты публичны, но `xp_earned` отдаётся только владельцу, админу/модератору и на NPC — у чужого этого ключа в элементах списка нет (`schemas.PublicPostHistoryItem`). Несуществующий персонаж → 404 |

### Локации
| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/characters/by_location?location_id=X` | Персонажи в локации |
| PUT | `/characters/internal/{id}/update_location` | Обновить текущую локацию (internal, `X-Internal-Token`, nginx 403 снаружи). FEAT-198: тело `{new_location_id, source?: "move"\|"quick_move"}`, строка персонажа берётся `FOR UPDATE`; в тюрьме или при ожидающей встрече со стражей → **409** с текстом блокировки; при реальной смене локации — проверка стражи (`law_crud.evaluate_entry`) в той же транзакции; ответ дополнен `law_encounter` (объект или null). FEAT-203: проверка — `law_crud.check_entry` с броском обнаружения; ответ дополнен `law_slipped: bool` (true — стража не заметила). FEAT-202: заключённый тюрьмы страны может перемещаться внутри поддерева своего района (`characters.jail_district_id`), остальное — 409. См. «Law» |
| GET | `/characters/admin/{id}` | FEAT-200: один персонаж игрока в форме строки `/characters/admin/list` (`AdminCharacterListItem`), `characters:read`; NPC/моб или неизвестный id → 404 «Персонаж не найден». Путь с конвертером `{character_id:int}`, поэтому не перекрывает `/characters/admin/list`, `/admin/npcs` и др. Используется карточкой `/admin/characters/:id` |
| POST | `/characters/admin/{id}/move` | Перенос персонажа в произвольную локацию (админ, `characters:teleport`). Гасит намерения и заявки в покидаемой локации, отменяет сбор ресурсов, сбрасывает кулдаун перехода, пишет `admin_teleport` в `character_logs`. Отказ 409, если персонаж в бою или в подземелье; та же локация — no-op без записей |

### Титулы
| Метод | Путь | Описание |
|-------|------|----------|
| POST | `/characters/titles/` | Создать титул |
| GET | `/characters/titles/` | Все титулы |
| GET | `/characters/{id}/titles` | Титулы персонажа |
| POST | `/characters/{id}/titles/{title_id}` | Назначить титул |
| POST | `/characters/{id}/current-title/{title_id}` | Установить текущий титул |

### Метаданные и справочники
| Метод | Путь | Auth | Описание |
|-------|------|------|----------|
| GET | `/characters/metadata` | публично | Все расы, подрасы с атрибутами |
| GET | `/characters/races` | публично | Расы с подрасами. На каждой подрасе, помимо `stat_preset`/`image`: `distinctive_features`, `height_min`, `height_max`, `typical_origin_ids` (FEAT-154) |
| GET | `/characters/classes` | публично | Список классов (`id_class`, `name`, `description`). Заменил фиктивный `INITIAL_CLASSES` на фронтенде |
| GET | `/characters/{id}/public` | публично (optional-auth) | Данные одного персонажа для «паспорта». Путь с суффиксом `/public`, чтобы не конфликтовать с `/list`, `/races`, `/classes`, `/metadata`, `/starter-kits`. **FEAT-171 (C3):** `granted_kit` и `granted_kit_is_snapshot` остаются публичными, а `starting_attributes` и `starting_attributes_is_snapshot` отдаются только владельцу, админу/модератору с `characters:read` и на NPC — у чужого этих ключей в JSON нет (`schemas.CharacterPublicStrangerResponse`). **FEAT-199:** всем зрителям — `fame_tier_code`, `fame_tier_name` (ступень славы, «Безвестный» без строки; числа нет) |

### Стартовые наборы (FEAT-154)
| Метод | Путь | Auth | Описание |
|-------|------|------|----------|
| GET | `/characters/starter-kits` | публично | Без параметров — **только наборы классов по умолчанию** (`origin_id = 0`), то есть ровно тот набор строк, что был до фичи. `?include_origins=true` — все строки |
| GET | `/characters/starter-kits/resolve?class_id=&origin_id=` | публично | Разрешённый набор для пары. Возвращает `resolved_from` = `exact` \| `class_default` \| `none`. 404, если класса нет |
| PUT | `/characters/starter-kits/{class_id}` | `characters:update` | Записать набор класса по умолчанию (`origin_id = 0`). Контракт не менялся |
| PUT | `/characters/starter-kits/{class_id}/origins/{origin_id}` | `characters:update` | Создать/обновить набор для пары. 400 при `origin_id = 0` — дефолт пишется только эндпоинтом выше |
| DELETE | `/characters/starter-kits/{class_id}/origins/{origin_id}` | `characters:update` | Убрать переопределение, пара снова падает на дефолт класса. 404, если переопределения нет |
| GET | `/characters/starter-kits/coverage` | `characters:update` | Матрица заполненности (класс × происхождение) для контент-чеклиста. Не публичный: показывает состояние наполнения |

## Таблицы БД

- **characters** - персонажи (name, race, subrace, class, level, stat_points, avatar, current_location_id, currency_balance, is_npc, npc_role/npc_status, travel_cooldown_until)
- **character_requests** - заявки (status: pending/approved/rejected)
- **races** / **subraces** - расы и подрасы. ⚠️ Локальный сид (`docker/mysql/init/01-seed-data.sql`) содержит **отброшенный сеттинг** (7 рас, 16 подрас, мир «Ло-Ка»). Актуальные данные — только на проде: 10 рас, ~35 подрас, мир Каркарис. Разработка ведётся на дампе прод-базы
- **classes** (3) - Воин, Ловкач, Маг
- **starter_kits** - стартовые наборы, ключ — **пара** (`class_id`, `origin_id`), см. ниже
- **titles** - титулы
- **character_titles** - many-to-many персонаж<->титул
- **level_thresholds** - таблица опыт->уровень
- **character_reputation**, **reputation_log**, **reputation_settings**, **reputation_tiers**, **reputation_actions**, **reputation_npc_role_weights** — репутация в регионах (FEAT-197, миграция `038_reputation`), см. раздел «Region reputation» в конце
- **character_wanted**, **law_settings**, **law_levels**, **law_crimes**, **law_encounters**, **law_jail_terms**, **law_log** + колонки `characters.jailed_until`, `jail_region_id`, `law_encounter_id` — закон: розыск, стража, тюрьма (FEAT-198, миграция `039_law`), см. раздел «Law» в конце
- **shadow_settings**, **region_suspicion**, **character_renown**, **renown_tiers**, **renown_log** + 11 колонок снимка в `law_crimes` — тень: свидетели, нераскрытые преступления, подозрение края, слава и дурная слава (FEAT-199, миграция `040_shadow_renown`), см. раздел «Shadow» в конце
- FEAT-201 (миграция `041_stealth`): новые поля скрытности в `shadow_settings`, `law_crimes.stealth_reduction_pct`, `law_settings.escape_per_point_pct` по умолчанию 0.300 — см. раздел «Скрытность (FEAT-201)» в конце
- FEAT-202 (миграция `042_country_prison`): 3 настройки тюрьмы страны в `law_settings`, `law_jail_terms.facility` / `country_id` / `district_id`, `characters.jail_district_id` — см. «Тюрьма страны и отделение стражи (FEAT-202)» в конце
- FEAT-203 (миграция `043_guard_detection`): 10 настроек обнаружения в `law_settings` (`detect_*`) и `law_levels.detect_pct` — см. «Стража замечает не всегда (FEAT-203)» в конце
- **guard_patrols**, **guard_patrol_points** + `law_settings.patrols_enabled` / `patrol_encounter_hold_min`, индекс `law_encounters.ix_law_enc_guard` — патрули стражи (FEAT-204, миграция `044_guard_patrols`), см. «Патрули стражи (FEAT-204)» в конце
- FEAT-209 (миграция `048_npc_admin_ready`): `characters.npc_ready` TINYINT(1) NOT NULL DEFAULT 0, `npc_ready_at` DATETIME NULL (UTC), `npc_ready_by` VARCHAR(255) NULL (логин админа) — отметка «Готов» админки НПС, только в админских ответах; см. «Админка НПС: фильтр по стране/региону и «Готов» (FEAT-209)» в конце
- FEAT-210 (миграция `049_mob_admin_ready`): `mob_templates.admin_ready` TINYINT(1) NOT NULL DEFAULT 0, `admin_ready_at` DATETIME NULL (UTC), `admin_ready_by` VARCHAR(255) NULL — отметка «Готов» админки мобов, только в админских ответах; см. «Админка мобов: фильтр по стране/региону, спавны и «Готов» (FEAT-210)» в конце
- FEAT-227 (миграция `058_unique_mobs`): `mob_templates.is_unique` TINYINT(1) NOT NULL DEFAULT 0 (бэкфилл: все `tier='boss'` → 1) и таблица **unique_mob_deaths** — смерти уникальных мобов с историей сбросов; см. «Уникальные мобы (FEAT-227)» в конце

### Колонки, добавленные FEAT-154

Все колонки **nullable и без бэкфилла** — старый образ сервиса работает на новой схеме, откат безопасен в обе стороны.

| Таблица | Колонка | Назначение |
|---------|---------|-----------|
| `character_requests` | `origin_id INT NULL` | Происхождение. Указывает на `origin_countries.id` в **locations-service**, FK нет (граница владения) |
| | `start_location_id BIGINT NULL` | Выбранная игроком стартовая точка |
| | `skitaltsy_since_year INT NULL` | Внутримировой стаж: игровой год вступления в Скитальцы |
| | `skitaltsy_since_segment TINYINT NULL` | Сегмент года (0..7) |
| | `rejection_reason TEXT NULL` | Причина отказа модератора |
| `characters` | `origin_id INT NULL` | Копируется из заявки при одобрении |
| | `registered_at TIMESTAMP NULL` | **Системная** дата регистрации, ставится при одобрении. Отличается от внутримирового стажа. NULL у NPC и у всех персонажей, созданных до фичи |
| | `skitaltsy_since_year` / `skitaltsy_since_segment` | Копируются из заявки |
| | `granted_kit JSON NULL` | Замороженный слепок выданного набора, см. ниже |
| | `starting_attributes JSON NULL` | Замороженный слепок стартовых характеристик (пресет подрасы на момент одобрения), см. ниже |
| `subraces` | `distinctive_features TEXT NULL` | Отличительные особенности облика. Если пусто — паспорт/мастер показывают обычное `description` |
| | `height_min INT NULL` / `height_max INT NULL` | Характерный диапазон роста. Проверяется **только на клиенте**, мягкое предупреждение, отправку не блокирует |
| | `typical_origin_ids JSON NULL` | Массив `origin_countries.id` — характерные для подрасы страны. Нехарактерный выбор разрешён и лишь помечается как редкий |
| `starter_kits` | `origin_id INT NOT NULL DEFAULT 0` | `0` = набор класса по умолчанию |

**Миграции:** `019_char_registration` (колонки заявки/персонажа/подрасы), `020_starter_kit_origin` (`starter_kits.origin_id`, `characters.granted_kit`, пересборка уникального ключа), `021_starting_attributes` (`characters.starting_attributes`, чисто аддитивная, откат дропает колонку).

⚠️ **Порядок DDL в миграции 020 обязателен именно такой:** сначала создаётся парный `UNIQUE (class_id, origin_id)`, и только потом дропается старый одноколоночный уникальный индекс по `class_id`. Обратный порядок падает на MySQL с `(1553, "Cannot drop index 'class_id': needed in a foreign key constraint")` — FK `class_id -> classes.id_class` требует индекса по колонке, а в парном ключе `class_id` стоит слева и берёт эту роль на себя. `downgrade()` зеркалит порядок. Откат **лоссовый**: он удаляет все переопределения (`DELETE FROM starter_kits WHERE origin_id <> 0`) и все слепки `granted_kit`.

## Стартовые наборы: пара (класс × происхождение) — FEAT-154

Набор зависит не только от класса, но и от происхождения: воин из Шинзо и воин из Мидденгерда получают разную экипировку.

**Единственная точка разрешения — `crud.resolve_starter_kit(db, class_id, origin_id)`.** Никто не дублирует цепочку у себя:

```
1) точная пара (class_id, origin_id) -> resolved_from = "exact"
2) иначе набор класса по умолчанию (class_id, 0) -> resolved_from = "class_default"
3) иначе пустой набор -> resolved_from = "none"
```

Шаг 3 воспроизводит поведение до фичи: класс без строки в `starter_kits` просто не даёт ничего. Запрос с `origin_id = 0` считается `"exact"`, а не `"class_default"` — ни на что не откатывались.

Почему `origin_id = 0`, а не NULL: MySQL считает NULL-ы различными внутри UNIQUE-индекса, поэтому с nullable-колонкой в `starter_kits` можно было бы завести два конкурирующих дефолта для одного класса и получить недетерминированное разрешение. `origin_countries.id` — AUTO_INCREMENT и нуля не выдаёт.

### Заморозка выданного набора (`granted_kit`, правило 12d)

| Кто | Что использует |
|-----|----------------|
| Мастер создания, шаг «Путь» | резолвер — выдавать ещё нечего |
| Одобрение заявки | резолвер **ровно один раз**: один и тот же результат идёт и на выдачу, и в слепок |
| Паспорт | слепок `characters.granted_kit` |
| Паспорт, если `granted_kit IS NULL` | резолвер как запасной путь |

Паспорт — лорная запись «тебе это выдали при вступлении», а не живое отображение шаблона. Поэтому последующее редактирование набора в админке **не меняет** паспорта уже созданных персонажей. Так как выдача и слепок берутся из одного вызова резолвера, разойтись они не могут по построению.

Слепок хранит **только идентификаторы**: `{class_id, origin_id, resolved_from, items:[{item_id, quantity}], skills:[{skill_id}], currency_amount, granted_at}`. Названия, иконки и редкость по-прежнему резолвятся живыми запросами — переименованный предмет остаётся тем же предметом.

**Бэкфилла нет.** `granted_kit IS NULL` означает «персонаж создан до фичи»; `GET /characters/{id}/public` в этом случае резолвит набор на лету и отдаёт `granted_kit_is_snapshot: false`, чтобы клиент мог показать реконструкцию как реконструкцию. Бэкфилл из сегодняшнего дефолта класса **сфабриковал** бы запись о выдаче, которой не было.

### Заморозка стартовых характеристик (`starting_attributes`) — FEAT-155

Тот же принцип, что и у набора, и по той же причине.

| Кто | Что использует |
|-----|----------------|
| Мастер создания | пресет подрасы — начислять ещё нечего |
| Одобрение заявки | `crud.generate_attributes_for_subrace` **ровно один раз**: один результат идёт и в character-attributes-service, и в слепок |
| Паспорт | слепок `characters.starting_attributes` |
| Паспорт, если слепка нет | `subraces.stat_preset` как реконструкция, `starting_attributes_is_snapshot: false` |

**Ключи пресета и паспорта (FEAT-201).** `schemas.STAT_PRESET_KEYS` и `crud.PASSPORT_STAT_KEYS` — 11 статов: 10 прежних +
`stealth` (последним). `StatPreset.stealth` необязателен (по умолчанию 0) — старые пресеты остаются валидными; старые
слепки без скрытности просто не содержат ключа (`normalize_starting_attributes`). Проверка «сумма = 100» —
`@root_validator(skip_on_failure=True)`, суммирует **каждый** ключ ровно один раз (раньше это был валидатор поля
`luck`, зависевший от порядка ключей: новый последний ключ задвоил бы удачу); текст ошибки прежний —
«Сумма пресета должна быть равна 100, получено {total}». Запасной пресет `generate_attributes_for_subrace` (все по
10) содержит `stealth: 0`.

**`GET /characters/{id}/public` не ходит в character-attributes-service и не отдаёт текущие статы.** До FEAT-155 отдавал: блок «Оценка при вступлении» показывал актуальный билд персонажа, из-за чего подпись «Всего распределено: N из 100 очков подрасы» врала (N > 100 после вложенных очков), а чужая анкета раскрывала распределение очков игрока. Утечка закрыта в источнике — из ответа API просто нечего взять. Уровень (`level`) остаётся публичным: спойлером было распределение, а не УР.

**Бэкфилла нет** (по образцу D18). NULL означает «персонаж создан до фичи», и паспорт реконструирует пресет его подрасы, честно помечая это подписью «Запись восстановлена по пресету подрасы». Пресет известен и по смыслу равен стартовым характеристикам, поэтому реконструкция не выдумывает данные; но выдавать её за оригинал нельзя. Если у подрасы нет и пресета — `starting_attributes: null`, и блок не рисуется вовсе. Текущие статы не показываются ни при каком раскладе.

## Workflow создания персонажа (approve)

Распределённая неатомарная транзакция: один `db.commit()` в конце, вокруг него вызовы пяти сервисов. Критические шаги (атрибуты, привязка к пользователю) при провале откатывают транзакцию; остальные — graceful.

1. Заявка существует и в статусе `pending` (иначе 404 / 400), лимит персонажей не превышен (лимит настраивается переменной `MAX_CHARACTERS_PER_USER`; по умолчанию `0` = без ограничений, и проверка пропускается)
2. **Разрешить стартовый набор** — `crud.resolve_starter_kit(db, id_class, origin_id or 0)`, **ровно один вызов**. Результат идёт и на выдачу, и в слепок `granted_kit`. Тот же вызов делал мастер создания, поэтому выдаётся ровно то, что игроку показали
2.5. **Сгенерировать атрибуты по подрасе** — `crud.generate_attributes_for_subrace`, из колонки **`subraces.stat_preset`** (не из `presets.py`, он мёртв); при отсутствии пресета — все по 10 с warning. **Ровно один вызов**: результат идёт и в слепок `starting_attributes` (шаг 3), и в character-attributes-service (шаг 7)
3. Создать `Character` (`flush`) — с `currency_balance = 0` (золото набора — проводкой на шаге 11.5), `registered_at = utcnow()`, `origin_id` и `skitaltsy_since_*` из заявки, `granted_kit` = слепок набора, `starting_attributes` = слепок пресета. `avatar` берётся из заявки, при её отсутствии — `subraces.image`, затем `''`
4. *(шага 4 больше нет — генерация атрибутов поднята в 2.5, чтобы слепок и начисление шли из одного результата)*
5. HTTP -> **inventory-service**: создать инвентарь с предметами набора *(graceful)*
6. HTTP -> **skills-service**: назначить навыки набора + подрасовый `SUBRACE_SKILL_ID = 7` *(graceful)*
7. HTTP -> **character-attributes-service**: создать атрибуты *(критично — при провале rollback + 500)*
8. Обновить `character.id_attributes` (`flush`)
9. **Разрешить стартовую локацию** — цепочка ниже *(graceful)*
10. Статус заявки -> `approved` (`flush`)
11. HTTP -> **user-service**: создать связь user-character *(критично — при провале rollback + 500)*
11.5. **FEAT-181 C1:** `crud.post_starter_kit` — проводка `starter_kit` из казны региона стартовой локации (шаг 9; без локации — «Казна Скитальцев») персонажу, ключ `starter_kit:c:<id>`. Последний шаг перед коммитом, после всех HTTP-вызовов
12. `db.commit()` — единый коммит шагов 3, 8, 9, 10, 11.5
13. RabbitMQ: уведомление игроку *(не блокирует)*

Ответ, помимо `message`, содержит `current_location_id` и `location_warning`.

⚠️ Шаги 5-7 дублируются публикацией в RabbitMQ теми же данными. Консьюмеры реально работают и идемпотентны, но узкая гонка остаётся — см. `docs/ISSUES.md`.

### Разрешение стартовой локации (FEAT-154 §3.6)

**При подаче заявки** — мягко: `GET /locations/starting-points/{id}`; 404 -> 400 «Выбранная точка не входит в список стартовых», сбой транспорта -> заявка принимается, пишется лог.

**При одобрении** — цепочка, каждый шаг graceful, исключений не бросает и транзакцию не откатывает:

| Шаг | Условие | `current_location_id` | `location_warning` |
|-----|---------|------------------------|--------------------|
| 1 | Игрок выбрал точку, locations-service подтвердил | выбранная | `null` |
| 2a | Игрок выбрал точку, но подтвердить её не удалось (404 или сервис не ответил) | первая точка курируемого списка | «Выбранная стартовая точка недоступна, назначена точка по умолчанию.» |
| 2b | **Игрок ничего не выбирал**, назначена точка по умолчанию | первая точка курируемого списка | `null` (лог уровня INFO) |
| 3 | Курируемый список пуст или locations-service недоступен | `NULL` | «Стартовая локация не назначена — обратитесь к администратору.» |

`location_warning` — канал **деградации**, а не журнал: он непустой только тогда, когда результат хуже запрошенного. Назначить курируемый дефолт заявке, в которой точка не выбиралась, — штатное поведение, поэтому шаг 2b молчит (иначе модератор читает про «недоступную» точку там, где ничего не выбиралось и ничего не ломалось). Информация при этом не теряется: у вызывающего есть и `start_location_id` заявки, и `current_location_id` в ответе.

Шаг 3 безопасен: `move_and_post` в locations-service трактует `current_location_id IS NULL` как «можно переместиться куда угодно бесплатно», поэтому персонаж не застревает. Именно поэтому вызов классифицирован как graceful, а не критический: NULL-локацию модератор поправит, а наполовину одобренную заявку — нет.

### Заявки на присвоение (`claim`)

Ветка `claim` в одобрении **намеренно** не ставит стартовую локацию, стартовый набор, `registered_at` и `granted_kit` — персонаж уже существует. Это решение пользователя, а не пробел.

## Система уровней

- `LevelThreshold` - таблица `level_number` -> `required_experience`
- При получении профиля: проверка `passive_experience` >= threshold -> level up
- **+10 stat points** за каждый уровень
- Опыт списывается при повышении уровня
- **FEAT-196: рост ресурсов за уровень.** Максимумы ресурсов растут на `уровень × ставка класса`
  (воин здоровье +15, плут энергия +15, маг мана +15, остальное +10; считает
  character-attributes-service, см. его доку). character-service только **сообщает** о смене:
  `crud.notify_level_changed(character_id)` → `POST /attributes/internal/{id}/sync-level`
  (`X-Internal-Token`, таймаут 5 с, sync `httpx`; любая ошибка → WARNING, не падает — следующий
  sync / `recalculate` / `recalculate_all` всё починит, они абсолютные). Вызывается после commit:
  в `check_and_update_level` только при повышении (покрывает `full_profile`, награды за бой,
  титулы, экономику), в админском `PUT /characters/admin/{id}` при изменении уровня (вверх и вниз)
  и в `PUT /characters/admin/npcs/{id}` при изменении уровня или класса (из async-ручек — через
  `asyncio.to_thread`). Если `notify_level_changed` вызван прямо на потоке event loop
  (`check_and_update_level` из async `full_profile` / титулов), POST уходит в daemon-поток
  (fire-and-forget): иначе блокирующий вызов замораживал бы весь однопроцессный сервис, а
  атрибуты при истёкшей сытости зовут обратно `full_profile` → зависание до таймаута 5 с. При создании (одобрение заявки, NPC из админки, спавн моба) `level` и
  `id_class` кладутся в тело `POST /attributes/` — строка `characters` там ещё только `flush()`-нута.
  У одобрения тело — копия: слепок `starting_attributes` их не содержит. У моба ключи
  добавляются **после** множителя данжа (уровень не масштабируется).

### Книги опыта (FEAT-168 #6)

Два места записи опыта персонажа в этом сервисе умножают начисление на активную книгу опыта из inventory-service:

| Функция | Источник опыта (`buff_type`) |
|---|---|
| `crud.add_rewards_to_character(..., xp_source=XP_SOURCE_BATTLE)` | `character_xp_battle_bonus` по умолчанию; боевой пропуск шлёт `character_xp_pass_bonus` в теле `POST /characters/{cid}/add_rewards` (поле `xp_source`, валидируется по `crud.CHARACTER_XP_SOURCES`) |
| `crud._grant_title_xp` | `character_xp_title_bonus` — **только пассивный опыт**, активный (очки навыков) книгами не ускоряется |

Запрос множителя — `GET {INVENTORY_SERVICE_URL}internal/characters/{cid}/xp-multiplier` с `X-Internal-Token`, таймаут 5 с, в двух вариантах: `crud.get_character_xp_multiplier` (блокирующий, **только для обработчиков-`def`**) и `crud.get_character_xp_multiplier_async` (httpx.AsyncClient, для `async def`). **Fail-open, но не молча:** любая ошибка, таймаут, неизвестный источник, NaN/бесконечность или множитель < 1.0 дают 1.0 — опыт не теряется из-за недоступного inventory-service, — и провал пишется в лог уровнем **error** с id персонажа, источником опыта и затраченным временем. Кому нужно отличить «книги нет» от «спросить не вышло», есть `crud.lookup_character_xp_multiplier[_async]`: они возвращают `XpMultiplierLookup(multiplier, ok, reason, elapsed_ms)`, а `get_character_xp_multiplier[_async]` — тонкие обёртки над ними, возвращающие только число. Округление `int(xp * множитель)`, как у опыта профессии.

**Правило порядка (ревью #2, #3 и #4).** Множитель запрашивает **обработчик**, а не функция начисления, и передаёт вниз параметром `xp_multiplier`; `None` везде значит «книги нет» — начисляется базовый опыт. Ограничения, каждое оплачено отдельным инцидентом:

1. Сессия БД не должна ждать соседний сервис с открытой транзакцией (инцидент 2026-09-04 с QueuePool, см. `docs/ISSUES.md`).
2. **Освобождать соединение откатом чужой сессии нельзя.** `rollback()` протухает загруженные объекты независимо от `expire_on_commit`, и вызывающий падает на следующем чтении своего объекта (в async-сессии — `MissingGreenlet`).
3. **В `async def` нельзя ходить блокирующим клиентом** — 5 секунд таймаута останавливают весь event loop. Для таких обработчиков есть `crud.get_character_xp_multiplier_async` (httpx.AsyncClient); блокирующий `crud.get_character_xp_multiplier` — только для обработчиков-`def`, которые FastAPI уводит в threadpool. Ядро у них общее, поэтому белый список источников, fail-open и зажим NaN/бесконечности одинаковы.
4. **Из колбэков, которые нам шлёт inventory-service, обратно в inventory-service ходить нельзя на каждый вызов** — получается круг: инвентарь ждёт нас, держа свою транзакцию, мы ждём инвентарь. Поэтому автовыдача титулов спрашивает множитель только тогда, когда титул реально открылся (см. ниже).

**Автовыдача титулов — один помощник на все пути.** `main._evaluate_titles_with_book(db, character_id)` делает три шага: `crud.find_unlockable_titles` (только чтение, сети не касается) → множитель книги, **только если титул открылся и у него есть пассивный опыт** (`crud.title_reward_needs_the_book`) → `crud.grant_unlocked_titles` (одна транзакция, сетевых вызовов внутри нет). `crud.evaluate_titles` остался синхронной обёрткой над этими двумя половинами. Итог: надевание предмета, при котором ничего не открылось, в inventory-service не ходит вовсе, а титул, который открылся, получает книгу.

Где именно берётся множитель:

| Путь | Обработчик | Как берётся |
|---|---|---|
| `POST /{cid}/add_rewards` (бои, боевой пропуск) | `def` | блокирующий вызов до любой работы с БД, только если `xp > 0` |
| `POST /admin/titles/grant` | `def` | блокирующий вызов до любой работы с БД — поэтому проверка «титул уже есть» и вставка остаются в одной транзакции |
| `PUT /admin/{cid}` (смена уровня) | `async def` | через `_evaluate_titles_with_book` — только если титул открылся |
| `GET /{cid}/full_profile` | `async def` | **дважды лениво**: сама автовыдача запускается лишь при реальном повышении уровня, и уже внутри неё множитель берётся только при открытии титула. Обычное чтение профиля запросов не делает |
| `POST /internal/titles/grant` (FEAT-233, зовёт locations) | `async def` | `get_character_xp_multiplier_async`, только если у титула есть опыт и его ещё нет у персонажа |
| `POST /internal/evaluate-titles` (зовут inventory и char-attrs) | `async def` | через `_evaluate_titles_with_book` — на обычном надевании предмета обращений нет |
| `GET /{cid}/titles` | `async def` | то же самое — горячее чтение платит за запрос только в тот редкий раз, когда титул открылся |

**Осознанный размен.** На ленивых ветках множитель запрашивается уже при открытой транзакции (выше были SELECT-ы), то есть соединение БД удерживается на время запроса — до 5 с. Ветки редкие (открытие титула, сдача квеста с наградой опытом), и это дешевле безусловного запроса на каждом чтении. **Чинить это откатом сессии нельзя** — откат протухает загруженные объекты и ломает вызывающего (см. запись про battle-pass в `docs/ISSUES.md`); если удержание понадобится убрать, начисление выносят за пределы транзакции.

Функции начисления (`add_rewards_to_character`, `grant_title`, `evaluate_titles`, `_grant_title_xp`) в сеть не ходят никогда — это зафиксировано тестом по AST в `tests/test_xp_multiplier_call_shape.py`. `_grant_title_xp` принимает `xp_multiplier` обязательным keyword-аргументом, чтобы его нельзя было молча забыть. Вставка титула вдобавок защищена от гонки: `flush()` обёрнут в `try/except IntegrityError` (первичный ключ `character_titles`), при проигранной гонке идёт откат и ответ `(True, "already_has")` — то же, что при обычном повторе, а не 500. Опыт за титул в этом случае не начисляется: `flush` падает до награды.

**FEAT-241 — активный опыт = пассивный (1 к 1).** `add_rewards_to_character`, `add_passive_xp` (награды рангов фракций) и сдача в гильдию пишут `active_experience += <фактически начисленный пассивный опыт>` тем же UPDATE (с книгой; отрицательный `xp` активный не трогает). `_grant_title_xp` не зеркалит: титул платит своим `reward_active_exp`. Админские выравнивания опыта под уровень (`raise_xp_to_level_thresholds`, синхронизация в `PUT /characters/admin/{id}`) тоже не зеркалятся.

## Коммуникация

### HTTP (исходящие)
- `inventory-service:8004` - POST `/inventory/` (создание инвентаря + слотов экипировки, стартовый набор — `crud.send_inventory_request`). **FEAT-167 задача #18: роут стал internal-only**, вызов обязан слать `X-Internal-Token` (хелпер `crud._internal_token_headers()`, читает `auth_http.INTERNAL_SERVICE_TOKEN` в момент вызова). Вызов log-and-continue, поэтому потеря заголовка была бы молчаливой — покрыт `tests/test_internal_headers.py`
- `skills-service:8003` - POST `/skills/internal/assign_multiple` (назначение навыков; FEAT-169: публичный `/skills/assign_multiple` ушёл под `require_permission("skills:create")` для админского редактора НПС, сервисный вызов — на internal-двойника с заголовком `X-Internal-Token`), POST `/skills/` (legacy «Basic Attack», тоже закрыт internal-токеном)
- `character-attributes-service:8002` - POST `/attributes/` (создание строки атрибутов: `crud.send_attributes_request` — одобрение заявки, **хард-фейл с откатом персонажа**, и создание NPC из админки; `crud._sync_send_attributes_request` — спавн моба), GET `/{id}`, GET `/{id}/passive_experience`. **FEAT-167 задача #17: `POST /attributes/` стал internal-only** — оба вызова шлют `X-Internal-Token` через `crud._internal_token_headers()`. **FEAT-171 (Pass A):** чтения из `full_profile` переехали на internal-двойники — GET `/attributes/internal/{id}` (A1i) и GET `/attributes/internal/{id}/passive_experience` (A4i), оба с `X-Internal-Token`. **FEAT-196:** POST `/attributes/internal/{id}/sync-level` (`crud.notify_level_changed`, `X-Internal-Token`) после смены уровня/класса; тело `POST /attributes/` дополнено `level`, `id_class`
- `user-service:8000` - POST `/users/user_characters/`, PUT `/users/{id}/update_character`, GET `/users/{id}`, GET `/users/me` (auth во всех защищённых эндпоинтах)
- `locations-service:8006` — **новая зависимость, появилась в FEAT-154** (`LOCATIONS_SERVICE_URL`, дефолт `http://locations-service:8006`). Клиент — `app/locations_client.py`, таймаут 5 с, три чтения:
  - GET `/locations/starting-points/{id}` — проверка выбранной стартовой точки при подаче и при одобрении заявки
  - GET `/locations/starting-points` — курируемый список, первый элемент = точка по умолчанию
  - GET `/locations/game-time` — текущий игровой год из блока `computed.year` для проверки стажа

  **Все три graceful.** Клиент возвращает `None`, если сервис не смог ответить, и вызывающая сторона пропускает проверку. Недоступность locations-service никогда не блокирует подачу и не проваливает одобрение. Календарь здесь **не реализуется повторно** — игровой год всегда читается в рантайме, никаких захардкоженных годов в коде, валидации, фикстурах и сидах.
- `locations-service:8006` — **FEAT-227:** POST `/locations/quests/internal/world/unique-mob-sync` `{death_id}` (`X-Internal-Token`, 5 с, фоновая задача FastAPI после ответа, ошибки только в лог; потерянный толчок подбирает sweep квестов locations-service) — после смерти уникального моба и после сброса, см. «Уникальные мобы (FEAT-227)»
- `locations-service:8006` — **FEAT-218:** POST `/locations/quests/internal/auto-progress/batch` (`visit_location`, `X-Internal-Token`, фоновый поток после коммита, fire-and-forget) — см. «Квесты: посетить локацию»
- `battle-service:8010` — **FEAT-198** (`BATTLE_SERVICE_URL`, дефолт `http://battle-service:8010`; клиент `app/battle_client.py`, таймаут 10 с, `X-Internal-Token`): POST `/battles/internal/guard` (бой со стражей, async) и GET `/battles/internal/{id}/result` (опрос итога проходом закона, sync; 404 → «бой не найден»)

### RabbitMQ
Консьюмер (`rabbitmq_consumer.py`) закомментирован и в `main.py` не импортируется — входящих сообщений сервис не читает. **Продюсер (`producer.py`) работает**: одобрение и отклонение заявки (и получение титула) публикуют уведомление игроку в очередь `general_notifications` с `category: "progress"`; одобрение дополнительно дублирует полезную нагрузку по инвентарю/навыкам/атрибутам (см. предупреждение в workflow выше). **FEAT-197:** `reputation_notify.py` (отдельное sync-соединение pika) публикует туда же смену ступени репутации, `category: "progress"` — см. «Region reputation». **FEAT-198:** `law_notify.py` (тоже sync pika, после коммита, best-effort) — встреча со стражей, тюрьма, освобождение, итоги (`category: "system"`) и рост ступени розыска (`"progress"`) — см. «Law».

## FEAT-125: mob_template_skills теперь по skill_id

- Таблица `mob_template_skills` после Alembic `016_repoint_mob_template_skills` хранит `skill_id` (FK → `skills.id`, ON DELETE CASCADE) вместо `skill_rank_id`. UNIQUE переимённован на `(mob_template_id, skill_id)`.
- Бэкфилл колонки делает skills-service `003_perk_system`, character-service 016 только дропает старое и промоутит NOT NULL (+ 30-секундный short-poll, чтобы выдержать Compose race).
- `crud.send_skills_presets_request` теперь шлёт в skills-service `{character_id, skills:[{skill_id}]}` без `rank_number`.
- FEAT-169: `send_skills_presets_request` и `send_skills_request` шлют `X-Internal-Token` через `crud._internal_token_headers()`; оба вызывающих проглатывают ошибку, поэтому потеря заголовка была бы молчаливой (персонаж создался бы без навыков).
- `schemas.MobSkillResponse.skill_id`, `MobSkillsUpdate.skill_ids`, `BestiarySkillEntry.skill_id`.

## Известные проблемы

1. **RabbitMQ-консьюмер отключён** - код закомментирован, aio_pika остаётся в зависимостях. Продюсер при этом используется
2. **Опыт не сохраняется** - `check_and_update_level()` уменьшает passive_experience локально, но не сохраняет в attributes-service
3. **Неиспользуемый код** - `send_equipment_slots_request()` ссылается на несуществующий `EQUIPMENT_SERVICE_URL` (в `config.py` его нет; тест маскирует это, подставляя атрибут в `settings`)
4. **`presets.py` — мёртвый код.** Реальный источник статов подрасы — колонка `subraces.stat_preset`
5. **Аутентификация частичная.** Заявки, админские и модераторские эндпоинты защищены (`get_current_user_via_http`, `require_permission`). Все публично маршрутизируемые незащищённые write-эндпоинты закрыты в FEAT-162: `update_location`, `set_travel_cooldown`, `deduct_points` и `POST .../logs` перенесены под `/characters/internal/` (nginx 403) + `verify_internal_token`. FEAT-169 закрыл последнюю дыру этого класса: `POST /characters/{cid}/add_rewards` теперь тоже требует `Depends(verify_internal_token)` (пустой `INTERNAL_SERVICE_TOKEN` → 503, чужой/отсутствующий заголовок → 401), nginx остался вторым слоем. Вызывающие — battle-service, battle-pass-service, dungeon-service — шлют `X-Internal-Token`
6. **`character_requests.name` — `String(20)`, `characters.name` — `String(255)`.** Заявка на присвоение NPC с длинным именем не проходит round-trip
7. **Одобрение неатомарно** - 13 шагов по пяти сервисам под одним коммитом; дублирующие публикации в RabbitMQ оставляют узкую гонку двойной выдачи

Полный список с приоритетами — в `docs/ISSUES.md`.


## Блокировка активности (FEAT-175)

Источник истины — две nullable-колонки `characters` (миграция `023_activity_lock`):
`dungeon_session_id` (персонаж в забеге) и `unconscious_until` (наивный UTC; прошедшее время = свободен,
фоновая очистка не нужна). Логика — `app/activity_lock.py`.

| Метод | Путь | Описание |
|---|---|---|
| GET | `/characters/internal/{id}/activity-lock` | `{"locked", "reason": "dungeon"|"unconscious"|null, "until", "dungeon_session_id"}` |
| POST | `/characters/internal/activity-lock/dungeon` `{character_ids, session_id}` | Блокировка всех или никого (`SELECT … FOR UPDATE` по возрастанию id); 409 `{character_id, message, activity_lock}` если кто-то без сознания или в другом забеге; повтор для той же сессии — no-op |
| POST | `/characters/internal/activity-lock/dungeon/clear` `{character_ids, session_id}` | Снимает только блокировку этой сессии |
| POST | `/characters/internal/activity-lock/knockout` `{character_ids, seconds, session_id?, return_location_id?}` | Вайп: «без сознания» до now+seconds, снимает блокировку подземелья, возвращает на локацию |
| POST | `/characters/internal/despawn-dungeon-mobs` `{character_ids}` | Удаляет `active_mobs` с `spawn_type='dungeon'` (строки персонажей-мобов остаются скрытыми) |

`GET /characters/{id}/profile` и оба `short_info` отдают объект `activity_lock` (его же получает
`/users/me` → `character.activity_lock`). Мастер Телепорта отказывает заблокированному персонажу (409).

Мобы подземелий: `spawn-dungeon-mobs` принимает `stat_multiplier` (= `dungeons.mob_multiplier`,
масштабирует числовые базовые характеристики шаблона, положительные не опускаются ниже 1);
`spawn_type='dungeon'` не попадают в `get_mobs_at_location`, не получают `respawn_at` и не
возрождаются. Миграция 023 удалила утёкших мобов подземелий (кроме тех, что в бою).

Формулировки отказа одинаковы во всех сервисах (`activity_lock.lock_message`):
«Персонаж находится в подземелье» / «Персонаж без сознания — осталось 2 ч 10 мин» (для второго
участника — «Цель …», «Целевой персонаж …», «Другой участник обмена …»). Код ответа — **409**.
**FEAT-198:** оставшееся время — относительное, считается в момент запроса (`format_remaining`: «2 д 5 ч»,
«3 ч 10 мин», «12 мин», никогда не «0 мин»), абсолютного «до HH:MM МСК» в текстах блокировки больше нет
(dungeon-service `gameplay.py` формирует тот же текст «без сознания — осталось …» сам).

**FEAT-198 — две новые причины** (миграция `039_law`): `jail` (`characters.jailed_until` в будущем; лениво, как
`unconscious_until`) → «Персонаж в тюрьме — осталось …»; `law_encounter` (`characters.law_encounter_id` не NULL)
→ «Персонаж остановлен стражей — сначала нужно решить, как поступить». Приоритет `compute_lock`: **jail >
law_encounter > unconscious > dungeon > asleep > reading**. В объекте блокировки появился ключ
`law_encounter_id` (не NULL только для этой причины), у `jail` заполнен `until`. Модуль существует в 4 копиях
(character — канонический, locations и battle — async, inventory — sync); общая часть идентична, CI её не
сверяет. Копии в locations / battle / inventory читают `jailed_until, law_encounter_id` и при ошибке «unknown
column» (миграция 039 ещё не применена) повторяют старый SELECT без них — рассинхрон деплоя не роняет маршруты.

**FEAT-212 — причина `caravan_escort`** (миграция `051_caravan_escorts`, `characters.escort_caravan_id` не NULL —
игрок едет в охране физического каравана). Приоритет: **jail > law_encounter > unconscious > dungeon >
caravan_escort > asleep > reading**. Текст отказа **нейтральный для любого subject** — «Цель: действие сейчас
недоступно» (третьи лица не должны узнать об охраннике; сам охранник видит причину в своём баннере).
`law_crud.check_patrol_arrival` передаёт колонку (охранника патруль пропускает); `PUT /characters/internal/{id}/
update_location` отказывает охраннику 409 (защита в глубину, как для `law_encounter`); админ-перенос
(`_prepare_move`) сначала снимает с охраны без оплаты (`caravan_escort_crud.release`, запись `caravan_escort` в
журнале, уведомление «Вы сняты с охраны каравана»); телепорт домой отказывает как при любой блокировке.

Колонки `characters.dungeon_session_id` / `characters.unconscious_until` (и FEAT-198 `jailed_until` /
`law_encounter_id`) пишет только character-service; остальные сервисы читают их из общей БД (как блокировку боя). В тестах
сервисов с таблицами-зеркалами `characters` conftest по умолчанию подменяет чтение на
«не заблокирован»; настоящий запрос проверяют тесты с маркером `real_activity_lock`.

## Сон в доме (FEAT-180, миграция 024)

`characters.asleep_since` (DATETIME, naive UTC), `sleep_regen_factor` (FLOAT), `sleep_house_room_id`
(BIGINT, `house_rooms.id` без FK). Пишет и очищает locations-service (сон в спальне дома / пробуждение).
Пока `asleep_since` задан, персонаж заблокирован: `activity_lock` отдаёт причину `asleep` («Персонаж спит —
сначала нужно проснуться»); без сознания и подземелье важнее сна. Колонку читают копии `activity_lock` в
battle-, inventory- и locations-service.

## Чтение в библиотеке и свиток возвращения (FEAT-180 этап 6б, миграция 025)

`characters.reading_since` (DATETIME, naive UTC) и `reading_house_room_id` (BIGINT, `house_rooms.id` без FK) —
пишет и очищает locations-service (библиотека дома). Пока `reading_since` задан, `activity_lock` отдаёт
причину `reading` («Персонаж читает — сначала нужно закончить чтение»); сон, без сознания и подземелье
важнее. Колонку читают копии `activity_lock` в battle-, inventory- и locations-service.

`POST /characters/internal/{character_id}/home-teleport {location_id}` (X-Internal-Token; nginx закрывает
`/characters/internal/`) — inventory-service, когда прочитан свиток возвращения домой. Те же шаги, что у
`admin/{id}/move` (общий `_prepare_move`): бой / подземелье → 409, отмена добычи (`reason=home_teleport`),
гашение намерений в покидаемой локации (502 при сбое — никто не перенесён), затем `crud.apply_admin_move` с
`event_type="home_teleport"` (сброс кулдауна перехода, запись в журнал без полей админа). Дополнительно: та же
локация → 400 «Персонаж уже в этой локации», иная блокировка активности (сон, чтение) → 409, нет локации → 404.
Ответ `{character_id, from_location_id, location_id, location_name, gathering_cancelled}`. Тесты:
`tests/test_home_teleport_internal.py`.

## Квесты: «посетить локацию», телепорт и моб из диалога НПС (FEAT-218 задача #7)

**Единая точка «игрок пришёл в локацию»** — `app/location_events.py` (импортируется в `main.py` и
`caravan_escort_crud.py`, регистрирует слушатели при импорте). Все записи `characters.current_location_id` живут в
character-service (переходы locations-service идут через `PUT /characters/internal/{id}/update_location`), поэтому:
- ORM-слушатель `set` на `Character.current_location_id` (`active_history=True`) пишет в `session.info` для
  **игроков** (`is_npc` ложь; НПС, мобы, стража пропускаются; новый персонаж без id — тоже) пару «первая старая
  локация → последняя новая» за транзакцию. Ушёл и вернулся в одной транзакции / одно и то же значение — ничего.
- `note_arrivals(db, character_ids, location_id)` — для сырых `UPDATE`, которые ORM не видит. Единственный такой
  писатель во всех сервисах — `caravan_escort_crud.move_escorts` (охрана каравана едет с ним): до `UPDATE` выбираются
  id игроков, чья локация реально меняется. Другие сервисы `characters.current_location_id` не пишут (проверено
  grep по `services/`).
- `after_commit` сессии (слушатели на классе `Session` — любые фабрики, включая планировщик) отдаёт события в пул
  из 2 фоновых потоков: `POST {LOCATIONS_SERVICE_URL}/locations/quests/internal/auto-progress/batch`
  `{source_key: null, events: [{character_id, event_type: "visit_location", target_id: <локация>, increment: 1}]}`,
  `X-Internal-Token`, кусками ≤ 500, таймаут 5 с (connect 2 с). Ошибки только логируются — ход никогда не ломается
  и не ждёт сети; потерянный визит — худший случай. Откат корневой транзакции / закрытие сессии без коммита
  (`after_soft_rollback`, `after_transaction_end`) выбрасывают записанное.
- Ограничение: прибытие, записанное внутри SAVEPOINT, откатанного при коммите внешней транзакции, всё равно уйдёт
  (в сервисе нет записей локации внутри SAVEPOINT — там только чтения).
- Тесты: `tests/conftest.py` подменяет `location_events._dispatch` на регистратор (фикстура `location_arrivals`,
  autouse) — из тестов HTTP не уходит.

**Другие события квестов (FEAT-219 задача #5).** Тот же механизм «после коммита» везёт и готовые события целей:
`location_events.note_quest_event(db, {character_id, event_type, target_id?, increment?, meta?, source_key?})` кладёт
событие в `session.info["feat219_quest_events"]`; `after_commit` отправляет прибытия **и** эти события одним батчем
(кусками ≤ 500), откат корневой транзакции выбрасывает оба списка. У таких событий свой ключ `source_key` (поле
события, не батча) — locations-service пропускает повтор с тем же ключом. `location_events.stamp(ts)` →
`YYYYMMDDHHMMSS` для ключей (ключ никогда не держится на одном AUTO_INCREMENT id).
- `escort_caravan` — `caravan_escort_crud.reward_one` (шаг 6 прохода караванов) при успешном захвате
  `rewards_done = 1`, в **обеих** ветках (обычная охрана и контрабанда): `character_id` = охранник, `target_id` null,
  `meta = {from_region_id, to_region_id, contraband, group_ref}`, ключ `escort:{id строки}:{joined_at}`. Повторный
  проход после сбоя захвата шлёт тот же ключ. **FEAT-221:** `group_ref` = `caravan:{caravan_id}:{econ_caravans.created_at
  YYYYMMDDHHMMSS}` (`escort_group_ref`) — один на рейс каравана для всех его охранников: групповое задание засчитывает
  сопровождение одного каравана один раз, одиночные задания поле игнорируют.
- `deliver_cargo` — `sea_cargo.charge_freight`, ветка своего корабля (`owner_id`, FEAT-217), при выгрузке каравана в
  порту высадки (до проверки `freight_paid`, в т.ч. при нулевом фрахте): `character_id` = владелец-капитан,
  `meta = {to_region_id: регион порта высадки (иначе to_region_id каравана), port_location_id}`, ключ
  `cargo:{id каравана}:{created_at}`. Выброшенный на берег груз и линейные корабли событий не дают.
- Тесты: `tests/test_quest_caravan_events.py`, `tests/test_quest_cargo_events.py`.

`POST /characters/internal/{character_id}/npc-teleport {location_id ≥ 1, npc_id?}` (X-Internal-Token; nginx
закрывает `/characters/internal/`) — locations-service выполняет действие диалога «телепорт» (узел, гейт диалога и
ступень репутации он проверил сам). Зеркало `home-teleport`: НПС → 400, нет персонажа/локации → 404, та же
локация → 400, палуба/морская зона → 409 (`sea_crud.teleport_target_refusal`), блокировка активности (бой через
`_prepare_move`, подземелье, тюрьма, сон, чтение и т.д.) → 409, закрытая территория фракции → 409
(`faction_territory.location_refusal`), затем `_prepare_move` (отмена добычи `reason=npc_teleport`, гашение
намерений; 502 при сбое — никто не перенесён) и `crud.apply_admin_move(event_type="npc_teleport")` с описанием
«Перенесён НПС «Имя»: «откуда» → «куда»». Бесплатно. Ответ — `HomeTeleportResponse`. Визит засчитывается
слушателем выше.

`POST /characters/internal/mobs/spawn {mob_template_id ≥ 1, location_id ≥ 1, spawn_type: "dialogue"}` → 201
`{mob_character_id, active_mob_id, location_id}` (X-Internal-Token) — моб для действия «начать бой» (решение «нужен
новый моб» принимает locations-service по своей записи `dialogue_node_claims`). Нет шаблона/локации → 404, морская
зона → 409, сбой спавна → 500. `active_mobs.spawn_type` — ENUM('random','manual','dungeon'), схема не менялась:
моб диалога хранится как `manual` — обычный видимый моб локации (после проигрыша игрока остаётся, при смерти
возрождается по правилам шаблона, как админский спавн). Тесты: `tests/test_quest_location_events.py`.

**FEAT-250 — лента перемещений.** Тот же коммит отправляет перемещения игроков в
`POST /locations/internal/movements/batch` (`_dispatch_moves` → пул потоков, пачки по 500, ошибки только в лог):
`{character_id, from_location_id, to_location_id, kind, announced}` для каждого, чья итоговая локация изменилась.
Вид задают места перемещения через `location_events.tag_move(db, cid, kind=…, hidden_reason=…, announced=…)`:
`update_location` → `walk` (`announced` при `source="move"` — переход с постом), `execute_teleport` → `teleport`,
`apply_admin_move` → по `event_type` (`jail`, `law_flee`→`flee`, `faction_eject`→`eject`, прочее → `teleport`),
`sea_crud.put_ashore` → `ashore`; без тега → `appear`. **Скрытность — в одном месте:**
`FEED_HIDDEN_REASONS` (сейчас `slipped_past_guards` из `law_crud.check_entry` и `caravan_escort` — слушатель по
`escort_caravan_id` и `note_arrivals(..., hidden_reason=…)` в `move_escorts`); будущий режим скрытности — новая
причина здесь и тег в своём месте. Откат транзакции сбрасывает и теги. Тесты: фикстура `location_moves`
(conftest), `tests/test_location_movement_events.py`.

## Присутствие в доме (FEAT-180 этап 7, миграция 026)

`characters.house_room_id` (BIGINT NULL, индекс `ix_characters_house_room_id`, без FK) — комната дома
(locations-service `house_rooms.id`), где стоит персонаж. Пишет locations-service (вход/переход/выход);
character-service **обнуляет при каждой смене локации**: `PUT /characters/internal/{id}/update_location` (если
локация действительно другая — обычный переход и быстрое перемещение через locations-service), перенос Мастера
телепортов (`crud.execute_teleport`), админский перенос и свиток (`crud.apply_admin_move`), нокаут подземелья с
возвратом в другую локацию (`/internal/activity-lock/knockout`). Свиток возвращения:
`POST /characters/internal/{id}/home-teleport {location_id, house_room_id?}` — `house_room_id` (круг возвращения,
который выбрал inventory-service) ставится в той же транзакции, что и перенос; без поля персонаж просто в локации.
Комната считается только пока её дом стоит в текущей локации, поэтому пропущенная очистка безопасна.

`GET /characters/by_location` — у игрока `in_house: {house_id, house_name} | null` (персонаж внутри дома этой
локации; комната не раскрывается; таблицы домов читаются сырым SQL, без них — null). Откат миграции снимает индекс
и колонку. Тесты: `tests/test_house_presence.py`.
- `GET /characters/internal/{id}/short_info` отдаёт `current_house {house_id, house_name, room_id, room_name}` (или null) — комната дома, где стоит персонаж (правило то же: дом в его локации). Публичный `short_info` этого поля не содержит. user-service передаёт его только в `/users/me` — для ссылки «вернуться в дом» в шапке.

## Economy ledger (FEAT-181 этап 1, миграция 027)

Двойная запись золота мира. Таблицы живут в character-service (миграция `027_world_economy`), но в них пишут
четыре сервиса — каждый в **своей** транзакции через локальный помощник над одним контрактом.

### Таблицы

- `characters.currency_balance` — теперь `BIGINT NOT NULL DEFAULT 0`; это баланс счёта `character`.
- `econ_settings` (одна строка `id=1`) — формы названия валюты (`currency_name/genitive/one/few/many/short`) и
  `country_tax_rate` (доля налога регион → страна, по умолчанию 0.1).
- `econ_accounts` (`kind`, `ref_id`, уникальная пара) — счета: `character` (баланс в `characters`, колонка `balance`
  не используется), `region_treasury` / `country_treasury` (ref = `Regions.id` / `Countries.id`), одиночки
  `world_treasury` («Казна Скитальцев»), `auction_escrow` («Ставки аукциона»), `auction_storage` («Хранилище аукциона»),
  `emission`, `adjustment`. В минус могут уходить казны и источники; персонажи, эскроу и хранилище — нет.
  Счета создаются лениво при первой проводке; `is_active=0` после удаления владельца (строка остаётся).
- `econ_operations` — заголовок бизнес-события (`op_type`, уникальный `idempotency_key`, `location_id`, `region_id`,
  `actor_user_id`, `source_service`, `comment`, `metadata` JSON). Только добавление.
- `econ_postings` — ноги «откуда → куда» (`amount > 0`, `leg_type`: `main | refund | commission | tax`). Только
  добавление; отмена — новая операция.

Инвариант мира: `Σ characters.currency_balance + Σ econ_accounts.balance (kind <> 'character') = 0`. Деньги
появляются только проводками из `emission` (genesis, админская эмиссия) и `adjustment` (админская корректировка).
Подинварианты: счёт `auction_escrow` = Σ активных ставок (`auction_listings.current_bid`, status `active`, есть
ставящий), `auction_storage` = Σ `auction_storage.gold_amount`, у каждого персонажа баланс = Σ входящих − Σ исходящих
проводок (детектор обхода помощника).

Genesis (в миграции, идемпотентно по `idempotency_key='genesis'`): одиночные счета, казна на каждый регион и страну,
счёт на каждого персонажа с ненулевым балансом (игроки **и** НПС), одна операция `genesis`: `emission → персонаж`,
`emission → auction_escrow`, `emission → auction_storage`. Казны стартуют с 0 — начальную эмиссию делает админ.

### Файлы контракта

| Файл | Что | Копии |
|------|-----|-------|
| `app/econ_core.py` | Чистый контракт: виды счетов, типы операций/ног, `AccountRef`, `Leg`, `PostingResult`, валидация, ноги налога, неттинг, порядок применения, все SQL, `plural_ru`, `format_currency`, `CurrencyForms`, исключения, кэш настроек | побайтно в inventory-, locations-, dungeon-service (CI `econ-contract-copies`) |
| `app/econ_ledger.py` | Sync-исполнитель (SQLAlchemy `Session`) + ORM-страж баланса | побайтно в inventory-service; async-канон — locations-service (копия в dungeon-service) |
| `app/tests/econ_contract_cases.py` | Общие сценарии + SQLite DDL; каждый сервис гоняет их через свой исполнитель | побайтно во всех четырёх |

Канон — character-service: правки делаются здесь и копируются дословно.

### API помощника (`econ_ledger`, async-вариант — те же имена с `await`)

```python
from econ_ledger import AccountRef, Leg, post_operation, treasury_for_location, lock_characters
# AccountRef.character(id) / region(id) / country(id) / world() / escrow() / storage() / emission() / adjustment()
# Leg(src, dst, amount, leg_type="main")          # amount: int >= 0, ноги с 0 отбрасываются

post_operation(session, *, op_type, legs, source_service, location_id=None, region_id=None,
               actor_user_id=None, comment=None, metadata=None, idempotency_key=None,
               apply_tax=True) -> PostingResult    # (operation_id | None, {character_id: new_balance})
resolve_location(session, location_id) -> (region_id | None, country_id | None)
treasury_for_location(session, location_id | None) -> AccountRef   # казна региона, иначе world_treasury
lock_characters(session, character_ids) -> {id: balance}            # SELECT … FOR UPDATE по возрастанию id
get_currency_forms(session) -> CurrencyForms                        # кэш 60 с, при ошибке — DEFAULT_FORMS
get_economy_settings(session) -> EconomySettings(forms, country_tax_rate)
invalidate_settings_cache()                                         # после PUT настроек
get_or_create_account(session, ref) -> account_id
deactivate_account(session, ref)                                    # удаление персонажа / региона / страны
allow_direct_balance_write(session)                                 # контекст: отключить страж (фикстуры, ремонт)
install_balance_guard(model_cls, attr="currency_balance", strict=True)
# econ_core: plural_ru(n, one, few, many), format_currency(n, forms, short=False), DEFAULT_FORMS,
#   EconomyError, InsufficientFunds(account, needed), DuplicateOperation(operation_id)
```

Алгоритм `post_operation`: валидация (до любого SQL) → ноги налога `регион → страна` для каждого поступления в казну
региона от `character` / `auction_escrow` / `auction_storage` (`floor(amount × country_tax_rate)`, `leg_type='tax'`) →
`session.flush()` → вставка операции (с ключом — сначала SELECT, затем INSERT в SAVEPOINT; дубликат →
`DuplicateOperation`, ничего не двигалось) → get-or-create счетов → неттинг по счёту и применение в порядке:
персонажи по возрастанию id (условное списание `… WHERE currency_balance >= :d`, иначе `InsufficientFunds`), затем
`econ_accounts` по возрастанию id (`allow_negative = 1 OR balance + :delta >= 0`) → вставка всех ног (без неттинга) →
чтение новых балансов и `expire` ORM-копий `currency_balance`. Если все ноги нулевые — ничего не пишется,
`operation_id=None`. В SQLite (тесты) SAVEPOINT не используется.

### Правила для вызывающих

- Никто не меняет `characters.currency_balance` и `econ_accounts.balance` иначе как через `post_operation`. Новый
  персонаж вставляется с 0, стартовый баланс — проводкой после `flush`.
- Порядок блокировок: свои бизнес-строки (лот, обмен, дом, квест, сессия данжа) → `characters` по возрастанию id →
  `econ_accounts` по возрастанию id. Помощник вызывается последним шагом перед `commit`; транзакция не держится
  открытой через HTTP-вызов.
- **Помощник никогда не делает commit/rollback.** Вызывающий коммитит вместе с бизнес-строками или откатывает при
  исключении (`InsufficientFunds` → понятная русская ошибка «Недостаточно {forms.genitive}»).
- Всегда передавать `location_id`, если он известен; плательщика/получателя-казну выбирать через
  `treasury_for_location()`. Локация без региона → `world_treasury`.
- Ключи идемпотентности: `<op_type>:<бизнес-id>`, например `quest_reward:cq:123`, `battle_pass_reward:claim:55`,
  `dungeon_reward:s:7:r:3`.
- Админские операции (`admin_emission`, `admin_adjust`) — с обязательным `comment`, `actor_user_id` и `apply_tax=False`.
  Только `genesis` / `admin_emission` / `admin_adjust` могут трогать счета `emission` / `adjustment`.
- `gold_transactions` заморожена: новых записей не делать (удаление таблицы — позже).

### Страж ORM

`models.py` ставит `before_flush`-слушатель (`econ_ledger.install_balance_guard(Character)`): изменение
`currency_balance` у **существующего** персонажа через ORM — обход журнала. С FEAT-181 B2
`BALANCE_GUARD_STRICT = True`: такой `flush` бросает `EconomyError`. Фикстуры тестов (и разовые скрипты починки),
которым нужно выставить баланс через ORM, оборачивают запись в `allow_direct_balance_write(session)`. Вставка новых
строк не проверяется — новые персонажи/НПС создаются с 0, деньги приходят проводкой.

В тестах SQLite `conftest.py` при каждом `create_all()` создаёт переносимые копии `Countries`/`Regions`/`Districts`/
`Locations` (DDL из `tests/econ_contract_cases.py`), чтобы выбор казны по локации работал в любом тесте.

### Писатели золота в character-service (FEAT-181 B2)

Все в `crud.py`, секция «Economy writers», `source_service = "character-service"`. В `gold_transactions` сервис больше
не пишет (функция `log_gold_transaction` удалена).

| # | Где | Операция | Проводка |
|---|-----|----------|----------|
| C1 | одобрение заявки → `post_starter_kit` | `starter_kit`, ключ `starter_kit:c:<id>` | казна стартовой локации → персонаж |
| C2 | `POST /characters/{id}/add_rewards` → `add_rewards_to_character` | `gold_op_type` | `payer="world"` → «Казна Скитальцев»; `payer="location"` → казна `location_id`, иначе текущей локации персонажа, иначе «Казна Скитальцев» |
| C3 | `POST /characters/internal/deduct-gold` | `op_type` (по умолчанию `dungeon_expense`) | персонаж → казна `location_id` / текущей локации / мира (+ налог стране) |
| C4 | телепорт (`execute_teleport`) | `teleport` | персонаж → казна локации НПС-источника (+ налог); строка персонажа уже под `FOR UPDATE` |
| C5 | `PUT /characters/admin/{id}` → `admin_set_balance` | `admin_adjust`, комментарий «Правка в карточке персонажа» | дельта под `lock_characters`: `adjustment → персонаж` или `персонаж → adjustment`, без налога |
| C6 | `POST`/`PUT /characters/admin/npcs[/{id}]` → `admin_set_balance` | `admin_adjust`, «Правка золота НПС» | как C5; НПС вставляется с 0 |
| C8 | `DELETE /characters/{id}`, `DELETE /characters/admin/npcs/{id}`, `crud.delete_character` → `post_character_deletion` | `character_deleted`, ключ `character_deleted:c:<id>` | весь баланс → казна локации (+ налог), счёт неактивен |

Изменённые внутренние контракты (обратно совместимы — новые поля необязательны, старые клиенты работают как раньше):
- `POST /characters/{id}/add_rewards`: запрос `+ gold_op_type` (`battle_reward` по умолчанию | `battle_pass_reward` |
  `dungeon_reward`), `+ location_id`, `+ payer` (`location` по умолчанию | `world`), `+ idempotency_key` (1–128). Ответ
  `+ duplicate`. Повтор ключа → 200 `duplicate=true`, **ни опыта, ни золота** (`new_xp = null`). Ключ записывается
  только вместе с операцией, т.е. защищает награды с `gold > 0`; награда только опытом идемпотентной не является.
- `POST /characters/internal/deduct-gold`: запрос `+ location_id`, `+ op_type` (только траты игрока: `dungeon_expense`,
  `teleport`, `npc_shop_buy`, `house_purchase`, `house_build`, `house_tax`), `+ idempotency_key`. Ответ `+ duplicate`.
  Нехватка → 400 «Недостаточно {genitive} (имеется N …, нужно M …)» с формами валюты из `econ_settings`.
- `PUT /characters/admin/{id}`: форма та же; **изменённый** `currency_balance` дополнительно требует `economy:adjust`
  (иначе 403 «Недостаточно прав для изменения баланса»), неизменённый игнорируется (карточка шлёт его всегда).
  Отрицательный → 400 «Баланс не может быть отрицательным». То же для создания/правки НПС с ненулевым/изменённым золотом.
- Сообщение телепорта о нехватке денег — «Недостаточно {genitive}» из настроек валюты.

### API экономики (FEAT-181 B3)

Роутер `app/economy_api.py` (логика в `app/economy_crud.py`, схемы — секция FEAT-181 в конце `schemas.py`). Подключён
в `main.py` **перед** основным роутером, поэтому статические пути не перехватываются маршрутами `/characters/{character_id}/…`.
Nginx: покрыто существующим `location /characters/` (dev и prod), правок не нужно. Эндпоинты — обычные `def`
(синхронная сессия в threadpool); собственный `economy_api.get_db` читает `database.SessionLocal` в момент вызова
(в тестах переопределяется через `app.dependency_overrides[economy_api.get_db]`).

| Метод и путь | Право | Что делает |
|---|---|---|
| `GET /characters/economy/currency` | публичный | формы названия валюты (кеш 60 с, при сбое — значения по умолчанию) |
| `GET /characters/admin/economy/summary` | `economy:read` | итоги (выпущено/на руках/игроки/НПС/эскроу/хранилище/казны), инвариант (сумма мира = 0, эскроу и хранилище = суммам аукциона, до 50 персонажей с расхождением баланса и журнала), дерево страна → регионы, системные счета, ставка налога. Перед расчётом создаёт недостающие счета казн существующих регионов/стран, чтобы на любую казну можно было сделать эмиссию. Регионы без известной страны — в группе «Без страны» (`account_id = null`) |
| `GET /characters/admin/economy/accounts?kind=&q=&page=&page_size=` | `economy:read` | счета: несимвольные из `econ_accounts` + все персонажи (баланс из `characters`); `q` — поиск по имени (LIKE с экранированием, ≤ 100 символов); персонажам без счёта на текущей странице счёт создаётся; `page_size ≤ 100` |
| `GET /characters/admin/economy/operations?account_id=&character_id=&op_type=&region_id=&date_from=&date_to=&page=&page_size=` | `economy:read` | журнал, `id DESC`, у каждой операции её проводки с именами счетов; `date_to` включительно |
| `POST /characters/admin/economy/emission` | `economy:emit` | `{account_id, amount 1…10^12, comment 3–500}` → `admin_emission` из `emission` в казну региона/страны/Казну Скитальцев, без налога |
| `POST /characters/admin/economy/adjust` | `economy:adjust` | `{account_id, delta ≠ 0, модуль ≤ 10^12, comment}` → `admin_adjust` через счёт `adjustment`; запрещены `emission`, `adjustment`, `auction_escrow`, `auction_storage`; уход в минус неотрицательного счёта → 400 «Недостаточно средств на счёте» |
| `GET` / `PUT /characters/admin/economy/settings` | `economy:read` / `economy:settings` | формы валюты (1–50 символов, сокращение 1–20, обрезка пробелов, `<` `>` и управляющие символы запрещены → 422) и `country_tax_rate` 0…0.5; PUT сбрасывает кеш настроек этого процесса, остальные сервисы подхватят за 60 с |

Ответы эмиссии/корректировки: `{operation_id, account_id, balance}`. Ошибки — по-русски: 404 «Счёт не найден»,
400 «Счёт закрыт» (неактивный счёт), «Эмиссия возможна только в казну…», «Этот счёт нельзя корректировать»,
«Неизвестный тип счёта/операции»; SQL и трассировки наружу не уходят. Каждое действие админа — операция журнала с
`actor_user_id` и обязательным комментарием.

### Контракт этапа 2: кошелёк жителей и пересчёт региона (FEAT-182 B1)

- Новый вид счёта `population_purse` («Кошелёк жителей», `AccountRef.purse(region_id)`, ref = `Regions.id`, имя-снимок
  из `Regions`). **Не уходит в минус** (не в `NEGATIVE_ALLOWED_KINDS`). Входит в `TAX_SOURCE_KINDS`: поступление
  `кошелёк → казна региона` облагается налогом стране, как платёж игрока. Закрытие кошелька в казну страны
  (`treasury_closed`) налогом не облагается.
- Новый тип операции `region_tick` («Пересчёт региона»): ноги кошелёк ↔ казна региона ↔ казна страны за один шаг
  симуляции; источники `emission`/`adjustment` трогать не может. Ключ `region_tick:<run_id>:r:<region_id>`.
- `econ_core.GOODS_GROUPS` — 12 кодов групп товаров; `auto_item_group(item_type, resource_subcategory, is_food,
  item_rarity) -> (group | None, off_market)` — правило автогруппы (FEAT-182 3.6); `OFF_MARKET_ITEM_TYPES`
  (`scroll`, `recipe`), `OFF_MARKET_RARITIES` (легендарная и выше). Сценарии — `ITEM_GROUP_CASES` в
  `tests/econ_contract_cases.py`.
- Админ-API: эмиссия разрешена и в кошелёк жителей (операция помечается `region_id`); корректировка кошелька тоже
  разрешена (минус → 400). Сводка: `totals.population_purses` (уже входит в `held`, инвариант не меняется), у узла
  региона в дереве — `purse_account_id`, `purse_balance` (`null`, если кошелька нет); кошельки не попадают в
  `system_accounts`. Счета и журнал показывают кошелёк с текущим названием региона. Журнал:
  `GET …/operations?exclude_op_type=<op_type>` (из `OP_TYPES`, иначе 400) — скрыть операции одного типа
  (фронтенд скрывает `region_tick` по умолчанию).

### Контракт этапа 3: торговцы НПС (FEAT-183 B1)

Всё в `econ_core` (4 побайтных копии); это **единственный** способ, которым locations-service (лавка игрока) и
character-service (тик, вкладка «Торговцы») считают цену торговца. Полное описание торговцев и порядок блокировок —
в разделе «NPC merchants (FEAT-183)» (задача B6).

- Тип операции `merchant_trade` («Торговля с жителями», ключ `merchant_trade:<run>:r:<region>`, источники трогать
  нельзя). Тип ноги `trade_tax` («Налог с выручки», `NPC → казна региона`) — передаётся вызывающим (есть и в
  `LEG_TYPES`, и в `CALLER_LEG_TYPES`); как поступление `character → region` сам облагается 10 % в казну страны.
  Сгенерированная нога `tax` по-прежнему не передаётся.
- Константы: `MAX_CHARISMA_DISCOUNT = 0.5`, `DEFAULT_MERCHANT_BID_SHARE = 0.5`, `DEFAULT_RESTOCK_TARGET = 10`,
  `PRICE_LEVEL_LOW_MULT = 0.85` / `PRICE_LEVEL_HIGH_MULT = 1.2`, `SHOP_ORIGIN_ADMIN|PLAYER`,
  `MERCHANT_LEGACY_REASONS` = `not_npc, dead, no_location, dungeon, no_region, not_simulated`.
- Чистые функции (Decimal, игрок платит `ceil`, получает `floor`):
  `effective_item_group(item_type, subcategory, is_food, rarity, override_group=None, override_off_market=None)`
  (переопределение поверх автоправила, **нет группы ⇒ вне рынка**), `item_base_price(items_price, group_base)`,
  `market_mult(living, group, off_market, mults)`, `price_level(mult)`, `market_ask(base_ask, mult)`,
  `market_bid(base_bid, mult, ask)` (≤ `floor(ask × 0.5)` — перепродажа тому же торговцу не выгодна даже при
  максимальной харизме; 0 = «не покупает»), `wholesale_price(base_ask, mult, share)`, `charisma_discount_pct(cha)`,
  `discounted_ask(ask, pct)`, `units_per_item(base, group_base)`, `trade_tax(amount, rate)`, `default_bid(base, share)`,
  `merchant_bid_share(params_json)`, `merchant_status(npc_row, region_row) -> (living, reason)`.
- SQL: `SQL_NPC_PLACE` → `merchant_status`; `SQL_RESOLVE_LOCATION` → `SQL_REGION_ECON` (заголовок региона:
  шаблон, население, налог); `SQL_REGION_MARKET` + `region_goods_from_rows` (`{group: price_mult}`, `{group: base}`);
  `sql_item_market(ph)` + `item_market_from_row` → `ItemMarket(item_id, name, image, price, group, off_market)`;
  `SQL_SIM_PARAMS`; `sql_lock_shop_rows(ph, for_update, by="npc_id"|"id")`, `sql_shop_row_by_item(for_update)`
  (колонки `SHOP_ROW_COLUMNS`), `SQL_SHOP_STOCK_TAKE` (условное списание, `rowcount 0` = не хватает; `NULL` не
  списывается), `SQL_SHOP_STOCK_ADD`, `SQL_SHOP_STOCK_SET`.
- `GET …/item-groups` считает и `auto_*`, и итоговые поля через `effective_item_group`: предмет без группы теперь
  `off_market = true` (раньше `false`).
- Сценарии в `tests/econ_contract_cases.py`: ноги торговца в `CASES` (покупка с `trade_tax`, нехватка кассы НПС,
  разворот покупки, запасной возврат из казны, `merchant_trade` с идемпотентностью), `expected_leg_counts`;
  `PRICING_CASES`, `EFFECTIVE_GROUP_CASES`, `MERCHANT_STATUS_CASES`, `BID_CAP_GRID`; отдельный SQLite-мир торговцев
  (`MERCHANT_SQLITE_DDL`, `MERCHANT_QUERY_CASES`, `MERCHANT_STATUS_SQL_CASES`, `MERCHANT_STOCK_STEPS`) — все
  четыре `tests/test_econ_contract.py` их гоняют.

## Economy simulation (FEAT-182)

### Пересчёт регионов: тик (`app/econ_tick.py`) и планировщик (`app/econ_scheduler.py`) — B5

Один прогон (`econ_tick_runs`) = один шаг симуляции всех участвующих регионов (`econ_regions.template_code IS NOT
NULL`, `population > 0`, строка `Regions` существует). Регион без шаблона не участвует. Математика — чистый модуль
`econ_sim.py`; тик только читает строки, вызывает `simulate_region` и проводит деньги.

- **Слот:** `slot = floor(unix_time / 21600)` (UTC 00/06/12/18). Авто-прогон делает `INSERT econ_tick_runs(slot)`;
  `UNIQUE(slot)` → второй вызов в том же слоте (другой процесс, перезапуск `--reload`) — no-op (`run_tick` вернёт
  `None`). **Пропущенные слоты не догоняются**: берётся только текущий.
- **Доигрывание:** прогон в статусе `running` с `heartbeat_at` старше 10 минут подхватывается следующим авто-вызовом
  того же слота (условный `UPDATE … WHERE heartbeat_at < stale` — ровно один процесс). Уже сделанные регионы
  (`econ_regions.last_run_id = run.id`) пропускаются. Зависшие ручные прогоны и прогоны прошлых слотов закрываются
  как `partial`/`failed` с ошибкой «прерван…».
- **План грантов:** при захвате в `grant_plan` пишется `{region_id: grant}` для **всех** участвующих регионов (0 тоже —
  это и список регионов прогона): 25 % (`country_grant_share`) положительного баланса казны страны делится между её
  регионами пропорционально населению (`econ_sim.country_grants`). При доигрывании используется тот же план.
- **Регион = одна транзакция:** `econ_regions` FOR UPDATE → `econ_region_goods` FOR UPDATE → балансы кошелька/казны
  (чтение без блокировки) → `simulate_region` → UPDATE строк → `post_operation(op_type='region_tick')` с ногами
  `кошелёк → казна` (налог; +10 % `казна → страна` добавляет реестр), `страна → казна` (грант),
  `казна → кошелёк` (жалованье); `idempotency_key = region_tick:<run_id>:r:<region_id>`, `region_id`, metadata
  `{run_id, tax, grant, wages, income, hunger}` → строка `econ_region_history` → COMMIT. Порядок блокировок:
  бизнес-строки → `econ_accounts` по возрастанию id (внутри `post_operation`); с FEAT-183 между ними — строки лавок
  и `characters` торговцев региона (см. «NPC merchants (FEAT-183)»). Все ноги
  нулевые → операции нет (регион всё равно посчитан). `DuplicateOperation` = регион уже проведён параллельным
  исполнителем → считается сделанным. Любая другая ошибка → откат региона, `regions_failed += 1`, лог с id региона и
  классом ошибки, остальные регионы идут дальше; итог `done` / `partial` / `failed`, `error` = список регионов.
- **Застревание:** пустой кошелёк + нет гранта + нет излишка казны → нет налога и жалованья, жители не покупают —
  тик пишет WARNING «region … is stuck».
- **Уборка:** перед шагом удаляются `econ_regions` (+ товары) регионов, которых больше нет в `Regions`; после —
  история старше `history_retention_days` (60) и прогоны старше 500 последних.
- **Ручной пересчёт** («Пересчитать сейчас», B6): настоящий дополнительный шаг, `slot = NULL`, `trigger_kind =
  'manual'`, `actor_user_id`; расписание не сдвигает. Захват сериализуется `SELECT … FOR UPDATE` строки
  `econ_sim_settings`; если жив любой прогон (heartbeat свежее 10 минут) — `RunInProgress` (→ 409).

**Публичные функции `econ_tick`:**

| Функция | Назначение |
|---|---|
| `run_tick(session_factory=None, *, trigger='auto'\|'manual', actor_user_id=None, now=None, clock=None) -> RunSummary \| None` | прогон; `None` — авто-слот уже сделан/занят живым процессом; `now` фиксирует часы (тесты) |
| `run_manual(actor_user_id, session_factory=None) -> RunSummary` | ручной шаг; бросает `RunInProgress(run_id)` |
| `RunSummary.to_dict()` | `{run_id, trigger, slot, status, resumed, regions_total, regions_done, regions_failed, operations_posted, failed_region_ids, merchants_processed, merchant_items_sold, merchant_items_restocked, merchant_ops_posted, merchant_failures, merchant_failed_region_ids, shop_rows_purged, started_at, finished_at}` (поля торговцев — FEAT-183) |
| `slot_of(now=None)`, `slot_start(slot)` | номер слота / его начало (UTC) — для «следующий пересчёт в …» |
| `load_params(db)`, `load_groups(db)`, `is_tick_enabled(db)` | параметры `econ_sim_settings`, группы с цепочками, DB-рубильник |
| `region_state(row)`, `good_state(row)`, `account_balance(db, ref)` | строки ORM → датаклассы `econ_sim`, баланс счёта (0, если счёта нет) |
| `participating_regions(db)`, `build_grant_plan(db, params)`, `purge_orphans(db)` | список участников, план грантов, уборка (без коммита) |

Сессии `run_tick` открывает сам из `session_factory` (по умолчанию `database.SessionLocal`) и коммитит их сам;
сессию запроса ему передавать не нужно.

**Планировщик:** `start_scheduler()` вызывается из `@app.on_event("startup")` в `main.py`. Поток-демон стартует,
только если env `ECON_TICK_ENABLED` ∈ `1/true/yes/on` (по умолчанию выключено; в обоих compose-файлах `1`) и процесс
не pytest; один поток на процесс (модульный guard). Первая проверка через 30 с, затем каждые
`ECON_TICK_POLL_SECONDS` (по умолчанию 60, минимум 5). Каждая итерация читает `econ_sim_settings.tick_enabled`
(выключено → ничего) и вызывает `run_tick(trigger='auto')`; исключения ловятся и логируются, поток не умирает.
Ручной пересчёт работает независимо от обоих рубильников. `stop_scheduler()` / `is_running()` — для тестов.

### API живых регионов (`app/economy_api.py` + `app/economy_sim_crud.py`) — B6

Контракт — раздел 3.7 файла `features/FEAT-182-economy-living-regions.md`. Все пути под nginx `location /characters/`.
Права: GET — `economy:read`, запись — `economy:settings`, «Заполнить» — `economy:settings` **и** `economy:emit`
(`require_all_permissions`). Ошибки валидации — 422 с русским `msg`, бизнес-ошибки — 400/404 с русским `detail`.
Текстовые поля (названия, описание, слово поселения) обрезаются, `<`, `>` и управляющие символы отклоняются.

| Метод и путь | Что делает |
|---|---|
| `GET /characters/economy/regions/{id}/card` | **публичный**, без токена: `econ_sim.region_card` + `region_id, participating, updated_at` (= `last_tick_at`). Неизвестный регион / без шаблона / население 0 → `{region_id, participating: false}`. Чисел денег и запасов нет |
| `GET /characters/admin/economy/regions` | `{items}` — все `Regions` (LEFT JOIN `econ_regions`), кошелёк/казна из `econ_accounts`, `simulated` |
| `GET …/regions/{id}` | элемент + `goods` (12 строк в порядке групп); 404 «Регион не найден» |
| `PUT …/regions/{id}` | создаёт/обновляет строку; новая строка (или без товаров) с шаблоном получает товары шаблона, запас = норма; смена шаблона товары **не** перезаписывает; `goods` — частичный список (stock необязателен); норма пересчитывается |
| `POST …/regions/{id}/apply-template` | `{reset_stocks=true}` — товары и налог из шаблона, население сохраняется; запас = норма, цена ×1 при `reset_stocks`; 400, если шаблона нет |
| `POST …/regions/fill` | см. ниже |
| `GET …/regions/{id}/history?limit=1..200 (40)` | `{items}` новые сверху, `goods = {code: {stock, price_mult, produced, consumed}}` |
| `GET …/goods-groups`, `PUT …/goods-groups/{code}` | `{items}` / одна группа; цепочка: нельзя сам себе, циклы → 400 «Цепочка производства замыкается в круг» |
| `GET …/templates`, `PUT …/templates/{code}` | `{items}` / один шаблон с `goods`; переданные строки товаров upsert-ятся |
| `GET …/item-groups` | `q` (LIKE с экранированием `!`), `item_type` (enum items), `group` (код или `none`), `source` (`auto`/`manual`), `off_market`, `page`, `page_size ≤ 100`. `q`/`item_type` фильтруются в SQL, остальное — после автоправила в Python (каталог предметов маленький); группа и «вне рынка» — `econ_core.effective_item_group` (нет группы ⇒ вне рынка, FEAT-183). `in_quests` — есть `quest_objectives` `collect`/`deliver` с `target_id = item.id` |
| `PUT …/item-groups` | `{item_ids ≤ 500, group_code?, off_market?, reset?}`: отсутствующее поле не меняется, `null` — назад к авто, `reset` удаляет переопределения (нельзя вместе с полями); строка, где оба поля `null`, удаляется; несуществующие id пропускаются; ответ `{updated}` |
| `GET …/sim`, `PUT …/sim` | состояние (`tick_enabled`, `env_enabled`, `params`, `current_slot_start`, `next_slot_at`, `running`, `runs` — 20 последних); PUT сливает переданные параметры с сохранёнными, границы — `schemas.ECON_SIM_PARAM_BOUNDS`, плюс `price_min < price_max`, `prod_price_min < prod_price_max` |
| `POST …/sim/run` | «Пересчитать сейчас»: `econ_tick.run_manual`, ждёт окончания; ответ `RunSummary` с `id`/`trigger_kind`; 409 «Пересчёт уже идёт, попробуйте позже» |

**«Заполнить регионы по шаблонам»** (`fill_regions`): тело `{region_ids?, population_from_template=false,
reset_stocks=true, fund_purses=true, treasury_to_reserve=true, comment 3..500}`. Без `region_ids` — все регионы с
шаблоном; явно указанный регион без шаблона → 400. Первым запросом блокируются строки `econ_regions` (FOR UPDATE), затем
для каждого региона: население из шаблона (только если 0), товары шаблона, запас = норма; регион с населением 0
пропускается (`skipped_no_population`). Деньги — **доливка** через эмиссию: кошелёк до `econ_sim.starting_purse`,
казна (`treasury_to_reserve`) до резерва жалованья (`treasury_target` пробного шага `simulate_region` от заполненного
состояния; он же пишется в `econ_regions.treasury_target`). Без доливки казны жалованье равно 0, пока казна не
наберёт 7-дневный резерв налогами (~неделя), и кошельки после заполнения только тают. Сумма = `max(0, цель − баланс)`,
повторный клик эмитирует 0. **Одна операция `admin_emission` на регион** (с `region_id` — журнал фильтруется по
региону), ключ `econ_fill:r:<region>:p<id последней проводки кошелька>:t<…казны>` — два одновременных одинаковых
запроса получают один ключ, второй отбрасывается (`DuplicateOperation` → регион пропущен). Ответ:
`{regions, operation_id (последняя), operation_ids, emitted, emitted_purses, emitted_treasuries, skipped_no_population}`.

### Лорное население и масштаб (FEAT-186, миграция `032_econ_population_scale`)

- `econ_regions.population` и `econ_region_templates.default_population` — **лорное** население (до
  `schemas.ECON_MAX_POPULATION` = 1 000 000 000; колонка INT). API возвращает его как есть.
- Расчёт идёт на **расчётном** населении = лорное / `population_scale` — параметр «Пересчёта» (`econ_sim_settings.params`,
  int, по умолчанию 100, границы 1..10 000; отсутствующий ключ = 100). Единственная точка — `econ_sim.sim_population(pop,
  params)` (масштаб < 1 считается 1, отрицательное население → 0, результат может быть дробным: 50 жителей при масштабе
  100 = 0.5). `simulate_region` масштабирует `RegionState.population` сам; `norm_stock` / `demand_tick` /
  `needs_cost_day` / `starting_purse` / `starting_goods` принимают уже расчётное население — в `economy_sim_crud`
  (`_recompute_norms`, «Заполнить») его передают через `sim_population`. Гранты страны делятся по лорным числам
  (пропорция от масштаба не зависит). Торговцы и банки население не читают — они масштабируются через кошелёк и нормы.
- Админские ответы: у региона `sim_population`, у шаблона `default_sim_population` (только чтение, округлено до 0.01).
- Свойство кода: лорное N при масштабе 100 считается бит-в-бит как старое население N/100 (тест
  `tests/test_econ_population_scale.py`).
- Миграция 032 трогает **только шаблоны** и только поля, ещё равные значениям 028: `default_population` ×100,
  названия «Столичный регион», «Портовый регион», …, «Пограничный регион», «Сельский регион», описания про регион,
  слово для фраз «Регион» (м. р.). `econ_regions.population` и история не меняются — на проде там уже лорные числа.
  Downgrade возвращает значения 028 там, где поле ещё равно значению 032.
- **«Привести к масштабу»** — опции «Заполнить регионы по шаблонам»: `return_purse_excess` / `return_treasury_excess`
  (по умолчанию `false`). Часть кошелька жителей / казны региона выше тех же целей заполнения (`starting_purse` от
  расчётного населения / `treasury_target` пробного шага) уходит обратно в эмиссию ногами `кошелёк → emission` /
  `казна → emission` той же операции `admin_emission` (новых op type нет, сумма мира = 0). Вместе с доливкой баланс
  встаёт ровно на цель; повторный клик ничего не двигает. Нормы пересчитываются под расчётное население всегда, запас =
  норма при `reset_stocks`. Ответ получил `returned`, `returned_purses`, `returned_treasuries`; гонка с другим
  списанием → 409 «Баланс региона изменился во время заполнения, повторите».
- С `return_purse_excess` сначала приводятся позиции **жителей в банке** региона (`econ_banks` FOR UPDATE до счетов,
  порядок 3.8; `econ_bank.resident_rescale`): цели — устойчивое состояние шага жителей при кошельке = цели заполнения
  (вклады `floor(P* × s / (1 − s))`, `s = bank_resident_deposit_share`; займы `floor(P* × bank_resident_loan_share)`;
  у выключенного банка 0/0). Излишек вкладов и излишек займов сначала зачитываются друг в друга (без денег), остаток —
  деньгами: вклады из всего баланса `bank` (банк не уходит в минус, недоплата остаётся долгом перед жителями и вернётся
  тиком), займы из кошелька (не ниже 0). Нетто — одна нога `bank ↔ purse` той же `admin_emission`; вклады игроков и
  `bank_deposits` не трогаются. Ответ: `resident_deposits_out`, `resident_loans_repaid`. Повторный клик — 0.
  Слово по умолчанию в коде (`econ_sim.food_label` / `prosperity_label` / `region_card`, карточка без шаблона) — «Регион».

## NPC merchants (FEAT-183)

Торговец НПС — персонаж с `is_npc = 1` и активными строками `npc_shop_items` (таблица locations-service, миграция
`053_npc_shop_market`). Касса = `characters.currency_balance` НПС (счёт вида `character`, в минус уйти не может —
условное списание реестра). Отдельных таблиц торговцев в character-service нет; все настройки — 9 ключей
`merchant_*` в `econ_sim_settings.params` (`econ_sim.SimParams`, границы `schemas.ECON_SIM_PARAM_BOUNDS`).

### Контракт чтения этапа 3 (обязателен для обоих сервисов)

Цена торговца считается **только** через `econ_core` (раздел «Контракт этапа 3» выше) — locations-service (лавка
игрока, `crud.merchant_market`) и character-service (тик, вкладка «Торговцы») используют одни и те же SQL и функции:

1. **Живой или «обычный» (legacy):** `SQL_NPC_PLACE(:id)` → `SQL_RESOLVE_LOCATION(current_location_id)` → регион →
   `SQL_REGION_ECON(:region_id)` → `merchant_status(npc_row, region_row)`. Живой = НПС жив, есть локация, она не
   `dungeon`, относится к региону, регион симулируется (`template_code IS NOT NULL AND population > 0`). Иначе
   причина: `not_npc | dead | no_location | dungeon | no_region | not_simulated`. Статус считается на каждом запросе
   (переезд НПС / выключение региона действуют сразу).
2. **Группа предмета:** `sql_item_market(ids)` + `item_market_from_row` → `effective_item_group` (переопределение
   `econ_item_groups` поверх автоправила; **нет группы ⇒ вне рынка**).
3. **Множитель:** `SQL_REGION_MARKET(:region_id)` + `region_goods_from_rows` → `market_mult(living, group, off_market,
   mults)` — `price_mult` группы региона для живого торговца и рыночного предмета, иначе 1.
4. **Цены:** `ask = market_ask(buy_price, mult)`; игрок платит `discounted_ask(ask, charisma_discount_pct(cha))`;
   `bid = market_bid(sell_price или default_bid(item_base_price(items.price, group_base), merchant_bid_share), mult,
   ask)` (≤ `floor(ask × 0.5)`, 0 = не покупает); опт (докупка из региона) `wholesale_price(buy_price, mult,
   merchant_wholesale_share)`; единицы региона на предмет `units_per_item(buy_price, group_base)`; налог с выручки
   `trade_tax(amount, econ_regions.tax_rate)`.
5. **Склад:** `stock NULL` = безлимит **только** у legacy; у живого `NULL` = 0. Строки `origin='player'` — скуплено у
   игроков, только перепродаются (`restock_target = 0`).

### Единый порядок блокировок (3.5; заменяет FEAT-181/182 для этих потоков)

`econ_regions → econ_region_goods → npc_shop_items (по возрастанию id) → characters (по возрастанию id) →
econ_accounts (по возрастанию id)`. Тик региона: регион → товары → строки лавок его живых торговцев → их `characters`
(всё это **до** проводки `region_tick`, чтобы не держать счета в ожидании строк) → счета. Покупка/продажа игрока:
строка лавки → `characters` игрока и НПС → счета; регионы игрок не блокирует (цены и ставку налога читает без
блокировок — снимок последнего тика). «Пополнить кассы»: `characters` → счета.

### Шаг торговцев в тике (`app/econ_tick.py`, B6; математика — чистый `app/econ_merchant.py`, B5)

- **Начало прогона** (`_prepare_merchants`, best effort — сбой логируется, регионы тикают без торговцев):
  удаляются строки лавок удалённых НПС (`npc_id` нет в `characters`) → `RunSummary.shop_rows_purged`; строится карта
  `{region_id: [npc_id]}` живых торговцев (НПС с активными строками → `merchant_place` → `merchant_status`).
- **В транзакции региона** после блокировки товаров: `lock_merchants` — строки лавок этих НПС FOR UPDATE, затем
  `lock_characters` (касса), повторная проверка статуса (НПС, переехавший после построения карты, выпадает с INFO).
  Сбой чтения → торговцы региона пропущены, `merchant_failures += 1`, регион идёт дальше.
- **После проводки `region_tick`**, внутри `session.begin_nested()` (SAVEPOINT; перед ним `flush`, это же открывает
  транзакцию pysqlite в тестах): кошелёк после налога/жалованья → `econ_merchant.merchant_step` → `UPDATE stock`
  изменённых активных строк (`NULL` живого торговца становится числом) → `DELETE` строк `origin='player'` с остатком
  ≤ 0 → запас групп `econ_region_goods.stock += delta` (не ниже 0) → **одна** операция `merchant_trade` на регион:
  ноги на каждого торговца `кошелёк → НПС` (покупки жителей), `НПС → казна` (`trade_tax`, +10 % `казна → страна`
  добавляет реестр), `НПС → кошелёк` (докупка), `НПС → кошелёк` (содержание сверх 3× нормы кассы); ключ
  `merchant_trade:<run_id>:r:<region_id>`; metadata `{run_id, sold_value, tax, purse_budget, merchants: {"<npc_id>":
  {sold_items, sold_value, tax, restock_items, restock_value, upkeep}}}`. Все ноги нулевые → операции нет.
- **Ошибка в шаге** → откат SAVEPOINT (строки лавок, запасы, деньги — как до шага), ERROR в лог с id региона и
  классом ошибки, `merchant_failures += 1`, `merchant_failed_region_ids`; регион **коммитится**. В
  `econ_tick_runs.error` дописывается `торговцы — ошибка в регионах: <ids>` (статус прогона остаётся `done`).
  Строка `econ_region_history` пишется после шага (запасы и кошелёк уже с учётом торговцев).
- **Идемпотентность:** наследуется от региона (`last_run_id` + ключ `region_tick`); повтор того же прогона — регион
  `already`, `merchant_trade` второй раз не проводится (и ключ уникален).
- Строки торговцев legacy и неактивные строки не трогаются; строки «вне рынка» живого торговца не докупаются и не
  продаются жителям (остаток ведёт админ).

`RunSummary` (ответ «Пересчитать сейчас»): `merchants_processed`, `merchant_items_sold`, `merchant_items_restocked`,
`merchant_ops_posted`, `merchant_failures`, `merchant_failed_region_ids`, `shop_rows_purged`. В `GET …/sim` у каждого
прогона (`runs[]`, `running`) — вычисляемые `merchant_ops_posted` (операции `merchant_trade:<id>:r:%`) и
`merchant_failures` (разбор `error`; миграции у `econ_tick_runs` нет).

### API торговцев (`app/economy_api.py` + `app/economy_merchants_crud.py`)

| Метод и путь | Права | Что делает |
|---|---|---|
| `GET /characters/admin/economy/merchants?region_id=&living=` | `economy:read` | все НПС со строками лавок (включая неактивные строки и legacy) |
| `POST /characters/admin/economy/merchants/fund` | `economy:settings` **и** `economy:emit` | «Пополнить кассы торговцев» |

Ответ списка: `{items: [{npc_id, name, location_id, region_id, region_name, living, reason, tax_rate, cash,
cash_target, rows: [{row_id, item_id, item_name, group, off_market, origin, is_active, base_buy, base_sell, ask, bid,
market, stock, restock_target}], stock_value, last_trade}], totals: {merchants, living, cash}}`. `ask`/`bid` — текущие
цены (без харизмы); `stock` у живого — число (`NULL` → 0), у legacy `null` = безлимит; `cash_target` =
`econ_merchant.cash_target` (живые; у legacy 0); `stock_value` = Σ остаток × ask по активным строкам; `last_trade` —
из последних 10 операций `merchant_trade` региона, где есть этот НПС: `{operation_id, run_id, at, sold_items,
sold_value, tax, restock_items, restock_value, upkeep}` или `null`. Удалённый НПС до чистки тиком — `name: null`,
`reason: not_npc`.

Пополнение: тело `{region_ids?: [int] ≤ 500, npc_ids?: [int] ≤ 500, comment 3..500}` (без фильтров — все живые).
Блокирует `characters` живых торговцев (по возрастанию), сумма `max(0, cash_target − касса)` новыми деньгами;
**одна операция `admin_emission` на регион** (`эмиссия → НПС`, `apply_tax=False`, `region_id`, комментарий и
`actor_user_id`, metadata `{merchant_fund: true, targets}`), ключ
`merchant_fund:r:<region>:m<id последней проводки по счетам этих НПС>:h<crc32 набора НПС>` — повторный клик
эмитирует 0, два одновременных одинаковых — второй `DuplicateOperation` → регион пропущен. Ответ `{merchants (живых
рассмотрено), funded, operation_ids, emitted, skipped: [{npc_id, reason}]}`; причины пропуска: `at_target` (касса уже
≥ нормы), `no_target` (нет рыночных админских строк — норма 0), а для явно перечисленных `npc_ids` ещё
`not_merchant` (нет активных строк), `region_filtered` и причины legacy (`dungeon`, `not_simulated`, …). Отдельная
правка денег одного НПС — как раньше, в карточке НПС (`economy:adjust`).

## Banks (FEAT-184)

Один банк на регион (таблицы `econ_banks`, `bank_deposits`, `bank_loans`, миграция `031_econ_banks`). Деньги банка —
два счёта реестра с `ref_id = region_id`: `bank` (свои деньги банка: капитал, вклады жителей, погашения займов; из
него выдаются займы и платятся проценты) и `bank_deposits` (хранилище вкладов игроков = Σ `amount + interest_accrued`
открытых строк; никогда не идёт в займы → вклад игрока всегда снимаем). Чистая математика — `app/econ_bank.py`,
слой БД — `app/economy_bank_crud.py` (разделы: общие помощники → API игрока (B4) → тик (B5) → админка (B6)).
Параметры — 21 ключ `bank_*` в `econ_sim_settings.params` (`econ_tick.load_params`).

### Порядок блокировок (3.8, общий для всех потоков экономики)

`econ_regions → econ_region_goods → npc_shop_items (asc id) → econ_banks (asc region_id) → bank_deposits (asc id) →
bank_loans (asc id) → characters (asc id) → econ_accounts (asc id)`. Любое изменение строк/счетов банка X идёт под
`econ_banks(X) FOR UPDATE`. Потоки игрока `econ_regions` не блокируют.

| Поток игрока | Блокировки |
|---|---|
| вклад / снятие в X | `econ_banks(X)` → строка вклада (или новая) → `characters` → счета |
| перевод A→B / отправка игроку | `econ_banks{A, B}` asc → строки вкладов asc (новая строка получателя — последней) → `characters` (только при оплате из кошелька) → счета |
| займ в X / погашение в L | `econ_banks(X | L)` → строка займа → `characters` → счета |
| тик: проход банка X | `econ_banks(X)` → открытые вклады X → открытые займы X → счета (B, V, P региона X) |
| тик: взыскание займа L | `econ_banks` {L} ∪ банки вкладов должника asc → вклады должника → займ → `characters` → счета |
| тик: закрытие банка удалённого региона | `econ_banks(X)` → займы X → счета |
| удаление персонажа | `econ_banks` всех его вкладов/займов asc → вклады → займы → `characters` → счета |

### Банки в 6-часовом пересчёте (B5, контракт 3.7; `econ_tick.py` + раздел «Tick helpers» в `economy_bank_crud.py`)

После цикла регионов, каждый шаг — **в своей транзакции** (транзакция региона банковские таблицы не трогает):

1. **Закрытие банков удалённых регионов** (`_prepare_banks`): строка `econ_banks` без `Regions` → флаг выключен,
   вклады/займы жителей обнуляются, открытые займы → `written_off` (без денег), свои деньги банка `B(X) → W`
   операцией `treasury_closed` (ключ `bank_closed:r:<X>`, `apply_tax=False`; если позже в B(X) снова попали деньги —
   например, сгоревшие проценты досрочного закрытия — ключ `bank_closed:r:<X>:run<id>`), счёт `bank` деактивирован.
   Хранилище и строки вкладов остаются (перевод в другой банк / выплата при удалении персонажа).
2. **Проход банка** — банки с флагом, открытыми вкладами/займами или ненулевыми суммами жителей, по возрастанию
   региона; одна транзакция на банк: `econ_banks(X)` FOR UPDATE (пропуск, если `last_run_id` = этот запуск) → время
   берётся **после** блокировки → вклады → займы → `econ_bank.bank_step` (проценты, сроки, займы, жители, фактор
   ставки) → все строки записываются → одна операция `bank_tick` (ключ `bank_tick:<run>:b:<X>`, `apply_tax=False`,
   в metadata — счётчики) → `last_run_id`, `last_tick_at`, `accrued_at`, `last_stats` (+ `factor`, + `marks`). Банк
   включён для начислений, только если флаг стоит **и** регион существует; «жители» — только в симулируемом регионе
   (`econ_regions.template_code` и `population > 0`).
   **Прибыль в казну** (фикс 2026-11-01, `econ_bank.profit_to_treasury`): в каждом проходе (и у закрытого банка тоже)
   реализованный чистый процентный доход банка — `получено − выплачено`, где получено = проценты по займам жителей
   этого прохода + проценты/пени по займам игроков, реально погашенные или взысканные с прошлого прохода, а выплачено =
   проценты по вкладам игроков и жителей этого прохода + проценты по вкладам, выплаченные вне прохода (досчёт срочного
   вклада при снятии) — положительная часть × `bank_profit_to_treasury_share` (по умолчанию 1, диапазон 0…1), но не
   больше свободных денег (`lendable` — резерв жителей не трогается), уходит ногой `B(X) → T(X)` (`main`) в той же
   операции `bank_tick` (без налога стране). Счётчики `player_loan_income` и `profit_to_treasury` — в `last_stats`
   (админка «Банки» показывает их в «последнем пересчёте»). Убыток и не покрытый свободными деньгами остаток не
   переносятся. Доход по займам игроков считается по метке: Σ по всем займам банка `max(0, paid_total +
   collected_total − principal)` (сначала возвращается тело займа, потом засчитываются проценты); выплаты вне прохода —
   по метке Σ `interest_total` всех вкладов банка. Метки лежат в `last_stats.marks` (`loan_income`,
   `deposit_interest`); при первом проходе после выкладки метки нет → берётся текущее значение (накопленная раньше
   прибыль не выгребается — её можно вернуть кнопкой «Вернуть капитал в казну»). Известные упрощения: списанный займ
   прибыль не уменьшает (тело не вернулось → дохода просто нет); сгоревшие при досрочном закрытии срочного вклада
   проценты (`V → B`) в «получено» не засчитываются (консервативно).
3. **Взыскание** — займы `active|overdue` с `due_at <= now`, по возрастанию id; одна транзакция на займ: долг
   доначисляется до «сейчас», затем `econ_bank.plan_collection` (вклады до востребования → срочные (сначала
   начисленные проценты) → кошелёк, не больше, чем есть) → операция `loan_collect` (ключ `loan_collect:<run>:l:<id>`:
   `V(Y) → B(L)` по каждому банку вкладов + `C → B(L)`); долг 0 → займ `closed`. Повтор того же запуска — no-op по ключу.

Сбой банка/займа откатывает только его (лог: регион/займ + класс ошибки), остальное идёт дальше; начисление по
времени — на следующем запуске ничего не теряется. Нет таблиц (тик раньше миграции 031) — проходы пропускаются с
предупреждением. `RunSummary` (ответ «Пересчитать сейчас»): `banks_processed`, `bank_ops_posted`, `bank_failures`,
`bank_failed_region_ids`, `bank_interest_paid` (проценты игрокам и жителям), `loans_overdue`, `loans_collected`,
`collected_amount`, `banks_closed`. Ошибки банков пишутся в `econ_tick_runs.error` с префиксом
`BANK_ERROR_PREFIX` («банки — ошибка в регионах: …»); в списке запусков (`economy_sim_crud._run_dict`) выводятся
`bank_ops_posted` и `loans_collected` (по ключам операций) и `bank_failures` (из текста ошибки). На статус запуска
сбои банков не влияют (как у торговцев).

**Снятие созревшего срочного вклада до тика:** `withdraw` доплачивает проценты последнего неполного периода
`[accrued_at, matures_at)` (`matured_term_interest`: только включённый банк, только из свободных денег `lendable`)
ногой `B(X) → V(X)` `interest` в той же операции `bank_withdraw`.

**Удаление персонажа** (`crud.post_character_deletion`, до блокировки персонажа): открытые вклады →
`V(Y) → T(Y)` (`W`, если региона Y нет) в той же операции `character_deleted`, что и кошелёк (налог 10 % — как с
кошелька), строки закрыты; открытый займ → `written_off` (убыток банка, без денег). У НПС банковских строк нет — шаг
пропускается.
| админ: флаг / капитал / списание долга | `econ_banks(X)` (вставляется, если нет) → строка займа → счета |
| «Заполнить регионы» с `open_banks` | строки `econ_regions` → `econ_banks` asc → счета (проводки заливки и капитала) |

### API игрока (B4, контракт 3.9; роутер `economy_api.py`, префикс `/characters/economy/bank`)

| Метод и путь | Тело / query | Ответ |
|---|---|---|
| `GET /npc/{npc_id}?character_id=` | — | `BankView` (без гейта; долг займа — проекция на «сейчас», не сохраняется) |
| `POST /npc/{npc_id}/deposit` | `BankDepositIn {character_id, kind: demand\|term, term_days (term: 7/14/28; demand: null), amount, request_id?}` | `BankActionOut {message, operation_id, wallet, view}` |
| `POST /npc/{npc_id}/withdraw` | `BankWithdrawIn {character_id, deposit_id, amount? (до востребования — обязателен; срочный — весь вклад), request_id?}` | `BankActionOut` |
| `POST /npc/{npc_id}/transfer` | `BankTransferIn {character_id, deposit_id, to_region_id, amount, request_id?}` — свой вклад до востребования → свой вклад в другом банке | `BankActionOut` |
| `POST /npc/{npc_id}/send` | `BankSendIn {character_id, source: wallet\|deposit, deposit_id (только для deposit), recipient_name, to_region_id, amount, request_id?}` | `BankActionOut` |
| `POST /npc/{npc_id}/loan` | `BankLoanIn {character_id, amount, term_days: 7/14/28, request_id?}` | `BankActionOut` |
| `POST /npc/{npc_id}/repay` | `BankRepayIn {character_id, amount, request_id?}` (у любого банкира, даже если банк выключен) | `BankActionOut` |
| `GET /summary?character_id=` | — | `BankSummary` (владелец или `economy:read`; без банкира) |
| `GET /regions` | — | публичный список включённых банков `[{region_id, name, country_name}]` |

**Проверки банкира — в фиксированном порядке:** 1) JWT → персонаж существует (404) и принадлежит пользователю (403),
не НПС (403); 2) НПС существует, `is_npc`, `npc_role = 'banker'` (иначе 404 «Банкир не найден»), не мёртв (409);
3) блокировка активности (только POST, 409 с текстом `activity_lock`); 4) персонаж в локации банкира (400);
5) гейт FEAT-145 (только POST): `locations_client.check_npc_gate` → `GET /locations/internal/action-gate`
(`action_type=npc_dialogue`, `target_ref=npc_id`, `X-Internal-Token`, 5 с), `false` → 403, сбой/не-200 → 503
(fail-closed); вызывается **без открытой транзакции** (чтение шагов 1–4 откатывается до HTTP); 6) регион банкира
(`econ_ledger.resolve_location`, нет → 409). POST-обработчики — `async def`, синхронная работа с БД идёт в threadpool;
шаги 1–4 и 6 повторяются внутри транзакции операции.

**Проводки:** вклад `C → V(X)` (`bank_deposit`); снятие `V(X) → C`, досрочное закрытие срочного — ещё
`V(X) → B(X)` нога `interest` (сгоревшие проценты) (`bank_withdraw`); перевод `V(A) → V(B)` + комиссия
`V(A) → T(X)` нога `commission` (налог 10 % в страну добавляет реестр) (`bank_transfer`); отправка игроку — то же из
кошелька `C → V(B)` / `C → T(X)` или со своего вклада (из одного хранилища в то же — только комиссия, двигаются
строки); займ `B(X) → C` (`loan_issue`); погашение `C → B(L)` (`loan_repay`). X — регион банкира, L — банк займа.
Комиссия = `max(fee_min, ceil(amount × fee_rate))`, берётся **сверх** суммы из источника.

**Правила:** минимальная сумма `bank_min_amount` (кроме снятия/погашения всего остатка); новый вклад до
востребования начинает с `interest_base = 0` (процент — со следующего периода), пополнение не меняет
`interest_base`, снятие — `interest_base = min(base, amount)`; срочный — ставка `term_rate × factor` фиксируется при
открытии, не больше 10 открытых срочных вкладов на персонажа; срочный после `matures_at` отдаётся с процентами
(даже если тик ещё не превратил его во вклад до востребования); займ — не больше `loan_cap(level)` и свободных денег
банка (`lendable`: баланс `bank` минус резерв под вклады жителей), один открытый займ на персонажа
(`uq_bank_loans_active`), просроченный займ → «Должник», новые не выдаются; при погашении долг сначала
доначисляется до текущей минуты. Получатель перевода — имя персонажа-игрока (`is_npc = 0`; сравнение по collation колонки — без учёта регистра и ё): нет → 404,
несколько → 409, сам себе → 400; вклады получателя в ответе не раскрываются.

**Идемпотентность:** `request_id` (`^[A-Za-z0-9-]{8,64}$`) → ключ реестра `bank:<dep|wd|tr|send|loan|repay>:c<id>:<request_id>`;
повтор → 409 «Операция уже выполнена» (проверка до бизнес-проверок и ещё раз после блокировки банка; гонку ловит
уникальный ключ реестра). Конфликт уникальных ключей БД → 409 «Не удалось выполнить операцию, попробуйте ещё раз».
Суммы — строгие целые 1…1e9 (float/строка/bool → 422). Логи — только id и суммы.

### Таблицы (миграция `031_econ_banks`)

| Таблица | Ключ | Назначение |
|---|---|---|
| `econ_banks` | `region_id` (без FK на `Regions`) | флаг «Банк есть» `is_enabled`, фактор ставки вкладов `deposit_rate_factor`, вклады/займы жителей числами (`resident_deposits`, `resident_loans` + carry), часы жителей `accrued_at`, `capital_seeded_at` (стартовый капитал уже взят), `last_run_id` / `last_tick_at` / `last_stats` (JSON, ключи `econ_bank.STAT_KEYS`) |
| `bank_deposits` | `id`; FK `region_id → econ_banks`; `uq (region_id, demand_owner_id)` — один открытый вклад до востребования на банк | вклады игроков: `kind` demand/term, `status` open/closed, `amount`, `interest_base` (минимальный остаток периода), `interest_accrued` (только срочный), `rate_day` (срочный — фикс.), `term_days`, `matures_at`, `accrued_at` |
| `bank_loans` | `id`; FK `region_id → econ_banks`; `uq (active_character_id)` — один открытый займ на персонажа | `status` active/overdue/closed/written_off, `principal`, `debt` (с процентами и пенями), итоги (`interest_total`, `penalty_total`, `paid_total`, `collected_total`, `written_off`), ставки фикс. при выдаче, `due_at`, `accrued_at`, `closed_by_user_id` + `note` (списание админом) |

### Админ-API (B6, контракт 3.10; префикс `/characters/admin/economy`)

Чтение — `economy:read`, изменения — `economy:settings` (новых прав нет). Ответы — обычные словари.

| Метод и путь | Тело | Ответ |
|---|---|---|
| `GET /banks` | — | `{items: [BankAdminItem], totals: {banks, enabled, own_funds, player_deposits, resident_deposits, player_loans_debt, resident_loans, debtors}}` — только регионы со строкой `econ_banks` |
| `GET /banks/debtors` (объявлен до `/banks/{region_id}`) | — | список `{loan_id, character_id, character_name, region_id, region_name, debt, principal, due_at, overdue_days, penalty_total}` — открытые займы после `due_at` с долгом, долг по убыванию |
| `GET /banks/{region_id}` | — | `{item, deposits (открытые, 500 новейших), loans (открытые)}` — поля игрока + `character_id`, `character_name` (+ `status` у вкладов); 404 «Банк не найден» (редактор региона читает флаг отсюда) |
| `PUT /banks/{region_id}` | `BankFlagIn {is_enabled, seed_capital = true}` | `BankAdminItem`; 404 «Регион не найден»; создаёт строку (`accrued_at = now`); первое включение с `seed_capital` и `capital_seeded_at IS NULL` → `bank_capital` `T(X) → B(X)` на `min(bank_start_capital, max(0, казна − econ_regions.treasury_target))` (только излишек казны над её резервом; фикс 2026-11-01 — раньше брал всю казну, и жалованье падало до 0), ключ `bank_capital:r:<X>:seed`, `capital_seeded_at = now` даже при 0 (повторное включение капитал не берёт) |
| `POST /banks/{region_id}/capital` | `BankCapitalIn {direction: in\|out, amount 1…1e9, comment 3…500}` | `{operation_id, bank_balance, treasury_balance}`; `in` больше положительной казны → 400 «В казне региона только N»; `out` больше `lendable` (резерв жителей остаётся) → 400 «Банк может вернуть не больше N»; нет строки банка → 404; без налога; ключ `bank_capital:r:<X>:p<последняя проводка B(X)>:<dir>:<amount>` |
| `POST /banks/loans/{loan_id}/write-off` | `BankWriteOffIn {comment}` | `BankLoanOut`; долг доначисляется до «сейчас», затем `written_off += debt`, `debt = 0`, `status = written_off`, `active_character_id = NULL`, `closed_by_user_id`, `note`; денег не двигает (убыток банка), снимает «Должник»; закрытый → 409 «Займ уже закрыт», нет → 404 |

`BankAdminItem`: `region_id, region_name, country_name, enabled` (строка включена и регион существует), `simulated`,
`bankers` (**список** `{npc_id, name}` живых НПС с ролью `banker`, чья локация разрешается в регион), `own_funds`
(баланс `bank`), `vault` (баланс `bank_deposits`), `deposits_sum` (Σ открытых строк), `vault_ok`, `deposits_count`,
`term_count`, `resident_deposits`, `resident_loans`, `reserve`, `lendable`, `loans_count`, `loans_debt` и
`overdue_count` (по долгу, спроецированному на «сейчас»), `rate_factor`, `demand_rate_day`, `term_rates
[{term_days, rate_day}]`, `capital_seeded_at`, `last_tick_at`, `last_stats` (`{}` до первого прохода).

**Интеграция с экономикой:** `GET /regions` (и деталь региона) — `bank_enabled`; публичная карточка региона —
`has_bank` в обеих формах (включая `participating: false`); `POST /regions/fill` — `open_banks` (по умолчанию `true`):
регионам с шаблоном `capital` / `port` (`BANK_TEMPLATE_CODES`) и жителями после заполнения включает банк и один раз
берёт стартовый капитал **после** пополнения казны, ответ `+ banks_opened` (регионы, чей банк включила именно эта
заливка); строки `econ_banks` блокируются до проводок заливки (порядок 3.8). Сводка — `totals.banks`,
`totals.bank_deposits`, `invariant.bank_deposits_expected` (Σ открытых строк) / `bank_deposits_actual` (Σ хранилищ),
расхождение роняет `ok`; счета `bank` / `bank_deposits` — региональные (имя из `Regions`, операции с `region_id`), в
«системные счета» сводки не попадают, ручная корректировка их запрещена (`ADJUST_FORBIDDEN_KINDS`), эмиссия в них
невозможна.

## Region events (FEAT-187)

Временные модификаторы регионов — кризисы (засуха, чума, потоп…) и благоприятные события (урожайный год, ярмарка…).
Всё живёт в character-service: таблицы и сид — миграция `033_econ_region_events`, чистая математика —
`app/econ_events.py`, проход событий в тике — `app/econ_tick.py`, БД-помощники и админ-логика —
`app/economy_events_crud.py`, маршруты — `app/economy_api.py`. Подробности решения — `features/FEAT-187-*.md` §3.

### Таблицы (миграция `033_econ_region_events`)

- `econ_event_templates` — шаблоны, которые заводит админ: `code` (неизменяемый slug, на него ссылаются цепочки),
  `name`, `icon` (белый список `EVENT_ICONS`), `kind` good/bad, `player_text` (≤ 500, видят игроки), `admin_note`,
  `trigger_kind` random / low_stability (бунт) / manual (только руками), `weight`, `duration_min_days` /
  `duration_max_days`, `scope` region / neighbours / country / world, `spread_chance` (за жизнь события),
  `region_templates` и `seasons` (JSON, пусто = любые), `effects` (JSON, ≤ 12), `chains` (`[{code, chance}]`),
  `is_enabled`. Сид — 14 стартовых шаблонов (`EVENT_TEMPLATES` в миграции).
- `econ_region_events` — **один экземпляр события в одном регионе: и активное состояние, и вечная история**. Снимок
  шаблона на момент старта (`template_code, name, icon, kind, player_text, trigger_kind, effects, chains,
  spread_chance`) + `region_name` / `country_id`; `origin` random / manual / spread / chain / riot, `parent_event_id`
  (источник распространения/цепочки), `root_event_id` (первый экземпляр многорегионного старта), `generation`;
  `status` active / ended / cancelled, `started_at`, `ends_at`, `ended_at`; `origin_key` UNIQUE (идемпотентность
  бросков и ручного `request_id`), `active_key` UNIQUE (`r<region>:<code>` пока активно — один активный экземпляр
  шаблона в регионе); итоги разовых эффектов: `applied_at`, `applied_run_id`, `population_before/after`, `outcome`
  (`{stock_lost: {group: units}, treasury_expense, operation_id}`); аудит: `started_by_user_id`,
  `cancelled_by_user_id`, `cancel_comment`. Нет FK на `Regions` / `econ_regions` / `econ_tick_runs` (история
  переживает их), `template_id` → SET NULL при удалении шаблона.
- `econ_regions.low_stability_since` — «часы бунта» (ставит/сбрасывает тик).

### Эффекты (3.4)

| type | поля | когда | рычаг |
|---|---|---|---|
| `production` / `consumption` | groups, mult 0…5 | каждый шаг | копия производства / потребления группы × m |
| `labor` («больные жители») | mult 0…1.5 | каждый шаг | производство всех групп × m |
| `price` | groups, mult 0.2…5 | каждый шаг | `price_mult × m` в пределах `price_min…price_max` |
| `tax_income` | mult 0…5 | каждый шаг | налог × m |
| `stability` / `prosperity` | delta −10…10 | каждый шаг | ± к показателю |
| `merchants_halt` | — | каждый шаг | торговцы не докупают |
| `bank_panic` / `loan_boom` | — / mult 1…5 | проход банков | жители забирают вклады / больше займов |
| `stock_loss` | groups, share 0…0.9 | один раз | запасы × (1 − share) |
| `treasury_expense` | share 0…0.9 | один раз | операция `region_event` казна → кошелёк жителей, без налога, ключ `region_event:e<id>` |
| `population` | pct −0.5…0.5 | один раз | лорное население × (1 + pct), не ниже масштаба |

Несколько событий складываются (произведения множителей, суммы дельт) и обрезаются параметрами
`event_mult_min/max`, `event_delta_max`. Без активных событий `simulate_region(mods=None)` считает побитово как раньше.
Разовые эффекты применяются **один раз** в транзакции региона первого пересчёта (авто или ручного) после старта.

### Тик (3.6)

Проход событий после подготовки торговцев, до цикла регионов, best effort (ошибка → `события — ошибка: …` в
`econ_tick_runs.error`, регионы всё равно считаются): окончание по часам в **каждом** прогоне; броски (бунт →
случайное → цепочки → распространение) — **только в плановых слотах** и при `events_enabled = 1`, RNG от
`слот:регион:цель`, ключи `auto:<slot>:r<R>`, `riot:…`, `chain:…`, `spread:…`. Сезон — `GET /locations/game-time`
(3 с; сбой → только шаблоны без сезона). Соседи — `region_transition_arrows` в обе стороны, иначе регионы той же
страны. Параметры (`/admin/economy/sim`): `events_enabled, event_rate_per_season, event_season_days, event_max_active,
event_mult_min, event_mult_max, event_delta_max, event_spread_max_depth, event_riot_stability, event_riot_after_days`.

**Порядок блокировок (3.6.1, заменяет FEAT-184 3.8):** `econ_regions → econ_region_goods → econ_region_events (asc id)
→ npc_shop_items (asc id) → econ_banks (asc region_id) → bank_deposits → bank_loans → characters → econ_accounts`.
Проход событий и админ-потоки трогают только строки событий (вставки / UPDATE / `FOR UPDATE` одной строки при отмене).

### API (B4, контракт 3.7; префикс `/characters`)

Чтение — `economy:read`, изменения — `economy:settings` (новых прав нет). 401 без токена, 403 без права.

| Метод и путь | Тело / запрос | Ответ и отказы |
|---|---|---|
| `GET /admin/economy/events/templates` | — | `List[EventTemplateOut]` (kind, name) + `active_count` |
| `POST /admin/economy/events/templates` | `EventTemplateIn` | 201 `EventTemplateOut`; 409 «Шаблон с кодом «{code}» уже есть»; 400 «Неизвестная группа товаров: {code}» / «Неизвестный шаблон региона: {code}» / «Цепочка ссылается на неизвестное событие: {code}» / «Событие не может вызывать само себя»; 422 — границы 3.8 (лишнее / недостающее поле эффекта, иконка, сезон, длительность…) с русским `msg` |
| `PUT /admin/economy/events/templates/{id}` | `EventTemplateUpdate` (всё, кроме `code`; `code` в теле игнорируется) | `EventTemplateOut`; 404 «Шаблон события не найден»; те же 400. Идущие экземпляры сохраняют снимок |
| `DELETE /admin/economy/events/templates/{id}` | — | 204; 404; 409 «На это событие ссылаются цепочки: «…»»; у экземпляров `template_id = NULL` |
| `GET /admin/economy/events/active?region_id=` | — | `List[RegionEventOut]` (status active, `ends_at > now`, по `ends_at`) |
| `POST /admin/economy/events/start` | `EventStartIn {template_id, region_id, scope?, duration_days? 0…365, request_id? [A-Za-z0-9-]{8,64}}` | `{started: [RegionEventOut], skipped: [{region_id, region_name, reason (русский текст)}]}`; 404 шаблон / «Регион не найден»; 409 «Регион не участвует в пересчёте — у него нет шаблона или населения»; ничего не запущено → 409 с первой причиной («В регионе уже идёт «…» — отмените его или дождитесь конца»); тот же `request_id` → 409 «Событие уже запущено». Выключенные шаблоны и любой триггер запускаются; `event_max_active` не действует; разовые эффекты — при следующем пересчёте |
| `POST /admin/economy/events/{id}/cancel` | `EventCancelIn {comment 3…500}` | `RegionEventOut` (cancelled, `ended_at = now`, `active_key = NULL`); 404 «Событие не найдено»; 409 «Событие уже закончилось». Разовые итоги не откатываются |
| `GET /admin/economy/events/history` | `region_id, template_code, kind, status, origin, date_from, date_to (YYYY-MM-DD, по started_at), page, page_size ≤ 200` | `{items, total, page, page_size}` (новые сначала); 422 на плохой запрос; 400 «Дата начала периода позже даты конца» |
| `GET /economy/regions/{id}/card` (публичный) | — | `+ events: [{code, name, icon, kind, text, started_at, ends_at}]` в **обеих** формах (`[]` для неучаствующих); без чисел эффектов |
| `GET /admin/economy/regions` | — | у элемента `+ active_events: [{name, icon, kind}]` |
| `GET /admin/economy/sim`, `POST …/sim/run` | — | счётчики `events_ended, events_started, events_spread, events_chained, riots_started, events_applied, event_expense_ops, events_failed`; у ручного прогона — из `RunSummary`, в списке прогонов — **выведены** из экземпляров (`run_id` / `applied_run_id` / `outcome.operation_id`; `events_ended` — окончания между стартом предыдущего прогона и этого, приблизительно; `events_failed` — части текста ошибки) |

### Контракт для будущей газеты (3.1.2)

Читать `econ_region_events` напрямую: `SELECT … ORDER BY started_at`. Строки **никогда не удаляются** (`purge_old` их
не трогает), содержат снимки имени региона и шаблона — переименование/удаление региона или шаблона историю не ломает.
Поля для текста: `region_name, name, icon, kind, player_text, origin, started_at, ends_at, ended_at, status,
cancel_comment` (только для админов), итоги — `population_before/after`, `outcome`. Объём ≈ 1 строка на регион за
49 дней. Публичного читателя истории пока нет — его добавит фича газеты.

## Mint and season quota (FEAT-191)

Этап 5а экономики: два штатных источника новых марок — **монетный двор** (один на страну, в столице) и **квота
сезона**. Деньги — только проводки книги счетов со счёта `emission`. Модули: чистый `app/econ_mint.py` (календарь,
расчёт двора, деление квоты), БД — `app/economy_mint_crud.py`, проходы тика — `econ_tick._quota_pass` / `_mint_pass`,
роутер — `app/economy_api.py`.

### Операции книги (econ_core, копии ×4)

| op_type | Ноги | Ключ идемпотентности |
|---|---|---|
| `mint_court` | `emission → country_treasury(страна)`, `region_id` = столица | `mint_court:<run_id>:c<country_id>` |
| `mint_player` | `emission → character` | `mint:<character_id>:<request_id>` |
| `season_quota` | `emission → region_treasury(R)` по всем участвующим регионам (одна операция) | `season_quota:p<period_index>` |

Все три — в `OP_TYPES`, `SOURCE_OP_TYPES` и `MINT_OP_TYPES`, **не** требуют комментария, `apply_tax=False`.
`mint_player` засчитывается заданиям БП «заработай марки» (battle-pass не исключает его).

### «Сезон» (3.3)

Сезон + праздник после него = 49 реальных дней, 4 периода в год. character-service **читает `game_time_config`
напрямую** (таблица locations-service, только чтение, одна строка); формула `compute_game_time`:
`elapsed = max(0, floor((now − epoch)/86400) + offset_days)`, `index = elapsed // 49` (абсолютный, монотонный),
`year = index // 4 + 1`, `season = spring|summer|autumn|winter`, `starts_at = epoch + (index·49 − offset_days) дней`,
`ends_at = starts_at + 49 дней`. Раскладка календаря продублирована в `econ_mint.YEAR_SEGMENTS` — держать в синхроне с
`locations-service/app/crud.py` и `frontend/src/utils/gameTime.ts`. Нет строки/таблицы календаря → квота пропускается,
двор и монетчики закрыты («календарь мира недоступен»). Правка календаря назад повторно использует счётчик и ключ квоты
(второй квоты нет); вперёд — пропущенные сезоны не наверстываются.

### Таблицы (миграция `034_econ_mint`, без FK)

- `econ_mints` — по стране: `country_id` PK, `capital_region_id` (NULL = авто), `season_limit` (NULL = параметр
  `mint_season_limit`), `is_enabled` (по умолчанию 1), `updated_at`, `updated_by`. Нет строки = всё по умолчанию.
- `econ_mint_items` — руда, которую принимает монетчик: `item_id` PK, `marks_per_item`, `is_enabled`, `updated_*`.
- `econ_mint_seasons` — общий лимит страны за сезон (двор + игроки), блокируемый счётчик: PK `(country_id,
  period_index)`, `minted_court`, `minted_players`, `ore_units_court`, `ore_units_players`, `created_at`, `updated_at`.
  Строка создаётся `ensure_season_row` в **своей короткой транзакции** (никогда под другими блокировками); не чистится.

Новые параметры пересчёта (JSON `econ_sim_settings.params`, без миграции): `quota_season_amount` (0, 0…1e9),
`mint_season_limit` (0, 0…1e9), `mint_court_marks_per_unit` (8.0, 0.01…10 000), `mint_court_threshold_pct`
(100.0, 0…1000). Значения 0 = всё выключено до настройки админом.

### Столица и «двор работает» (3.4)

Столица: `econ_mints.capital_region_id`, если регион существует и принадлежит стране (`manual`); иначе единственный
регион страны с шаблоном `capital` (`auto`); 0 или ≥ 2 таких → столицы нет (`none`). Устаревшая ручная столица
игнорируется (`override_stale` в админке). Двор работает, когда есть столица, `is_enabled`, столица участвует
(`template_code` и `population > 0`), у неё есть строка `econ_region_goods('ore_metal')`, лимит > 0 и календарь
доступен. Причины закрытия: «у страны не выбрана столица», «двор выключен», «столица не участвует в экономике»,
«в столице не ведётся запас руды и металла», «лимит не задан», «календарь мира недоступен».

### Тик (3.6 / 3.7)

- **Квота** — перед циклом регионов, своя транзакция: `quota_season_amount > 0` и календарь есть → если операции с
  ключом `season_quota:p<index>` ещё нет — одна операция `emission → казны` участвующих регионов (`SQL_PARTICIPATING`),
  деление по населению методом наибольших остатков (сумма ровно равна квоте, ничьи → меньший id). Сбой → `квота —
  ошибка` в `econ_tick_runs.error`, повтор в следующем прогоне. Работает и в ручных прогонах (ключ сезона).
- **Двор** — после цикла регионов, до банков, транзакция на страну: `econ_regions(столица) → econ_region_goods(столица,
  ore_metal) → econ_mint_seasons(страна, сезон)` FOR UPDATE → `excess = max(0, stock − norm·threshold/100)`,
  `marks = min(floor(excess·rate), остаток лимита)`, `units = min(excess, ceil_3(marks/rate))` → `stock −= units`,
  счётчик += → `mint_court`. Сбой страны → `чеканка — ошибка в странах: …`, остальные идут. Марки попадают в регионы
  через гранты страны **следующего** прогона (план грантов фиксируется при захвате прогона).
- `RunSummary`: `quota_amount, quota_failed, mint_court_ops, mint_court_marks, mint_failures, mint_failed_country_ids`.

### Порядок блокировок (3.12, заменяет FEAT-187 3.6.1)

`econ_regions → econ_region_goods → econ_region_events (asc id) → econ_mint_seasons → npc_shop_items (asc id) →
econ_banks (asc region_id) → bank_deposits (asc id) → bank_loans (asc id) → character_inventory (asc id) →
characters (asc id) → econ_accounts (asc id)`. Транзакция региона не трогает `econ_mint_seasons` /
`character_inventory`. Двор: `econ_regions → econ_region_goods → econ_mint_seasons → econ_accounts`. Игрок:
`econ_regions → econ_region_goods → econ_mint_seasons → character_inventory → characters → econ_accounts`. Квота:
только `econ_accounts`.

### Монетчик — API игрока (3.8; роль НПС `minter`)

Порядок проверок как у банкира: 1 JWT + владелец + персонаж игрока (403) → 2 НПС существует, `is_npc`, роль `minter`
(404 «Монетчик не найден»), не мёртв (409) → 3 блокировка активности (POST) → 4 та же локация (400) → 5 FEAT-145
(POST, fail-closed, 403 / 503) → 6 локация → регион → страна; у страны есть столица, и это не регион монетчика → 409
«Монетный двор есть только в столице страны — этот монетчик ему не служит»; двор не работает → 409 «Монетный двор
закрыт: {причина}» (GET отдаёт вид с `working=false`).

| Метод и путь | Тело / запрос | Ответ и отказы |
|---|---|---|
| `GET /characters/economy/mint/npc/{npc_id}?character_id=` | — | `MintView` (сезон, лимит, отчеканено двором/игроками, остаток, принимаемая руда с `have` и `max_by_limit`, кошелёк) |
| `POST /characters/economy/mint/npc/{npc_id}/mint` | `MintIn {character_id, item_id, quantity 1…10000, request_id [A-Za-z0-9-]{8,64}}` | `MintActionOut {message, operation_id, marks, quantity, requested, partial, wallet, view}` — `quantity`/`marks` = реально принятые штуки и выплата; при нехватке лимита принимается `floor(остаток / marks_per_item)` шт., `partial=true`, сообщение «Принято N из M шт. — лимит сезона исчерпан, остальная руда осталась у вас. Отчеканено …»; иначе «Отчеканено …: руда × N»; 400 «Монетный двор не принимает этот предмет» / «Не хватает: …» (проверка по **запрошенному** количеству); 409 «Монетный двор исчерпал лимит до dd.mm.yyyy» (не влезает ни одной штуки) / «Операция уже выполнена» |

Поток (одна транзакция, роутер коммитит): `ensure_season_row` (своя транзакция) → блокировки → проверка ключа →
предмет включён и его действующая группа `ore_metal` → лимит: `accepted = min(quantity, floor(остаток /
marks_per_item))`, 0 → 409 (частичный приём, решение пользователя 2026-11-01; раньше запрос отклонялся целиком) →
**руда списывается прямо из `character_inventory`** (в сумке должно быть всё **запрошенное** количество, списывается
только `accepted`; только обычные стопки: `enhancement_points_spent = 0`, без камней, без прочности; строки
`FOR UPDATE` по id; DELETE или `quantity − q`) → `stock += accepted × units_per_item` → счётчик `+= accepted ×
marks_per_item` → `mint_player` последним шагом (в metadata `quantity` = принято, `requested` = запрошено). Любой
отказ откатывает всё — руда не теряется; повтор с тем же `request_id` → 409 «Операция уже выполнена».

**Межсервисная запись:** character-service пишет в таблицу inventory-service `character_inventory` напрямую (тот же
принятый приём, что `locations-service houses._take_materials`). Если inventory-service заведёт производные кэши
сумки — поток чеканки должен их обновлять.

### Админ-API (3.10; префикс `/characters/admin/economy`)

| Метод и путь | Права | Описание |
|---|---|---|
| `GET /mint` | `economy:read` | `MintAdminOut`: текущий сезон, параметры, по каждой стране — столица (auto/manual/none, кандидаты, устаревшая ручная), работает ли и почему нет, лимит (свой/по умолчанию), отчеканено двором/игроками, остаток (0, если двор закрыт — как у игрока), запас руды столицы и норма, монетчики (`in_capital`) |
| `PUT /mint/countries/{country_id}` | `economy:settings` + `economy:emit` | `MintCountryIn {capital_region_id\|null, season_limit 0…1e9\|null, is_enabled}` (все ключи обязательны); 404 «Страна не найдена»; 400 «Регион не принадлежит этой стране» |
| `GET /mint/items` | `economy:read` | `List[MintItemOut]` с `effective_group` и `valid` |
| `PUT /mint/items/{item_id}` | `economy:settings` + `economy:emit` | `MintItemIn {marks_per_item 1…1e6, is_enabled}`; 404 «Предмет не найден»; 400 «Чеканить можно только руду и металл (группа «Руда и металл»)» |
| `DELETE /mint/items/{item_id}` | `economy:settings` + `economy:emit` | 204; 404 |
| `GET /mint/quotas?limit=20` | `economy:read` | `List[QuotaOut]` — история операций `season_quota`, новые сначала |
| `PUT /sim` (существующий) | `economy:settings` | изменение `quota_season_amount`, `mint_season_limit` или `mint_court_marks_per_unit` без `economy:emit` → 403 «Нужно право на эмиссию» |

Публичная карточка региона `GET /characters/economy/regions/{id}/card` получила `has_mint` в обеих формах (регион —
действующая столица и двор работает).


## NPC caravans (FEAT-192)

Этап 5б экономики: караваны НПС возят товары из регионов с излишком (запас выше нормы) в регионы с нехваткой и тем
выравнивают запасы и цены. Модули: чистый `app/econ_caravan.py` (маршрут, подбор, цена/пошлина, пересчёт при
отправке), БД — `app/economy_caravan_crud.py`, проход тика — `econ_tick._caravan_pass`, роутер — `app/economy_api.py`.

### Правила

- **Маршруты:** внутри страны — между любыми участвующими регионами всегда, без пошлины, в пути
  `caravan_travel_domestic` пересчётов (1); между странами — только если пара стран разрешена в `econ_trade_pairs`
  (по умолчанию запрещено), в пути `caravan_travel_foreign` (2), пошлина `duty_pct` пары. Граф соседства не нужен,
  только `Regions.country_id`.
- **Подбор (3.5, детерминирован):** группы — сначала продовольствие, затем по коду; продавец отдаёт не больше
  `caravan_surplus_share` (25 %) излишка над нормой и всегда остаётся не ниже нормы; покупатель получает не больше, чем
  нужно до нормы, **с учётом уже едущего** (`inbound`); покупатели — самые нуждающиеся первыми
  (`(stock + inbound) / norm`), продавцы — ближние и дешёвые первыми (`travel_runs`, цена, id). Сигнал —
  `stock / norm_stock` (ценовые модификаторы событий отправку не вызывают). `norm_stock = 0` → группа пропускается.
  Не больше `caravan_max_per_run` отправок за пересчёт, сделки дешевле `caravan_min_value` не отправляются.
- **Цена:** `unit_price = base_price × price_mult продавца` (4 знака), `value = floor(units × unit_price)`,
  `duty = floor(value × duty_pct / 100)` — платит покупатель **сверху**, продавец получает полный `value`.
- **Кто платит:** кошелёк жителей покупателя — до `caravan_purse_share` (25 %) кошелька за пересчёт на все группы;
  **продовольствие** доплачивает казна региона-покупателя — до `caravan_treasury_food_share` (50 %) её положительного
  остатка. Не хватает денег → объём уменьшается до оплачиваемого.
- **«Набег» / «Бунт»** (эффект `merchants_halt` активного события) — регион не **вывозит**; ввозить может; караваны в
  пути едут дальше.
- Руда, привезённая в столицу, чеканится двором в этом же прогоне (так задумано).

### Деньги: счёт «Караваны в пути» (3.4)

Новый одиночный счёт `caravan_escrow` («Караваны в пути»): не уходит в минус, не источник денег, не облагается.

| op_type | Ноги | Ключ |
|---|---|---|
| `caravan_dispatch` | `population_purse(покупатель) → caravan_escrow` + (только еда) `region_treasury(покупатель) → caravan_escrow` | `caravan:c<id>:pay` |
| `caravan_delivery` | `caravan_escrow → population_purse(продавец)` = value; `caravan_escrow → country_treasury(страна покупателя)` = duty | `caravan:c<id>:done` |
| `caravan_cancel` | `caravan_escrow → кошелёк / казна покупателя` = ровно то, что было заплачено | `caravan:c<id>:back` |

Все три — в `OP_TYPES` и `CARAVAN_OP_TYPES` (не в `SOURCE_OP_TYPES`, без комментария), проводятся с
`apply_tax=False` (налог страны на них не начисляется — переводы с/на `caravan_escrow` под правило налога не попадают).
Получатель удалён: кошелёк / казна удалённого региона → казна его страны (`from_country_id` / `to_country_id` строки),
удалённая страна → Казна Скитальцев. **Подинвариант** (сводка): баланс `caravan_escrow` = Σ `paid_purse +
paid_treasury` караванов `in_transit`; `totals.caravan_escrow`, `invariant.caravan_escrow_expected / _actual`, входит
в `invariant.ok`. Счёт нельзя корректировать (`ADJUST_FORBIDDEN_KINDS`).

### Таблицы (миграция `035_econ_caravans`, без FK, без ENUM)

- `econ_trade_pairs` — разрешение торговли пары стран, симметричное: PK `(country_a, country_b)`, `country_a <
  country_b` (нормализует приложение), `is_enabled` (0), `duty_pct` DECIMAL(5,2) (10.00), `updated_at`, `updated_by`.
  Нет строки = торговля запрещена.
- `econ_caravans` — караван: `dispatch_run_id`, `from/to_region_id`, `from/to_country_id`, `group_code`, `units`
  DECIMAL(16,3), `unit_price` DECIMAL(14,4), `value`, `duty`, `duty_pct`, `paid_purse`, `paid_treasury`,
  `travel_runs`, `runs_left`, `last_run_id`, `status` (`in_transit | delivered | cancelled`), `cancel_reason`
  (`destination_left | destination_deleted`), `goods_returned`, `dispatch_op_id`, `finish_op_id`, `created_at`,
  `finished_at`, `finished_run_id`. UNIQUE `(dispatch_run_id, from_region_id, to_region_id, group_code)` — маркер
  идемпотентности отправки. Строки **хранятся** (история для будущей газеты), `purge_old` их не трогает; индекс
  `finished_at` — на случай будущей чистки.
- Откат: `DROP TABLE econ_caravans, econ_trade_pairs`. Перед откатом с караванами в пути поставить `caravans_enabled =
  0` и дождаться, пока все доедут, иначе их деньги останутся на «Караваны в пути».

Параметры пересчёта (JSON `econ_sim_settings.params`, без миграции, правятся `PUT /admin/economy/sim`):
`caravans_enabled` (1, 0…1; 0 = новых не отправлять, едущие доезжают), `caravan_surplus_share` (0.25, 0…1),
`caravan_purse_share` (0.25, 0…1), `caravan_treasury_food_share` (0.5, 0…1), `caravan_travel_domestic` (1, 1…8),
`caravan_travel_foreign` (2, 1…8), `caravan_min_value` (10, 1…1e6), `caravan_max_per_run` (200, 1…5000).

### Тик (3.2 / 3.7 / 3.8)

Проход `_caravan_pass` — **после квоты, до цикла регионов**, в плановых и ручных прогонах; сначала **прибытия**, потом
**отправки** (шаг регионов уже считает цены и потребление по запасу после караванов).
- **Прибытия:** каждый караван `in_transit` (кроме отправленных / продвинутых этим же прогоном) — своя транзакция.
  `runs_left > 1` → только `runs_left −= 1`, `last_run_id = run` (блокируется только строка каравана). Иначе —
  завершение: блокировки `econ_regions` обоих концов по возрастанию → их `econ_region_goods` → строка каравана; если
  какой-то из регионов уже прошёл этот прогон (возобновлённый прогон) → `runs_left = 0`, завершится в следующем.
  Назначение участвует (есть `Regions`, шаблон и население, строка товара) → **доставка**: `stock += units`,
  `caravan_delivery`. Иначе → **отмена**: товар возвращается в регион-отправитель (если у него есть `Regions` и строка
  товара; оба региона исчезли → товар списывается, `goods_returned = 0`, WARNING в лог), деньги — `caravan_cancel`.
  Запрет пары или «Набег»/«Бунт» едущий караван не останавливают.
- **Отправки:** снимок (участвующие регионы со страной, ещё не прошедшие этот прогон; товары; кошельки и казны;
  `inbound`; разрешённые пары; `merchants_halt` из `active_map` прохода событий) → `plan_caravans` → на каждый план
  своя транзакция: `econ_regions` обоих по возрастанию (оба участвуют и ещё не прошли прогон) → строка товара продавца
  → перепроверка маршрута (пошлина берётся текущая) → счета покупателя и `caravan_escrow` блокируются по возрастанию id
  → `clamp_dispatch` (не больше плана, продавец не ниже нормы, кошелёк/казна не больше плана и остатка) → INSERT
  `econ_caravans` (UNIQUE → «уже отправлен») → `stock −= units` → `caravan_dispatch`.
- Сбой одного каравана откатывает только его; в `econ_tick_runs.error` — `караваны — ошибка: <число>`. Сбой снимка →
  в этом прогоне отправок нет (прибытия идут). `RunSummary`: `caravans_dispatched, caravans_delivered,
  caravans_cancelled, caravans_failed, caravan_value`.

### Порядок блокировок (3.9, заменяет FEAT-191 3.12)

`econ_regions (asc region_id) → econ_region_goods (asc region_id, group_code) → econ_region_events (asc id) →
econ_caravans (asc id) → econ_mint_seasons → npc_shop_items (asc id) → econ_banks (asc region_id) → bank_deposits
(asc id) → bank_loans (asc id) → character_inventory (asc id) → characters (asc id) → econ_accounts (asc id)`.
Отправка: `econ_regions ×2 → econ_region_goods(продавец) → [INSERT econ_caravans] → econ_accounts`; завершение:
`econ_regions ×≤2 → econ_region_goods ×≤2 → econ_caravans → econ_accounts`; продвижение — только `econ_caravans`.
Это первая транзакция, блокирующая **два** региона, — только по возрастанию id. `econ_trade_pairs` не блокируется.

### Админ-API (3.11; префикс `/characters/admin/economy`)

| Метод и путь | Права | Описание |
|---|---|---|
| `GET /caravans/overview` | `economy:read` | `CaravanOverviewOut`: 8 параметров, `escrow {balance, expected, ok}`, `in_transit {count, value, duty}`, `last_run {run_id, dispatched, delivered, cancelled}` (последний завершённый прогон, null — прогонов нет), `countries [{country_id, name, participating_regions}]` (по имени), `pairs` — все неупорядоченные пары стран (`a < b`), нет строки → `is_enabled=false, duty_pct=10.0` |
| `PUT /caravans/pairs` | `economy:settings` | `TradePairIn {country_a ≥1, country_b ≥1, is_enabled, duty_pct 0…100}` → `TradePairOut`; пара нормализуется, `duty_pct` округляется до 2 знаков; 400 «Страна не может торговать сама с собой», 404 «Страна не найдена», 422 — границы. Действует на **новые** отправки (едущие хранят свою пошлину) |
| `GET /caravans?status=in_transit\|delivered\|cancelled\|all&region_id=&group_code=&limit=50&offset=0` | `economy:read` | `CaravanListOut {total, items}` новые сначала; `region_id` — отправитель **или** получатель; неизвестная группа → 400 «Неизвестная группа товаров»; `limit 1…200`; имена регионов / стран — LEFT JOIN (удалён → null) |

`GET /admin/economy/summary` — новые поля `totals.caravan_escrow`, `invariant.caravan_escrow_expected / _actual`.

### Карточка региона (3.12)

`GET /characters/economy/regions/{id}/card` — поле `caravans {incoming: [...], outgoing: [...]}` в обеих формах
(скрытая — пустые списки). Строка: `group_code, group_name, region_id, region_name, country_name (только чужая
страна), foreign, in_transit`. Источник — караваны региона в пути или доставленные за последние 24 ч
(`CARD_RECENT_HOURS`), без отменённых; одна строка на (группа, другой регион), «в пути» важнее; сначала в пути, затем
по порядку групп; не больше 6 (`CARD_MAX_LINES`) в списке; другой регион удалён → строка выпадает. **Без количеств,
цен и денег.**

**FEAT-199:** обе формы карточки (и скрытая) несут `suspicion: {code, label} | null` — подозрение края только текстом
(см. «Shadow» → «Подозрение края»).

## Guild orders (FEAT-193)

Этап 5в экономики: регион с нехваткой группы товаров выставляет заказ в «Гильдии торговцев»; игрок приносит любые
предметы этой группы к НПС с ролью `guild` в этом регионе и сразу получает марки из кошелька жителей (за еду —
доплата из казны) и немного опыта. Новых денег заказы не создают. Модули: чистый `app/econ_guild.py` (план заказов,
цена, приём, опыт), БД — `app/economy_guild_crud.py`, шаг тика — `econ_tick._process_region` (SAVEPOINT в конце) +
`econ_tick._guild_sweep`, роутер — `app/economy_api.py`.

### Пересчёт заказов (3.2 / 3.3)
- Внутри транзакции региона: открытые строки `econ_guild_orders` региона блокируются сразу после строк событий;
  **в самом конце шага** (после торговцев, перед строкой истории) SAVEPOINT считает бюджет и заказы по **итоговому**
  запасу, норме, `price_mult` и караванам в пути к региону (`econ_caravans in_transit`, вычитаются — решение 6).
- Бюджет на пересчёт (на строке `econ_regions`, не копится): `guild_budget = floor(max(0, кошелёк) ×
  guild_purse_share)`, `guild_food_budget = floor(max(0, казна) × guild_treasury_food_share)`.
- Заказ открыт ⇔ `guild_enabled = 1`, норма > 0, `запас + в пути < норма × guild_open_threshold_pct %`, объём
  `floor3(норма − запас − в пути)` (до **полной** нормы) × базовая цена × `price_mult` ≥ `guild_min_order_value` и
  есть бюджет (для еды — бюджет + еда-бюджет). Каждый пересчёт: открытая строка обновляется (`units_total =
  units_left` = новый объём, снимок `price_mult` / `markup_pct`, счётчики сданного копятся), новая — INSERT, лишняя —
  `closed` (`no_shortage | no_money | disabled`). Выполненная (`filled`) не переоткрывается — при сохранении нехватки
  открывается **новая** строка (история хранится).
- Сбой шага гильдии откатывает только SAVEPOINT (заказы и бюджет — прежние), регион всё равно проходит;
  `econ_tick_runs.error` — `гильдия — ошибка в регионах: <id>`. Повтор торговцев другим исполнителем
  (`DuplicateOperation`) пропускает и шаг гильдии. `RunSummary`: `guild_opened, guild_refreshed, guild_closed,
  guild_failures, guild_failed_region_ids, guild_sweep_failed`.
- **Уборка** `_guild_sweep` (после цикла регионов, до чеканки; одна короткая транзакция): регионы, вышедшие из
  экономики, — бюджеты в 0, их открытые заказы — `closed / region_left`; строки `econ_guild_xp_days` старше 7 дней
  удаляются. Ошибка — `гильдия — ошибка закрытия заказов`.
- Нет миграции 036 → шаг и уборка пропускаются.

### Цена за штуку (3.5, правка PM)
`offer = floor(item_base × price_mult(снимок заказа) × (1 + markup_pct(снимок)/100))`; если предмет продаёт какой-то
торговец региона — `offer = min(offer, floor(самая дешёвая цена продажи × 0,5))` (`econ_core.ask_discount_floor`);
`unit_price = max(лучшая цена скупки торговцами региона, offer)`; `≤ 0` → отказ. `item_base` — `items.price`, при 0 —
базовая цена группы. «Торговцы региона» — НПС с активными строками `npc_shop_items`, не мёртвые, чьё место
резолвится в регион (живые **и** legacy, например в подземелье региона, с множителем 1). Строка продажи — как в окне
магазина (`origin='player'` — только пока есть на складе, admin — и при 0). Формулы — общие `econ_core.shop_row_prices
/ shop_row_bid / merchant_buys_groups / effective_shop_stock` (те же, что у магазина locations-service). Чтение без
блокировок.

### Игрок у «Гильдии торговцев» (3.6 / 3.6a)
Роль НПС `guild`. Проверки — как у банкира / монетчика: JWT + свой персонаж игрока (403) → НПС есть / роль / жив
(404 / 409) → блокировка активности (POST, 409) → та же локация (400) → гейт FEAT-145 (POST, fail-closed 403/503) →
регион участвует и `guild_enabled = 1` (POST 409 «Гильдия не принимает заказы: …»; окно отвечает `working=false`).
Не принимаются: без группы / вне рынка (свиток, рецепт, легендарное+, админ-override) 400; квестовые
(`quest_objectives collect|deliver`) 400; нет открытого заказа группы 409; цена ≤ 0 400. Только обычные стопки.

Сдача — одна транзакция (роутер коммитит): `econ_regions` FOR UPDATE → повтор `guild:{character}:{request_id}` (409
«Операция уже выполнена») → правила → `econ_region_goods(группа)` → открытая строка заказа по `open_key` → цена →
строка дня (`econ_guild_xp_days`) FOR UPDATE — FEAT-226: до приёма, в ней счётчик марок → дневной лимит выплат (ниже) →
деньги (`min(бюджет, баланс)`, без блокировки счетов) → `accept`: целые штуки, пока заказу что-то нужно (последняя
может перекрыть), не больше денег и не больше остатка дневного лимита; 0 → 409 «У жителей сейчас нет денег…» → списание
из `character_inventory` (проверка «не хватает» — по запрошенному числу) → `stock += штуки × units_per_item`, заказ
уменьшается (0 → `filled`), бюджеты уменьшаются → проводка `guild_order` (последний денежный шаг; `InsufficientFunds`
→ 409 «Деньги жителей изменились…») → `character_attributes.passive_experience += опыт` (FEAT-241: и `active_experience += опыт`) → COMMIT → проверка уровня.
Частичный приём — 200 с `partial=true` и причиной. Опыт: `floor(марки × 0,1)` (0,05 — если предмет продаёт торговец
региона), дневной лимит `guild_xp_daily_cap` базового опыта на персонажа за UTC-сутки (`econ_guild_xp_days`), книга
опыта квестов (`XP_SOURCE_QUEST`) умножает после лимита; множитель берётся по HTTP **до** транзакции (fail-open 1.0).
Нет строки `character_attributes` → опыт 0, сдача проходит. Всё — в одной транзакции с проводкой (повтор / сбой
откатывает и опыт).

**Дневной лимит выплат (FEAT-226).** Персонаж получает от заказов гильдии не больше `guild_marks_daily_cap` марок за
игровые сутки (UTC-день = с 03:00 МСК, как ежедневные задания; по умолчанию 40, 0 = без лимита). Счётчик —
`econ_guild_xp_days.marks` (та же строка дня, что и опыт, блокируется до приёма → две параллельные сдачи одного
персонажа не потратят один остаток дважды; растёт и при лимите 0). Приём ограничен `floor(остаток / цена штуки)` целыми
штуками — гильдия не платит за штуку частично, остальное остаётся в сумке: частичный приём — 200 с причиной «дневной
лимит выплат гильдии (N марок) исчерпан до 03:00 МСК»; остаток 0 → 409 «Гильдия сегодня больше не платит вам:
дневной лимит N исчерпан. Новые сутки — в 03:00 МСК.»; остаток меньше цены одной штуки → 409 «Гильдия сегодня может
заплатить вам ещё только N — этого не хватит даже на 1 шт. (цена M)…». Окно гильдии отдаёт
`payout {daily_cap, used_today, left_today|null}`, а `offers[].max_accept` учитывает остаток. Изменение параметра
действует сразу (в т.ч. в текущих сутках).

Кросс-владение: character-service пишет `character_inventory` (inventory-service) и
`character_attributes.passive_experience` (character-attributes-service) напрямую SQL — прецеденты чеканки и
`add_rewards_to_character`.

### Книга счетов
| Тип | Ноги | Ключ |
|---|---|---|
| `guild_order` | `population_purse(R) → character` + (только еда) `region_treasury(R) → character`, `LEG_MAIN`, `apply_tax=False` | `guild:{character_id}:{request_id}` |

`econ_core.GUILD_OP_TYPES` ⊂ `OP_TYPES`, не источник, без комментария. Метаданные: `order_id, npc_id, item_id,
item_name, group, quantity, requested, unit_price, units, price_mult, markup_pct, best_bid, cheapest_ask, paid_purse,
paid_treasury, xp_base, xp, xp_rate, xp_multiplier, marks_daily_cap, marks_used_before` (два последних — FEAT-226).
battle-pass считает её «заработанным золотом».

### Таблицы (миграция `036_econ_guild_orders`, без FK, без ENUM, перезапускаемая)
- `econ_guild_orders` — одно «открытие» заказа: `region_id, group_code, open_key` (`r<регион>:<группа>` пока
  открыт, иначе NULL; UNIQUE → не больше одного открытого заказа на пару), `status open|filled|closed`,
  `close_reason filled|no_shortage|no_money|disabled|region_left`, `units_total / units_left / units_filled`,
  `price_mult, markup_pct` (снимок), `pieces, paid_total, paid_treasury, hand_ins`, `opened/last/closed_run_id`,
  `opened_at, updated_at, closed_at`.
- `econ_guild_xp_days (character_id, day)` PK, `xp` — базовый опыт гильдии за UTC-день; `marks` INT NOT NULL DEFAULT 0
  — марки, выплаченные заказами гильдии за этот день (FEAT-226, миграция `057_guild_marks_daily_cap`; она же
  дописывает `guild_marks_daily_cap: 40` в `econ_sim_settings.params`, если ключа нет; откат — удалить колонку и ключ).
- `econ_regions.guild_budget`, `guild_food_budget` BIGINT NOT NULL DEFAULT 0.
- Откат: удалить две колонки и обе таблицы (проводки и выданный опыт остаются).

### Параметры (`econ_sim_settings.params`, `PUT /admin/economy/sim`, право `economy:settings`)
`guild_enabled` (1, 0…1), `guild_markup_pct` (20, 0…200), `guild_open_threshold_pct` (80, 1…100),
`guild_min_order_value` (50, 1…1e6), `guild_purse_share` (0.25, 0…1), `guild_treasury_food_share` (0.25, 0…1),
`guild_xp_per_mark` (0.1, 0…10; на проде с FEAT-226 — 0.8), `guild_xp_per_mark_merchant_items` (0.05, 0…10; на проде — 0.4), `guild_xp_daily_cap` (200, 0…1e6;
0 = без опыта), `guild_marks_daily_cap` (FEAT-226: 40, 0…1e6, целое; 0 = без лимита). Наценка и множитель цены берутся из снимка заказа — изменение наценки действует со следующего пересчёта.

### Порядок блокировок (3.7, заменяет FEAT-192 3.9)
`econ_regions (asc region_id) → econ_region_goods (asc region_id, group_code) → econ_region_events (asc id) →
econ_caravans (asc id) → econ_guild_orders (asc id) → econ_guild_xp_days → econ_mint_seasons → npc_shop_items (asc id)
→ econ_banks (asc region_id) → bank_deposits (asc id) → bank_loans (asc id) → character_inventory (asc id) → characters
(asc id) → econ_accounts (asc id) → character_attributes`. Шаг региона: `… → события → заказы → npc_shop_items →
characters → econ_accounts` (бюджет — на уже заблокированной строке региона). Сдача: `econ_regions →
econ_region_goods(группа) → econ_guild_orders → econ_guild_xp_days → character_inventory → characters → econ_accounts →
character_attributes`; `npc_shop_items` / `characters` торговцев читаются без блокировок. INSERT заказов — только под
блокировкой `econ_regions` региона; строка дня опыта создаётся в отдельной короткой транзакции.

### API (префикс `/characters`)
| Метод и путь | Доступ | Описание |
|---|---|---|
| `GET /economy/guild/npc/{npc_id}?character_id=` | JWT, свой персонаж | `GuildView {npc_id, npc_name, region_id (null — нет региона), region_name, working, closed_reason, markup_pct, orders[{order_id, group_code, group_name, is_food, units_total, units_left, filled_pct, payable}], offers[{item_id, name, image, group_code, order_id, have, unit_price, units_per_item, max_accept, capped_by_merchants, xp_rate}], refused[{item_id, name, image, group_code, have, reason}], xp{per_mark, per_mark_merchant_items, daily_cap, left_today, multiplier}, wallet}`; без чисел бюджета |
| `POST /economy/guild/npc/{npc_id}/hand-in` | JWT + гейт | `GuildHandInIn {character_id ≥1, item_id ≥1, quantity 1…10000, request_id [A-Za-z0-9-]{8,64}}` → `GuildActionOut {message, operation_id, quantity, requested, partial, unit_price, total, xp, xp_capped, wallet, view}`; `message` уже содержит «и N опыта» |
| `GET /admin/economy/guild?status=open/filled/closed/all&region_id=&group_code=&limit=50&offset=0` | `economy:read` | `GuildAdminOut {params (9), totals {open, units_left_value, paid_last_7d, hand_ins_last_7d, xp_last_7d}, regions [{region_id, region_name, guild_budget, guild_food_budget, open_orders, masters [{npc_id, name, npc_status, location_name}]}], total, items [...]}`; `status=closed` — закрытые **и** выполненные; неизвестная группа → 400; `limit 1…200` |
| `GET /economy/regions/{id}/card` | публично | новое поле `guild_wants [{group_code, group_name}]` (обе формы; только при живом НПС гильдии в регионе, открытый заказ с остатком и бюджетом; до 12; без чисел) |

## Social classes and the wealth norm (FEAT-194)

У каждого участвующего региона — доли трёх классов жителей: бедные / зажиточные / богатые (сумма 1). Состав влияет на
спрос, налог, стабильность и покупательную способность, задаёт **норму богатства** (нормальные деньги жителей) и
медленно дрейфует сам. Деньги не сжигаются: излишок сверх нормы остывает налогом с накоплений в казну. Модули: чистый
`app/econ_classes.py` (формулы), класс-путь в `econ_sim.simulate_region`, тик — `econ_tick`, API — `economy_sim_crud`.

### Нормировка и выключатель
- Регион «с классами» ⇔ `classes_enabled = 1` **и** три колонки долей не NULL. Иначе вся математика — прежняя,
  инструкция в инструкцию (`wealth_norm` = `starting_purse` = `purse_start_days` дней нужд по базовым ценам).
- Все классовые множители нормированы на **долю шаблона по умолчанию** (`econ_region_templates.class_*`): регион с
  долями шаблона считает множитель ровно 1.0 → выкатка не двигает спрос, нормы, цены и подоходный налог. Правка долей
  шаблона перебалансирует все его регионы; правка долей одного региона двигает только его спрос.

### Формулы (раздел 3 фичи)
- **Спрос** (3.3): у группы товаров веса на душу `class_demand_poor/_middling/_rich`; `w_kg = s_k c_kg / Σ base_j c_jg`,
  `F_g = Σ s_k c_kg / Σ base_j c_jg` (ровно 1.0 на шаблонной смеси; нулевой знаменатель → 1). Спрос группы, норма
  запаса (часть домохозяйств) — ×`F_g`; часть класса `D_kg = D_g × w_kg / F_g`.
- **Норма богатства** (3.4): `Σ_k class_norm_days_k × (нужды класса k в день по базовым ценам)`; по умолчанию 3 / 7 / 21
  дня → столица ≈ 10 дней всех нужд, сельская округа ≈ 6. Пишется в `econ_regions.wealth_norm` каждым пересчётом,
  «Заполнить» и «Применить шаблон»; цель кошелька в «Заполнить» = норма.
- **Покупательная способность** (3.5): кошелёк делится между классами ∝ их частям нормы; `afford_k = деньги_k /
  (стоимость_k × afford_days)`; запас группы раздаётся богатые → зажиточные → бедные, поэтому дороговизна и нехватка бьют
  по бедным первыми. Голод по классам: потреблено / (норма еды × вес класса). Потребление денег не двигает (как раньше).
- **Налоги** (3.6): подоходный ×`Σ s_k t_k / Σ base_k t_k` (веса 0.3 / 1.0 / 2.0); **налог с накоплений** `floor(
  wealth_tax_rate × max(0, кошелёк после подоходного − норма))` (0.02 за пересчёт). Оба идут **одной ногой** `purse →
  region` операции `region_tick` (книга сама добавляет 10 % стране с суммы); новой операции и ключа нет, в metadata —
  `wealth_tax`. `treasury_target` и зарплаты считаются только от подоходного налога — налог с накоплений возвращается
  в кошелёк медленным выпуском излишка казны (`treasury_release_ticks`), а не в тот же пересчёт.
  `econ_regions.last_tax` — подоходный, `last_wealth_tax` — с накоплений.
- **Стабильность** (3.7): минус `class_stab_poor_w × max(0, бедные − порог)`, `class_stab_poor_hunger_w × бедные ×
  голод бедных`, `class_stab_rich_tax_w × богатые × max(0, ставка − class_stab_rich_free_tax)`; на шаблонных долях = 0.
- **Мобильность** (3.8): сигнал `mob_w_prosperity·(достаток−50)/50 + mob_w_money·clamp(r−1) +
  mob_w_stability·clamp((стаб−50)/50) − mob_w_hunger·clamp(голод/0.15)` (r = кошелёк / норма), мёртвая зона
  `mob_dead_zone`; вверх `mob_rate_up` (бедные → зажиточные, зажиточные → богатые ×`mob_rich_factor`), вниз
  `mob_rate_down`. Доли не выталкиваются за `class_share_min / class_share_max`; хранение — бедные / богатые с 6 знаками,
  зажиточные = 1 − бедные − богатые (сумма ровно 1). Сдвиг пересчёта (события + мобильность) — `class_dpoor / class_drich`.
- **Квота сезона** (3.9): нехватка региона `max(0, wealth_norm + treasury_target − кошелёк − казна)` (сохранённые
  колонки + текущие балансы, без блокировок). Квота делится только между регионами с нехваткой ∝ нехватке
  (`econ_mint.split_by_deficit`, наибольший остаток, каждому ≤ его нехватки), выдаётся `min(сумма, Σ нехваток)`, остаток
  не выдаётся. Никого ниже нормы → ничего не проводится, следующий пересчёт сезона проверяет снова (ключ
  `season_quota:p<период>` — единственный маркер). В metadata — `requested`, `deficits`.
- **Гранты страны** (3.10): `grant_deficit_share` (0.25) пула — регионам с нехваткой ∝ нехватке (не больше нехватки),
  остальное — по населению; никого ниже нормы → весь пул по населению.

### Событие `class_shift` (3.15)
Разовый эффект `{"type": "class_shift", "delta": d}`, d ∈ [−0.3, 0.3]: d > 0 — доля d бедных в зажиточные и
d × `mob_rich_factor` зажиточных в богатые; d < 0 — вниз. Применяется вместе с другими разовыми эффектами (один раз,
`applied_at`), только если у региона есть классы; `outcome.class_shift = {before: [p, m, r], after: [p, m, r]}`.
Миграция 037 дописала его в Бунт −0.03, Набег −0.02, Чума −0.02, Богатая жила +0.02, Ярмарка +0.01 и добавила плохое
событие «Разорение» (`ruin`: −0.06, доход казны ×0.85, достаток −1, стабильность −0.5, 5–10 дней, любой шаблон).

### Таблицы (миграция `037_econ_social_classes`, без FK, без ENUM, перезапускаемая)
- `econ_region_templates.class_poor / class_middling / class_rich` DECIMAL(6,4) (по умолчанию 0.45 / 0.45 / 0.10;
  сид: столица 35/45/20, порт 45/42/13, шахтёрский 55/37/8, аграрный 55/38/7, лесной 50/42/8, магический 30/50/20,
  крепость 45/48/7, сельская округа 60/35/5).
- `econ_regions.class_poor / class_middling / class_rich` DECIMAL(9,6) NULL (NULL = нет классов; заполнены из шаблона),
  `class_dpoor / class_drich` DECIMAL(9,6), `wealth_norm`, `last_wealth_tax` BIGINT.
- `econ_region_history.class_* / wealth_norm / wealth_tax` (NULL у старых строк).
- `econ_goods_groups.class_demand_poor / _middling / _rich` DECIMAL(6,3) (сид — таблица 3.3: еда 1/1/1.2 … украшения
  0.05/0.6/6).
- Откат: удалить колонки, убрать `class_shift` из эффектов шаблонов, удалить `ruin` (или выключить, если есть экземпляры).

### Параметры (`PUT /admin/economy/sim`, право `economy:settings`; без сид-миграции)
`classes_enabled` (1, 0…1), `class_norm_days_poor/_middling/_rich` (3 / 7 / 21, 0…365), `wealth_tax_rate` (0.02,
0…0.2), `class_tax_w_poor/_middling/_rich` (0.3 / 1 / 2, 0…5), `class_stab_poor_threshold` (0.6, 0…1),
`class_stab_poor_w` (40, 0…500), `class_stab_poor_hunger_w` (50, 0…500), `class_stab_rich_free_tax` (0.12, 0…1),
`class_stab_rich_tax_w` (100, 0…2000), `mob_rate_up` (0.001, 0…0.05), `mob_rate_down` (0.0015, 0…0.05),
`mob_rich_factor` (0.5, 0…1), `mob_dead_zone` (0.1, 0…0.9), `mob_w_prosperity / _money / _stability / _hunger`
(0.4 / 0.4 / 0.2 / 1, 0…5), `class_share_min` (0.02, 0…0.3) < `class_share_max` (0.9, 0.4…1) — иначе 400 «Нижняя
граница доли класса должна быть меньше верхней», `grant_deficit_share` (0.25, 0…1).

### API (префикс `/characters`)
| Метод и путь | Изменение |
|---|---|
| `GET /admin/economy/regions` | элемент + `class_poor, class_middling, class_rich` (float \| null), `class_base {poor, middling, rich} \| null` (доли шаблона), `class_dpoor, class_drich` (сдвиг последнего пересчёта), `wealth_norm`, `last_wealth_tax`, `money_vs_norm` (кошелёк / норма \| null) |
| `GET /admin/economy/regions/{id}` | + `classes`: `null` или `{classes: {poor\|middling\|rich: {share, base_share, norm_days, norm_per_resident, money_per_resident, needs_per_resident_day, afford}}, wealth_norm, money_norm, deficit, r}` (на одного жителя симуляции, нужды — по текущим ценам) |
| `PUT /admin/economy/regions/{id}` | необязательные `class_poor, class_middling, class_rich` (0…1, иначе 422): все три или ни одной (400 «Укажите все три доли»), сумма 1 ± 0.001 (400 «Сумма долей должна быть 100 %»); хранятся бедные / богатые с 6 знаками, зажиточные = остаток. Не переданы — сохраняются; строка без долей с шаблоном получает доли шаблона |
| `POST /admin/economy/regions/{id}/apply-template` | ещё сбрасывает доли к шаблону, обнуляет сдвиг, пересчитывает `wealth_norm` |
| `POST /admin/economy/regions/fill` | тело + `reset_classes` (bool, false); ответ + `classes_reset [region_id]` (сброшены к шаблону или получили доли впервые); цель кошелька = норма богатства |
| `GET /admin/economy/regions/{id}/history` | строки + `class_poor, class_middling, class_rich, wealth_norm, wealth_tax` (null у старых) |
| `GET/PUT /admin/economy/templates[/{code}]` | + `class_poor, class_middling, class_rich` (PUT: необязательны, все три или ни одной, хранятся с 4 знаками) |
| `GET/PUT /admin/economy/goods-groups[/{code}]` | + `class_demand_poor, class_demand_middling, class_demand_rich` (PUT: необязательны, 0…20, None — сохраняются) |
| `GET /economy/regions/{id}/card` | при классах (включены и доли есть): `classes {state: poor\|modest\|wealthy\|rich, label: «Скромный край, много бедняков», bar {poor, middling, rich: few\|some\|many}}`; `phrases[0]` = `classes.label`; `prosperity.label` — без прилагательного («Город процветает» / «живёт в достатке» / «живёт скромно» / «в упадке»), в фразы добавляется только «процветает» / «в упадке». Без классов карточка прежняя; чисел нет |

Пороги карточки: индекс = зажиточные × 0.5 + богатые; < 0.25 бедный, < 0.32 скромный, < 0.40 зажиточный, иначе
богатый. Хвост «, много бедняков» при бедных ≥ 0.5 (если не «бедный»), иначе «, много богачей» при богатых ≥ 0.18 (если
не «богатый»). Полоска: бедные / зажиточные few < 0.30 ≤ some < 0.50 ≤ many, богатые few < 0.08 ≤ some < 0.18 ≤ many.

## Region reputation (FEAT-197, этап 1)

Отношение жителей **региона** к персонажу игрока: число в диапазоне настроек (по умолчанию −1000…+1000), которое
игрок видит только как **ступень и полоску** (без чисел). Владелец всех таблиц и единственный писатель —
character-service (`reputation_crud.apply_reputation`); locations-service только читает таблицы SQL-ом
(`reputation_read.py`) и пишет через internal-эндпоинт. У NPC и мобов репутации нет.

Модули: `reputation_core.py` (чистая математика: ступень, ленивое забывание, отголосок, прогресс, вес убийства,
валидация; **байтовая копия** в locations-service, группа в `scripts/check_econ_copies.sh`), `reputation_crud.py`,
`reputation_api.py`, `reputation_decay.py`, `reputation_notify.py`. Цены — в `econ_core.py` (см. locations-service).

### Таблицы (миграция `038_reputation`, без FK на `Regions`, без ENUM, перезапускаемая)
- `character_reputation` — `(character_id, region_id)` UNIQUE `uq_char_rep`, `value` INT (материализованное,
  зажатое значение), `decay_at` DATETIME NULL (якорь забывания; NULL при `value ≥ 0`), `updated_at`; индекс
  `ix_char_rep_decay`. FK `characters` ON DELETE CASCADE. **Нет строки = 0 = «Скиталец».**
- `reputation_log` — журнал: `action` (код действия или `decay`), `event_key` VARCHAR(191), `is_echo`,
  `origin_region_id` (у отголоска), `requested_delta`, `applied_delta` (после зажима), `value_after`,
  `tier_before/after` (коды), `reason` (только для staff), `actor_user_id` (NULL = система), `created_at`.
  **`UNIQUE (event_key, region_id)`** — гарантия идемпотентности; индексы `(character_id, created_at)` и
  `(character_id, region_id, action, created_at)` (дневной лимит). FK `characters` CASCADE.
- `reputation_settings` — одна строка `id=1`: `min_value` −1000, `max_value` 1000, `echo_pct` 20, `decay_per_day`
  **10** (решение A2), `decay_last_run_at` (троттлинг прохода), `updated_at`.
- `reputation_tiers` — ровно 8 строк с **фиксированными кодами** (имя, порог, цены редактируются; добавлять и
  удалять нельзя): `code` PK, `sort_order` UNIQUE, `name`, `min_value` (нижняя граница включительно; NULL только у
  нижней), `price_pct` (+ скидка / − наценка на покупку, −100…50), `sell_pct` (срез скупки, −100…0), `trade_refused`.

  | code | name | min_value | price_pct | sell_pct | trade_refused |
  |---|---|---|---|---|---|
  | outlaw | Вне закона | NULL (≤ −600) | 0 | 0 | 1 |
  | outcast | Изгой | −599 | −25 | −25 | 0 |
  | watched | На заметке | −299 | −10 | −10 | 0 |
  | wanderer | Скиталец | −99 | 0 | 0 | 0 |
  | familiar | Знакомое лицо | 100 | 0 | 0 | 0 |
  | trusted | Свой человек | 300 | 5 | 0 | 0 |
  | defender | Заступник | 600 | 10 | 0 | 0 |
  | legend | Легенда края | 900 | 15 | 0 | 0 |
- `reputation_actions` — `code` PK (`^[a-z][a-z0-9_]{2,39}$`), `name` (русский, виден игроку в журнале), `points`,
  `daily_cap` (NULL = нет), `is_builtin`, `has_source`, `sort_order`. Встроенные (сид): `quest_complete` +10,
  `guild_delivery` +2 (лимит 20/сутки/регион), `npc_kill` 0 (очки из весов ролей), `region_event_help` +5,
  `caravan_attack` −100, `crime` −50, `admin_manual` 0. Автоматические источники есть только у первых трёх;
  остальные — для ручных правок и будущих этапов.
- `reputation_npc_role_weights` — `role` PK (`characters.npc_role`, `*` = любая другая / NULL), `points`. Сид: bandit
  +20, mercenary −30, guard −300, ruler / king −1000, мирные роли (merchant, blacksmith, alchemist, bard, sage, priest,
  healer, hunter, wanderer, auctioneer, banker, minter, guild, teleport_master, hero) и `*` — −150.
- Колонки: `characters.reputation_min_tier` VARCHAR(20) (гейт NPC), `characters.reputation_kill_points` INT
  (личный вес убийства NPC, перекрывает роль), `econ_banks.loan_min_reputation_tier`,
  `teleport_links.min_reputation_tier`. Все поля-гейты хранят **код** ступени; NULL = без ограничения.
- Откат: `downgrade()` удаляет ровно 4 колонки и 6 таблиц. Бэкфилла нет.

### Правила (`reputation_core`)
- Ступень значения v — ступень с наибольшим `sort_order`, у которой `min_value ≤ v`. Гейт `min_code` пройден, если
  ранг ступени ≥ ранга `min_code`; неизвестный / пустой код = гейта нет. Текст отказа — **«Нужна репутация: {имя}»**.
- **Забывание** только для отрицательных: эффективное значение `min(0, value + floor(decay_per_day × прошло_секунд /
  86400))` от `decay_at`. Все читатели (гейты, цены, API) считают **эффективное** значение, поэтому результат точен,
  даже если проход планировщика не работал. Материализация сдвигает `decay_at` ровно на `points / per_day` суток
  (дробь не теряется).
- **Отголосок:** изменение в регионе даёт `trunc(delta × echo_pct / 100)` во все **другие регионы той же страны**;
  отголосок не повторяется и не идёт в дневные лимиты.
- `progress` 0…1 — положение внутри полосы ступени (у крайних ступеней открытая граница = `min/max_value` настроек).

### Запись: `reputation_crud.apply_reputation` (sync, транзакция вызывающего, без commit)
`apply_reputation(db, *, character_id, region_id, action, idem_key, delta=None, reason=None, actor_user_id=None,
echo=True, now=None) → ApplyResult {duplicate, skipped, changes[], tier_changes[]}`.
1. Ключ пустой / длиннее 191 → 400 «Слишком длинный ключ события». Персонаж не найден → 404; NPC → `skipped='npc'`.
2. Действие не найдено → 404; `delta` = переданное или `points` действия; 0 → `skipped='zero'`. Регион не найден → 404.
3. Повтор `(event_key, регион-источник)` в журнале → `duplicate=True`, ничего не меняется (UNIQUE — жёсткая
   гарантия: параллельный дубль даёт `IntegrityError`, роутеры отвечают как на дубль).
4. Дневной лимит (только автоматические положительные, `actor_user_id is None`): остаток `daily_cap − Σ applied_delta
   > 0 за UTC-сутки` (без отголосков); дельта урезается, ≤ 0 → `skipped='cap'`.
5. Цели: регион + (при `echo` и ненулевом отголоске) остальные регионы страны. Недостающие строки создаются
   (`INSERT … ON DUPLICATE KEY UPDATE`), затем все блокируются `FOR UPDATE` **по возрастанию `region_id`**.
6. По каждой строке: материализация забывания → `clamp(value + d)` → `decay_at` (now при переходе в минус, NULL при
   ≥ 0) → строка журнала → `TierChange` при смене ступени. Отголосок берёт **запрошенную** дельту источника.

Гейт-хелперы: `gate_failure / require_tier(db, character_id, region_id, min_code)`, `npc_gate_failure /
require_npc_tier(db, character_id, npc_id[, region_id])` (регион — локация NPC), `refused_tier` (ступень с
`trade_refused`), `guild_lock_reason` (гейт NPC, затем «Вне закона»). Ошибка — `ReputationError` (подкласс
`EconomyApiError`, 403).

### Источники
| Источник | Где | Ключ | Регион | Дельта |
|---|---|---|---|---|
| Задание | locations-service `POST /locations/quests/{id}/complete` → `POST /characters/internal/reputation/apply` после коммита | `quest_reward:cq:{character_quest_id}` | локация NPC-квестодателя (иначе персонажа) | `quests.reputation_reward`, NULL → +10 действия |
| Гильдия | `economy_guild_crud.hand_in`, шаг 10b (та же транзакция) | `guild:{character_id}:{request_id}` (= ключ проводки) | регион гильдии | `guild_delivery` +2, лимит 20/сутки/регион; неизвестный регион → только WARNING, сдача проходит |
| Убийство NPC | `PUT /characters/internal/npc-status/{id}` (battle-service) | `npc_kill:{npc_id}:{battle_id}:{killer_id}` | локация NPC в момент смерти | `reputation_kill_points` ?? вес роли ?? `*`; **полный вес каждому игроку** победившей стороны |
| Ручная правка | `POST /characters/admin/reputation/characters/{id}/adjust` | `admin:{user_id}:{request_id}` | тело | `delta` (действие `admin_manual`) или очки `action_code`; отголосок по флагу `echo` (по умолчанию нет) |
| Забывание | проход планировщика | `decay:{character_id}:{region_id}:{iso decay_at}` | строка | материализованные очки, без отголоска |

### Убийство NPC: `PUT /characters/internal/npc-status/{character_id}` (изменён)
`UpdateNpcStatusRequest {status: alive|dead, battle_id?: int, killer_character_ids?: List[int]}` (FEAT-200: без 422 на длинном списке — дубли убираются, берутся первые 200, `schemas.NPC_KILLER_IDS_MAX`) — новые поля
необязательны (обратная совместимость). NPC ищется как `is_npc = 1 AND (npc_role IS NULL OR npc_role != 'mob')`
(раньше NPC с пустой ролью отсекался → 404). `dead` — **условный переход** `UPDATE … SET npc_status='dead' WHERE
npc_status='alive'`; только при реальном переходе и непустых `killer_character_ids` вызывается
`reputation_crud.apply_npc_kill` (та же транзакция): из списка берутся только `is_npc = 0`, сам NPC исключается; нет
региона или вес 0 — ничего. `alive` (воскрешение админом) репутацию не трогает; FEAT-200: воскрешение (и здесь, и через `PUT /characters/admin/npcs/{id}` с `npc_status: dead → alive`) поднимает `current_*` до `max_*` в `character_attributes` (`main._restore_revived_npc`, best effort). Причина в журнале репутации — «Убит NPC «…» (#id)», у стражника — «Повержен стражник «…» (#id)». Ответ: `{ok, status, killed}` —
`killed=false` при повторном отчёте. Уведомления — после коммита. Без `battle_id` ключ строится от отметки времени
(повтор такого вызова защищён только условным переходом).

**FEAT-198:** стражник (`npc_role='guard'`) с `status=dead` **не умирает**, а оглушается (см. «Law» → «Нокаут
стражника»); в той же транзакции после репутации пишется преступление (`law_crud.apply_npc_crimes`). Ответ дополнен
полем `knocked_out_until` (ISO или null); у стражника `status` остаётся `alive`, а `killed` = был ли реальный
переход в нокаут.

**FEAT-199:** оба вызова (`apply_npc_kill` + `apply_npc_crimes`) заменены одним оркестратором
`shadow_crud.npc_kill_consequences` (см. «Shadow» → «Оркестратор преступления»): бросок свидетелей стоит **до**
репутации и розыска; незамеченное / «в маске» убийство откладывается целиком. `apply_npc_crimes` удалён. Контракт
эндпоинта не изменился.

### Забывание: проход планировщика (`reputation_decay.run_pass`)
Вызывается из `econ_scheduler.run_scheduled_once` **до** проверки `is_tick_enabled` (не экономика; ручной запуск
тика его не вызывает). Троттлинг: условный `UPDATE reputation_settings SET decay_last_run_at = now WHERE … IS NULL
OR ≤ now − 3600 с` — несколько процессов и рестарты не запускают проход дважды за час. Строки `value < 0 AND decay_at
IS NOT NULL` пачками по 500 в порядке `(character_id, region_id)`, каждая пачка — своя транзакция; сбой пачки —
откат и переход к следующей. Строка материализуется (с записью `decay` в журнал), только если сменилась ступень,
значение дошло до 0 или накопилось ≥ 50 очков (`DECAY_MIN_POINTS`), — иначе журнал бы засорялся, а читатели всё
равно видят эффективное значение. `decay_per_day = 0` — проход ничего не делает. Уведомления — после коммита каждой
пачки. Смена `decay_per_day` в настройках сначала материализует все убывающие строки по **старой** ставке.

### Уведомления (`reputation_notify.publish_tier_changes`)
Только при смене ступени, только игроку (`characters.user_id`), очередь `general_notifications`, `category:
"progress"`, best-effort (сбой RabbitMQ — WARNING). Тексты без чисел: вверх «Жители края «{регион}» теперь считают
вас: {ступень}», вниз «Жители края «{регион}» стали относиться к вам хуже: теперь вы — {ступень}», забывание «Жители
края «{регион}» понемногу забывают ваши проступки: теперь вы — {ступень}».

### API игрока (префикс `/characters`; JWT + `visibility.require_private_access`: владелец или admin/moderator с `characters:read`)
| Метод и путь | Ответ |
|---|---|
| `GET /{character_id}/reputation[?region_id=]` | `ReputationView {regions [{region_id, region_name, country_id, country_name, tier_code, tier_name, progress 0…1, trade_refused}], tiers [{code, name, sort_order}]}`. Без `region_id` — только регионы со строкой (посещённые), сортировка страна → регион; с `region_id` — ровно один (без строки — «Скиталец»), неизвестный регион 404. У NPC — пустой `regions`. **Чисел нет** |
| `GET /{character_id}/reputation/history?region_id=&page=1&page_size=20` (≤ 50) | `{items [{created_at, region_id, region_name, direction up\|down, action_name, text, tier_after_name, tier_changed}], total}`; строки с `applied_delta = 0` скрыты; `text` — фраза сервера («Жители края «X» стали относиться к вам лучше/хуже», отголосок «До жителей края «X» дошли слухи о вас…», забывание «…понемногу забывают ваши проступки»); причина staff и числа не отдаются |

### Админ-API (префикс `/characters/admin/reputation`, права из миграции user-service `0033`)
| Метод и путь | Право | Описание |
|---|---|---|
| `GET /settings` | `reputation:read` | `{settings {min_value, max_value, echo_pct, decay_per_day}, tiers [{code, name, min_value, price_pct, sell_pct, trade_refused, sort_order}]}` |
| `PUT /settings` | `reputation:settings` | то же тело, ровно 8 ступеней с фиксированными кодами и порядком; 400 с русским текстом: диапазон включает 0, отголосок 0…100, забывание 0…1000/сутки, пороги строго растут внутри диапазона, у нижней порога нет, `price_pct` −100…50, `sell_pct` −100…0, 0 попадает в «Скиталец»; гонка → 409 |
| `GET /actions` | `reputation:read` | список действий |
| `POST /actions` | `reputation:settings` | `{code, name 1…100, points −1000…1000, daily_cap ≥1 \| null, sort_order?}` → 201; занятый код → 409 «Действие с таким кодом уже есть» |
| `PUT /actions/{code}` | `reputation:settings` | `{name, points, daily_cap, sort_order}`; 404 нет действия |
| `DELETE /actions/{code}` | `reputation:settings` | 204; встроенное → 409 «Встроенное действие удалить нельзя» (строки журнала хранят код строкой) |
| `GET` / `PUT /npc-roles` | `reputation:read` / `reputation:settings` | `[{role, points}]`; PUT заменяет весь набор (≤ 200), `*` обязателен (400), повтор роли 400 |
| `GET /characters/{id}` | `reputation:read` | `[{region_id, region_name, country_id, country_name, value (эффективное), tier_code, tier_name, decaying, updated_at}]` |
| `GET /characters/{id}/history?region_id=&page=&page_size=` | `reputation:read` | все строки журнала с дельтами, `event_key`, `is_echo`, регионом-источником, причиной, `actor_username` |
| `POST /characters/{id}/adjust` | `reputation:manage` | `{region_id, delta?: −2000…2000 ≠ 0, action_code?, reason 3…500 (обрезается, обязательна), echo=false, request_id: UUID}` — ровно одно из `delta` / `action_code` (422); цель NPC → 400; действие без очков → 400 → `{changes [{region_id, is_echo, value_before, value_after, tier_before, tier_after}], duplicate}`; повтор `request_id` → `duplicate=true` |

### Internal
`POST /characters/internal/reputation/apply` (`X-Internal-Token`; nginx 403 снаружи) — `{character_id ≥1, region_id ≥1,
action, idempotency_key ≤ 191, delta?: −2000…2000, reason? ≤ 500, echo: bool = true}` → `{applied, duplicate,
skipped: npc|zero|cap|null}`; 404 неизвестные персонаж / регион / действие. Уведомления — после коммита. Вызывающий —
locations-service (завершение задания).

### Гейты в character-service (403 «Нужна репутация: X»; обхода для staff нет)
| Гейт | Поле | Где |
|---|---|---|
| NPC | `characters.reputation_min_tier` | банкир — все POST (`banker_context(write=True)`), окно отдаёт `reputation_lock`; монетчик — POST, окно `reputation_lock`; гильдия — POST (`guild_context(write=True)`), окно `reputation_lock` и `working=false`; телепорт — `GET /characters/npcs/{id}/teleport-options` отдаёт `locked_reason` (уровень NPC) для активного персонажа, сам телепорт отказывает |
| «Вне закона» | `reputation_tiers.trade_refused` | гильдия закрыта: «Гильдия не работает с теми, кто вне закона (репутация: {ступень})» (решение A4) |
| Займ | `econ_banks.loan_min_reputation_tier` | `take_loan` и окно банкира (`loan_refusal`, `max_loan_now = 0`) |
| Связь телепорта | `teleport_links.min_reputation_tier` | `options[].locked_reason` и отказ телепорта; регион — локация NPC-источника |

Поля админки: `NpcCreate/NpcUpdate` и чтение NPC — `reputation_min_tier` (код или null), `reputation_kill_points`
(−1000…1000 или null = вес роли); `PUT /characters/admin/economy/banks/{region_id}` — `loan_min_reputation_tier`
(передано → сохраняется, null очищает, не передано → без изменений; есть в ответе списка банков); связи телепорта —
`min_reputation_tier` в `TeleportLinkCreate` (ставится и обратной связи), `TeleportLinkUpdate` (передано →
сохраняется) и `TeleportLinkRead`. Неизвестный код ступени → 422 «Неизвестная ступень репутации».

## Law: wanted, guards, jail (FEAT-198, этап 2а репутации)

character-service — **единственный владелец** всего состояния закона (розыск, преступления, встречи со стражей,
сроки, настройки, журнал). Остальные сервисы видят закон **только через блокировку активности** (причины `jail` и
`law_encounter`, см. «Блокировка активности»). Модули: `law_core.py` (чистая математика), `law_crud.py` (sync, в
транзакции вызывающего, без commit), `law_flows.py` (потоки, которые коммитят и ходят по HTTP; общие для роутера и
планировщика), `law_api.py` (роутер), `law_pass.py` (проход планировщика), `law_notify.py`, `battle_client.py`.

### Таблицы (миграция `039_law`, revises `038_reputation`; без FK на `Regions`/`Locations`, без ENUM, перезапускаемая)
FK на `characters` везде `ON DELETE CASCADE`, каждая FK-колонка — первая в своём индексе.
- `character_wanted` — `(character_id, region_id)` UNIQUE `uq_char_wanted`, `value` (материализованный розыск,
  0…`max_wanted`), `decay_at` (якорь ленивого спада; NULL при 0), `updated_at`; индекс `ix_char_wanted_region`.
- `law_settings` — одна строка `id=1`: `max_wanted` 1000, `decay_per_day` 50.00 (0 = без спада), `heavy_wanted` 600
  (пол после победы над стражником / удачного побега), `outlaw_min_level` `criminal`, `encounter_timeout_hours` 24,
  `guard_ko_hours` 6, шанс бегства `flee_base/per_point/min/max_pct` 20 / 0.25 / 5 / 85, шанс побега
  `escape_base/per_point/min/max_pct` 5 / 0.15 (FEAT-201: 0.30, см. ниже) / 2 / 50, `escape_cooldown_hours` 6, `escape_fail_extend_pct` 50,
  `max_remaining_jail_hours` 168, `bail_multiplier` 2.00, `pass_last_run_at` (захват прохода), `updated_at`.
- `law_levels` — ровно 5 строк с фиксированными кодами (`code` PK, `sort_order` UNIQUE, `name`, `min_value`, `fine`,
  `jail_hours`). Сид:

  | code | name | min_value | fine | jail_hours |
  |---|---|---|---|---|
  | suspect | Подозреваемый | 1 | 50 | 2 |
  | offender | Нарушитель | 100 | 150 | 12 |
  | criminal | Преступник | 300 | 400 | 24 |
  | villain | Злодей | 600 | 1000 | 72 |
  | enemy | Враг края | 900 | 2500 | 168 |
- `law_crimes` — события-преступления: `event_key` UNIQUE (идемпотентность), `crime_type` (`npc_kill`,
  `guard_defeat`, `jail_escape`; зарезервированы без источника `caravan_attack`, `pvp_attack`, `theft`),
  `character_id`, `region_id`, `location_id`, `victim_character_id` (без FK), `battle_id`, `wanted_points`,
  `wanted_applied` (после зажима), `status` (`reported`; FEAT-199 добавил `unwitnessed` | `masked` | `closed`,
  `pending_witness` удалён), `created_at`, `resolved_at`; FEAT-199 — колонки снимка отложенного преступления (см.
  «Shadow» → «Таблицы»); FEAT-201 — `stealth_reduction_pct` (снимок снижения скрытности для раскрытия).
- `law_encounters` — встреча со стражей: `region_id`, `location_id`, `from_location_id` (откуда пришёл; для возврата
  при бегстве), `guard_npc_id`, снимки `is_outlaw`, `has_jail`, `level_code`, `wanted_value` (только staff), `fine`,
  `jail_hours`; `flee_used`, `status` (`pending` | `fighting` | `fined` | `jailed` | `fled` | `won` | `auto_fined` |
  `cancelled` | `guard_gone`), `battle_id`, `source` (`move` | `quick_move` | `teleport`), `created_at`, `expires_at`
  (= создание + `encounter_timeout_hours`), `fight_started_at`, `resolved_at`, `cooldown_until` (после удачного
  бегства: стража этой локации не останавливает персонажа до этого времени). Индексы `(character_id, created_at)`,
  `(status, expires_at)`, `(battle_id)`, `(character_id, location_id, cooldown_until)`.
- `law_jail_terms` — сроки: `region_id`, `location_id` (тюрьма), `encounter_id`, `level_code`, `fine_base`,
  `bail_price` (= `max(1, ceil(fine_base × bail_multiplier))`), `started_at`, `until` (зеркало
  `characters.jailed_until`), `status` (`serving` | `served` | `bailed` | `escaped` | `released`),
  `escape_attempts`, `next_escape_at`, `bailed_by_character_id`, `resolved_at`, `notified`.
- `law_log` — журнал всех изменений (`event_key` UNIQUE — идемпотентность), `action` (`crime`, `encounter`, `fine`,
  `surrender`, `jail`, `flee_ok`, `flee_fail`, `fight`, `fight_won`, `fight_lost`, `fight_aborted`, `escape_ok`,
  `escape_fail`, `bail`, `served`, `auto_surrender`, `auto_fine`, `staff_release`, `staff_clear`, `staff_cancel`,
  `guard_ko`, `guard_gone`; FEAT-199: `reveal`, `reveal_fail`, `crime_closed`, `staff_reveal`, `staff_close`),
  `wanted_before/after`, `amount`, `chance_pct`, `roll_pct`, `ref_id`, `reason`,
  `actor_user_id`, `created_at`.
- Колонки `characters`: `jailed_until` DATETIME NULL, `jail_region_id` INT NULL, `law_encounter_id` INT NULL (без FK —
  во избежание цикла).
- Откат: `downgrade()` удаляет 3 колонки и 7 таблиц. Бэкфилла нет: у всех розыск 0.

### Розыск (`law_core`)
- Положительная шкала на пару (персонаж, регион). Эффективное значение `max(0, value − floor(decay_per_day ×
  прошло_сек / 86400))` от `decay_at`; читатели считают его лениво, писатели сначала материализуют (якорь сдвигается
  ровно на списанные очки). Проход планировщика спад **не** материализует.
- Ступень — наибольшая с `min_value ≤ value` (0 = нет розыска). Игрок видит только ступень, чисел нет.
- Вес преступления = `−kill_points` из весов убийства репутации (`reputation_crud.npc_kill_points`: личный вес NPC ??
  вес роли ?? `*`); положительный вес (бандит) — не преступление. `add_wanted = min(max_wanted, max(текущее + очки,
  пол))`.
- Варианты встречи (`options`): не «вне закона» — `fine`, `surrender` (только если есть куда заключить), `flee`
  (если ещё не использован), `fight`; «вне закона» — `surrender` (если есть куда заключить), `fight`. FEAT-202:
  «есть куда заключить» = `law_facility.resolve_jail(...) is not None` (отделение стражи края или тюрьма страны).
- Шанс бегства / побега (FEAT-201): `law_core.chance(base, per_point, min, max, *points)` =
  `clamp(base + Σ max(0, p) × per_point, min, max)`. **Бегство** — `points = (скрытность, ловкость)` поровну,
  **побег** — только `(скрытность,)`. Значения **эффективные** (`law_crud.stealth_info`: скрытность = кап FEAT-195 от
  `character_attributes.stealth` + очки подкласса Ассасин / Фокусник / Агент **до капа**; ловкость = кап от
  `character_attributes.agility`; до 2 знаков). Удача больше не участвует. Пример: бегство при базе 20 и 0.25 за очко,
  скрытность 40 + ловкость 60 → 45 %; побег при базе 5 и 0.30, скрытность 100 → 35 %, Ассасин без вложений → 14 %.
  Миграция 041 поднимает `escape_per_point_pct` 0.150 → 0.300 **только если** там ещё заводское значение;
  бросок — `secrets.SystemRandom`, успех при `roll < chance`; шанс и бросок пишутся в журнал.
- Неудачный побег: новый срок `now + min(остаток × (1 + extend_pct/100), max_remaining_jail_hours)`.
- Валидация настроек (400 с русским текстом): `max_wanted` 1…100 000, спад ≥ 0, `heavy_wanted` 1…`max_wanted`,
  `outlaw_min_level` — один из 5 кодов, часы (таймаут, нокаут, перерыв побега, предел срока) 1…168, проценты 0…100
  с `min ≤ max`, прибавка за очко 0…100, продление 0…1000 %, множитель залога 1…10; ровно 5 ступеней, пороги строго
  растут с ≥ 1 и ≤ `max_wanted`, имя 1…60, штраф 0…1 000 000, срок 1…168 ч.

### Преступление: `law_crud.register_crime`
FEAT-199 разделил его на два шага:
- `record_crime` — очки ≤ 0 без пола → ничего; NPC → ничего; повтор `event_key` → `duplicate`. Иначе строка
  `law_crimes` с переданным `status` и снимком FEAT-199 + **дурная слава** (`renown_crud.add_infamy`, ключ
  `infamy:crime:{crime_id}`) — для **каждой** строки, замеченной или нет (включая побег).
- `apply_crime_wanted` — блокировка/создание строки `character_wanted` (`FOR UPDATE`), материализация,
  `add_wanted`, `wanted_applied`, `resolved_at`, журнал `crime` (ключ `law:crime:{crime_id}` — UNIQUE, второй раз то
  же преступление не применится), `WantedChange` для уведомления.

`register_crime` = `record_crime` + `apply_crime_wanted` **только при `status = reported`** (по умолчанию); отложенные
статусы (`unwitnessed` / `masked`) пишут лишь строку со снимком. Побег и прочие прямые вызовы — всегда `reported`.
Источники:

| Источник | Ключ | Очки / пол |
|---|---|---|
| Убийство NPC (`PUT /characters/internal/npc-status/{id}`, через `shadow_crud.npc_kill_consequences`, та же транзакция) | `crime:npc_kill:{npc}:{battle_id или tYYYYmmddHHMMSS}:{killer}` | `crime_weight` каждому игроку победившей стороны; регион — локация NPC |
| Победа над стражником (тот же путь, `crime_type=guard_defeat`) | то же | вес роли `guard` (−300 → 300) + пол `heavy_wanted` |
| Удачный побег (`jail_escape`) | `crime:escape:{term_id}:{attempt}` | 0 очков + пол `heavy_wanted` |

### Нокаут стражника
В `update_npc_status` стражник с `dead` получает условный `UPDATE characters SET unconscious_until = now +
guard_ko_hours WHERE npc_status='alive' AND (unconscious_until IS NULL OR ≤ now)`; репутация (−300) и преступление
применяются только при реальном переходе, журнал `guard_ko` (ключ `law:guard_ko:{npc}:{battle}`). Так работает и бой
со стражей, и «Нападение» на стражника — стражники никогда не погибают навсегда. Оглушённые NPC скрыты из
`GET /characters/npcs/by_location` (там же исправлен фильтр пустой роли: `npc_role IS NULL OR != 'mob'`), не
встречают игроков, battle-service не даёт с ними драться.

### Встреча со стражей: `law_crud.evaluate_entry`
> FEAT-203: точка входа теперь `law_crud.check_entry` (возвращает `EntryResult`); `evaluate_entry` — тонкая обёртка
> (`.encounter`). После всех перечисленных ниже пропусков и выбора ступени — бросок обнаружения; встреча создаётся,
> только если стража заметила. См. «Стража замечает не всегда (FEAT-203)».

Вызывается в транзакции перемещения при **реальной смене** локации: `update_location` (`source` move / quick_move)
и `crud.execute_teleport` (Мастер Телепорта, `source=teleport`). Не вызывается для свитка возвращения домой,
админского переноса, возврата из подземелья, одобрения заявки, перевода в тюрьму и возврата после бегства.
Пропуск, если: NPC; уже есть `law_encounter_id`; в тюрьме; у локации нет региона; в локации нет живого
неоглушённого стражника; действует `cooldown_until` бегства для этой локации; розыск 0 и не «вне закона».
Иначе: ступень по розыску, у «вне закона» — не ниже `outlaw_min_level`; запись `law_encounters` (`pending`,
снимки, `expires_at`), `characters.law_encounter_id`, журнал `encounter`. Ответ перемещения/телепорта несёт
`law_encounter` (`LawEncounterOut`), уведомление (`law_encounter`) уходит после коммита. Стражник, занятый боем,
всё равно «встречает» — свобода стражника важна только для `fight`. Свиток возвращения не проверяет стражу, но
при ожидающей встрече заблокирован (как и всё остальное) блокировкой активности.

### Выбор игрока (`law_flows.choose`; идемпотентность — `law:choice:{encounter_id}:{request_id}`)
Только `pending`; повтор того же `request_id` отвечает по текущему состоянию. Варианты пересчитываются в момент
выбора (наличие тюрьмы перечитывается): `surrender` без тюрьмы → 409 (FEAT-202: `MSG_NO_JAIL` «Здесь некуда
заключить под стражу: нет ни отделения стражи, ни тюрьмы страны»), вариант
не из списка → 400 «Этот вариант сейчас недоступен».

| Выбор | Эффект |
|---|---|
| `fine` | проводка `law_fine` (ключ `law_fine:{enc}`) персонаж → казна региона встречи (налог 10 % стране); нехватка → 400, встреча остаётся; розыск края → 0, встреча `fined`, блокировка снята |
| `surrender` | `send_to_jail` (ниже); сбой перемещения → 502 «Не удалось доставить в тюрьму, попробуйте ещё раз» |
| `flee` | бросок шанса. Успех → встреча `fled`, `cooldown_until = now + 1 ч` (константа `FLEE_GUARD_COOLDOWN`, не настройка), блокировка снята, затем best-effort **возврат в `from_location_id`** (`_prepare_move` + `apply_admin_move`, событие `law_flee`, без проверки стражи); при любой ошибке персонаж остаётся. Розыск не меняется. Неудача → `flee_used=1` и сразу `fight`; если свободного стражника нет — `{result: flee_failed_blocked}`, встреча остаётся `pending` без бегства |
| `fight` | свободный стражник (жив, не оглушён, в локации, не в бою; исходный — первым). Все заняты → 409 «Стражник сейчас занят — попробуйте чуть позже»; стражников нет → встреча `guard_gone`, блокировка снята. Иначе стражник лечится до максимума (health/mana/energy/stamina), встреча `fighting` + коммит, затем `POST /battles/internal/guard`; отказ battle-service 409 → 409 с его текстом, иначе 502 «Не удалось начать бой со стражей» (встреча возвращается в `pending`) |

**`send_to_jail`** (сдача, проигрыш, авторазрешение): тюрьма = `law_facility.resolve_jail(enc.region_id,
enc.level_code)` (FEAT-202: отделение стражи `Regions.jail_location_id` или камера тюрьмы страны; нет обоих → 409
`MSG_NO_JAIL`). Если тюрьма в другой локации — сначала `main._prepare_move(..., "jail")` (отмена добычи, намерения/группа
старой локации) без удержания блокировок, затем одна транзакция: `crud.apply_admin_move(commit=False,
event_type="jail")` (локация, выход из дома, сброс кулдауна перехода, журнал), `jailed_until = now + jail_hours`,
`jail_region_id`, строка `law_jail_terms` (`serving`), розыск края → 0, встреча `jailed`, `law_encounter_id` →
NULL. Уведомление `law_jailed` после коммита. FEAT-202: в строке срока — снимок учреждения (`facility`, `country_id`,
`district_id`), в персонаже — `jail_district_id`; журнал перемещения «Заключён под стражу: «A» → «B» (учреждение)».

**Итог боя** (`POST /characters/internal/law/battle-result` или опрос проходом): применяется только к встрече
`fighting`, иначе `duplicate`; чужой `battle_id` → 409. `aborted` → встреча снова `pending` (выбор предлагается
заново); победа команды игрока (1) → `won`, блокировка снята (нокаут, −300 и тяжёлый розыск уже пришли через
npc-status); проигрыш → тюрьма, а без тюрьмы — **принудительный штраф**: списывается `min(штраф, баланс)`
(`law_fine`, ключ `law_fine_forced:{enc}`), розыск снимается только при полной оплате, статус `auto_fined`.

**Авторазрешение** (`pending` с `expires_at ≤ now`): есть тюрьма → `send_to_jail` (журнал `auto_surrender`), нет →
принудительный штраф (`auto_fine`); касается и «вне закона». FEAT-200: под блокировкой строки встречи
авторазрешение проходит только при статусе `pending` (`statuses=(pending,)`) — встречу, где игрок уже выбрал
«драться» (`fighting`), оно не закрывает.

### Тюрьма, побег, залог
- Побег (владелец; ключ `law:escape:{character_id}:{request_id}`): перерыв `next_escape_at` → 409 «Следующая попытка
  побега — в DD.MM HH:MM МСК». Успех → срок `escaped`, `jailed_until = now`, преступление `jail_escape` (розыск ≥
  `heavy_wanted`, спадает обычно). Неудача → срок продлевается (и `characters.jailed_until`), `+1` попытка,
  `next_escape_at = now + escape_cooldown_hours`.
- Самовыкуп (владелец; ключ `law:bail:{character_id}:{request_id}`) и залог за другого (ключ
  `law:bail_by:{payer}:{request_id}`): проводка `law_bail` (ключ `law_bail:{term_id}` — один залог на срок)
  плательщик → казна региона тюрьмы (налог 10 %); срок `bailed`, `jailed_until = now`. Залог за другого:
  плательщик — свой игровой персонаж без блокировки активности, у **живого банкира** (`npc_role='banker'`) в своей
  текущей локации (любой край), проходит гейт репутации банкира; свои альты могут платить. Повторный залог → 409
  «Залог уже внесён».
- Отбытый срок освобождает лениво (прошедший `jailed_until`), проход только помечает `served` и шлёт «Срок
  заключения окончен — вы свободны».
- В тюрьме разрешено **только писать посты в текущей локации** (исключение в locations-service), всё остальное
  закрыто блокировкой. FEAT-202: в тюрьме страны — ещё перемещение (и быстрое) внутри района тюрьмы; залога там
  нет, побег сложнее — см. «Тюрьма страны и отделение стражи (FEAT-202)».

### API игрока (`law_api.py`, префикс `/characters`, JWT)

| Метод и путь | Доступ | Ответ |
|---|---|---|
| `GET /{character_id}/law` | владелец или staff с `characters:read` | `{wanted [{region_id, region_name, level_code, level_name, fine, jail_hours, decaying}], encounter, jail}` — только регионы с розыском > 0, **без чисел** |
| `GET /{character_id}/law/encounter` | владелец | `{encounter: LawEncounterOut \| null}` — `{id, region_id, region_name, location_id, guard_name, guard_avatar, is_outlaw, has_jail, level_name, fine, jail_hours, jail_facility, jail_name, options, flee_chance_pct, status, battle_id, expires_at}` (FEAT-202: `jail_facility` `station\|country\|null`, `jail_name` — только у `pending`) |
| `POST /{character_id}/law/encounter/{encounter_id}/choice` | владелец | тело `{choice: fine\|surrender\|flee\|fight, request_id: UUID}` → `{result: fined\|jailed\|fled\|fight\|flee_failed_blocked\|guard_gone, message, battle_id, jail, encounter}`; 400 / 404 / 409 / 502 (см. выше) |
| `GET /{character_id}/law/jail` | владелец или staff | `{jail: LawJailOut \| null}` — `{id, region_id, region_name, location_id, location_name, until, bail_price, bail_available, facility, facility_name, country_id, district_id, district_name, allowed_location_ids, can_escape_at, escape_chance_pct, escape_attempts}` (FEAT-202: `bail_price` null при `bail_available=false`) |
| `POST /{character_id}/law/jail/escape` | владелец | `{request_id}` → `{success, message, jail}`; 409 не в тюрьме / перерыв |
| `POST /{character_id}/law/jail/bail` | владелец | `{request_id}` → `{message, jail: null}`; 400 нехватка, 409 не в тюрьме; FEAT-202: 409 «Из тюрьмы страны нельзя выйти под залог» |
| `GET /law/prisoners?q=&page=1&page_size=20` | любой авторизованный | `{items [{character_id, name, avatar, region_name, location_name, until, bail_price}], total}`; `page_size ≤ 50`, `q ≤ 50` (LIKE-экранирование); FEAT-202: узники тюрьмы страны не показываются |
| `POST /law/bail` | плательщик — персонаж пользователя | `{payer_character_id, banker_npc_id, prisoner_character_id, request_id}` → `{message, paid}`; узник получает «За вас внесли залог: {имя}. Вы свободны»; FEAT-202: срок в тюрьме страны → 409 до проводки |

### Админ-API (префикс `/characters/admin/law`; права репутации, новых прав нет)

| Метод и путь | Право | Описание |
|---|---|---|
| `GET /settings` | `reputation:read` | `{settings {все поля law_settings, кроме pass_last_run_at}, levels [{code, sort_order, name, min_value, fine, jail_hours, detect_pct}]}` (FEAT-203: + `detect_enabled` и 9 полей `detect_*_pct`, `levels[].detect_pct`) |
| `PUT /settings` | `reputation:settings` | то же тело, ровно 5 кодов; валидация выше; смена `decay_per_day` сначала материализует строки с `value > 0` по старой ставке. FEAT-202: 3 новых поля необязательны — пропущенное сохраняет текущее значение. FEAT-203: 10 полей `detect_*` и `levels[].detect_pct` тоже необязательны (`null` / отсутствует → хранимое значение) |
| `GET /characters/{id}` | `reputation:read` | `{wanted [{region_id, region_name, value, level_code, level_name}], encounter (+ staff-поля: character_id, guard_npc_id, level_code, wanted_value, source, from_location_id, flee_used, created_at, fight_started_at, resolved_at), jail (+ status, level_code, encounter_id, started_at), crimes [последние 50; FEAT-199 + status, masked, witness_chance_pct, witness_roll_pct, stealth_reduction_pct (FEAT-201), reputation_delta, wanted_floor, reveal_attempts, next_roll_at, reveal_until, revealed_at], renown {fame, fame_tier_name, infamy, infamy_tier_name} и renown_log [последние 50] (FEAT-199), log [последние 100, с reason, actor_username, chance/roll]}` |
| `POST /characters/{id}/release` | `reputation:manage` | `{reason 3…500, request_id}` — завершает срок (`released`) и/или отменяет открытую встречу (`cancelled`; идущий бой доигрывается, его колбэк становится no-op); 409 «Персонаж не в тюрьме и не задержан стражей»; уведомление «Решением властей вы освобождены» |
| `POST /characters/{id}/clear-wanted` | `reputation:manage` | `{region_id \| null (все), reason, request_id}` → `{message, cleared_region_ids, duplicate}`; журнал `staff_clear`. FEAT-200: где розыска нет — ничего не пишется, ответ «Розыска нет» |

Идемпотентность staff — ключи журнала `law:staff:{user_id}:{request_id}:…`.

### Internal и изменённые маршруты
- `POST /characters/internal/law/battle-result` (`X-Internal-Token`) `{battle_id, law_encounter_id, winner_team?,
  aborted}` → `{ok, status, duplicate}`; 404 неизвестная встреча, 409 чужой бой. Вызывающий — battle-service.
- FEAT-271 «розыск за концовку»: `POST /characters/internal/law/quest-crime` (`X-Internal-Token`) `{character_id,
  region_id | country_id (ровно одно), points 1…10000, event_key}` → `{applied_region_ids, duplicate, skipped}`.
  Вызывающий — locations-service после сдачи задания (`event_key = crime:quest:cq:{id}`). По одному преступлению
  `crime_type = "quest"` (статус `reported`, сразу) на край — или на каждый край страны по возрастанию id — через
  `law_crud.register_crime` с ключом `{event_key}:r{region}`: повтор = `duplicate`, розыск не удваивается. Тени (infamy)
  не добавляет (`record_crime(..., infamy=False)` — у концовки своё поле тени). НПС → `skipped`; 404 неизвестный
  персонаж / край / страна без краёв; 422 без края и страны или с обоими. После коммита — «Вас разыскивают…» по краям,
  где уровень вырос (`law_notify.wanted_notices`). Тесты: `app/tests/test_law_quest_crime.py`.
- `PUT /characters/internal/{id}/update_location` — `source`, 409 в тюрьме / при встрече, поле `law_encounter`;
  FEAT-203: поле `law_slipped: bool`.
  FEAT-202: исключение для перемещения внутри района тюрьмы страны (см. ниже).
- `PUT /characters/internal/npc-status/{id}` — нокаут стражника, преступление, поле `knocked_out_until`.
- `POST /characters/npcs/{npc_id}/teleport` — ответ `TeleportResult` дополнен `law_encounter`; FEAT-203: `law_slipped: bool`.
- `GET /characters/npcs/by_location` — без оглушённых NPC и с NPC без роли.

### Проход планировщика (`law_pass.run_pass`)
Из `econ_scheduler.run_scheduled_once` после забывания репутации и **до** проверки `is_tick_enabled` (не экономика;
сбой не блокирует тик). Троттлинг — условный `UPDATE law_settings SET pass_last_run_at` (≥ 55 с). Пачки по 200,
каждый элемент — своя транзакция, async-потоки через `asyncio.run`:
1. просроченные `pending` → авторазрешение;
2. `fighting` дольше 2 мин → без `battle_id` или бой не найден (404) — обратно в `pending`; бой `finished`/`forfeit` —
   тот же обработчик итога, что у колбэка (`winner_team`, `aborted` из `GET /battles/internal/{id}/result`);
3. `serving` с `until ≤ now` → `served`, `jail_region_id` и (FEAT-202) `jail_district_id` очищаются условным
   `UPDATE … WHERE jailed_until IS NULL OR jailed_until <= now` (свежий повторный срок не затирается), уведомление;
4. стражники: свободные (живы, не оглушены, не в бою) с `current_health < max_health` лечатся до максимума, у
   истёкших нокаутов `unconscious_until` → NULL;
5. FEAT-204 `_guard_patrols` — шаги патрульных стражников (см. «Патрули стражи (FEAT-204)»); пропускается целиком при
   `law_settings.patrols_enabled = false`;
6. FEAT-199 `_reveal_crimes` — ежедневные броски раскрытия (см. «Shadow» → «Раскрытие»).

Статистика прохода дополнена `reveal_rolls`, `revealed`, `closed`, (FEAT-204) `patrol_moves`, `patrol_blocked`,
`patrol_checked`, `patrol_encounters`, `patrol_slips`.

### Уведомления (`law_notify`, очередь `general_notifications`, только игрокам)
`ws_type`: `law_encounter` (стража остановила, «Решите, как поступить, до DD.MM HH:MM МСК»), `law_jailed`,
`law_released` (отбыто / залог / побег / решение властей), `law_resolved` (штраф, бегство, победа, авторазрешение) —
категория `system`; `law_wanted` (ступень розыска выросла после преступления) — `progress`. Чисел розыска нет.
FEAT-199 добавил `law_unseen`, `law_masked`, `law_revealed`, `fame_tier` (см. «Shadow» → «Уведомления»).
FEAT-202: текст `law_jailed` называет учреждение (см. ниже).
FEAT-203: `law_slipped` — «Вы проскользнули мимо стражи в «{локация}»», категория `progress` (см. «Стража замечает не всегда»).

### Деньги
Операции `law_fine` и `law_bail` (`econ_core.LAW_OP_TYPES`, 4 байтовые копии): персонаж → `AccountRef.region`
(регион встречи / срока), `apply_tax=True` (10 % стране). Только через `econ_ledger.post_operation`.

## Тюрьма страны и отделение стражи (FEAT-202)

Осуждённого держат в одном из двух **учреждений** (`law_core.FACILITY_STATION` / `FACILITY_COUNTRY`, в БД строки
`station` / `country`):
- **отделение стражи края** (`station`) — прежняя тюрьма FEAT-198: одна локация `Regions.jail_location_id`;
- **тюрьма страны** (`country`) — район `Countries.prison_district_id` (колонка locations-service, миграция `057`)
  **вместе с поддеревом**: вложенные подрайоны (`Districts.parent_district_id`) и локации, висящие на них через
  `Locations.parent_id`.

### Миграция `042_country_prison` (revises `041_stealth`; без FK на таблицы locations-service, каждый шаг защищён `information_schema`, повторный прогон — no-op)
- `law_settings`: `country_prison_min_level` VARCHAR(20) DEFAULT `'villain'` (ступень, с которой предпочитается тюрьма
  страны), `country_escape_multiplier` DECIMAL(5,2) DEFAULT 0.50 (× шанс побега отделения),
  `country_escape_cooldown_hours` INT DEFAULT 12 (вместо `escape_cooldown_hours`).
- `law_jail_terms`: `facility` VARCHAR(10) NOT NULL DEFAULT `'station'` (не ENUM), `country_id` INT NULL, `district_id`
  INT NULL — снимок учреждения срока (заполняются только у `country`). `region_id` по-прежнему = **край преступления /
  розыска** (преступление побега, казна залога, `region_name`).
- `characters.jail_district_id` INT NULL — снимок района тюрьмы для проверки перемещений (смотрится только при
  причине блокировки `jail`).
- Существующие сроки становятся `station` через умолчание; бэкфилла нет. Откат удаляет 7 колонок.

### Выбор учреждения (`law_facility.py`, sync, сырой SQL в транзакции вызывающего)
- `resolve_jail(db, region_id, level_code, *, settings=None, levels=None) -> Optional[JailTarget]` — **единственное**
  решение «куда / можно ли заключить»: им пользуются `evaluate_entry` (снимок `has_jail`), `encounter_options` /
  `encounter_out` (живой пересчёт для `pending`, через `law_crud.encounter_target`), `send_to_jail`, ветка проигрыша
  боя и авторазрешение. `region_jail_location` больше нигде не вызывается (`station_location` — его преемник).
- `JailTarget` (frozen dataclass): `facility`, `location_id` (локация отделения / камера по умолчанию), `region_id`
  (край учреждения), `country_id`, `district_id` (только country), `name`, `district_name`.
- Чистый выбор — `law_core.pick_facility(level, threshold, levels, has_station, has_country)`: `is_heavy` (порядок
  ступени ≥ порядка `country_prison_min_level`; неизвестный код → False) → предпочитается тюрьма страны, иначе
  отделение; предпочтительного нет → другое; нет обоих → None (нет `surrender`, проигрыш/таймаут = принудительный
  штраф, как раньше).
- `country_prison(db, country_id)` — тюрьма страны **пригодна**, если: `Countries.prison_district_id` задан; район
  существует; его край **сейчас** принадлежит этой стране (перепроверяется при каждом выборе; иначе INFO-лог и None);
  в поддереве ≥ 1 локации. **Камера** = `Districts.entrance_location_id`, если она в поддереве, иначе первая локация
  поддерева.
- `prison_location_ids(db, district_id)` — упорядоченные локации поддерева по `SQL_PRISON_LOCATIONS`: рекурсивный CTE
  по районам (глубина ≤ 10) и по `Locations.parent_id` (≤ 10 шагов), `GROUP BY id`, порядок `(глубина района,
  sort_order, id)`; работает на MySQL 8 и SQLite. **Текст SQL байт в байт совпадает** с
  `locations-service crud.SQL_PRISON_LOCATIONS` — менять только вместе.
- Рассинхрон деплоя: до миграции locations `057` чтение `Countries.prison_district_id` падает с «unknown column» →
  WARNING «… no country prison» (внутри `begin_nested`), учреждение — только отделение. Любая другая ошибка БД
  пробрасывается.
- Имя для игрока — `law_core.facility_title`: «Тюрьма страны «{страна}»» / «Отделение стражи края «{край}»» (нет
  имени → «—»).

### Правила срока по учреждению
| | Отделение стражи (`station`) | Тюрьма страны (`country`) |
|---|---|---|
| Где держат | `Regions.jail_location_id` края встречи | камера района (см. выше); край может быть другим |
| Залог | `bail_price = max(1, ceil(fine × bail_multiplier))` | **нет**: в строке `bail_price = 0`; самовыкуп и залог у банкира → 409 `MSG_NO_BAIL_COUNTRY` «Из тюрьмы страны нельзя выйти под залог» (после блокировки срока, до проводки); в `GET /law/prisoners` не показывается (`t.facility <> 'country'`) |
| Шанс побега | FEAT-201: `chance(escape_*, скрытность)` с зажимом min/max | шанс отделения **после зажима** × `country_escape_multiplier`, до 2 знаков, не ниже 0 (`law_core.country_escape_chance`); при умолчаниях максимум 25 % |
| Перерыв побега | `escape_cooldown_hours` | `country_escape_cooldown_hours` |
| Перемещение | только посты в своей локации | ещё перемещение / быстрое перемещение / посты внутри поддерева `jail_district_id` |

Продление после неудачи, предел срока и преступление побега (в крае `term.region_id`, пол `heavy_wanted`) одинаковы.

### Запись и очистка снимка
- `law_crud.jail_writes(db, character, enc, target, …)`: в сроке `location_id`, `facility`, `country_id` / `district_id`
  (только country), `bail_price`; в персонаже `jail_region_id = enc.region_id` и `jail_district_id` (у station всегда
  перезаписывается в NULL).
- `jail_district_id` обнуляют `_end_term` (побег, залог, освобождение властями), `staff_release` (в том числе при
  «устаревшем» `jailed_until` без срока) и проход закона (шаг 3).
- Перемещения проверяются **по снимку**, а не по текущему `Countries`: переназначение тюрьмы посреди срока никого не
  переносит и не освобождает. Админский перенос (`POST /characters/admin/{id}/move`) не ограничен — срок продолжается.

### Перемещение заключённого: `PUT /characters/internal/{id}/update_location` (окончательная проверка)
Под блокировкой строки: `law_encounter` → 409 как раньше; `jail` → 409, **кроме** случая `main._prison_move_allowed`:
`characters.jail_district_id` задан и `new_location_id` входит в `law_facility.prison_location_ids(jail_district_id)`.
Тогда перемещение проходит обычным путём (выход из дома, смена локации); стража для заключённого не проверяется
(`evaluate_entry` пропускает тюрьму), `law_encounter` в ответе = null. Заключённый отделения (снимка нет) двигаться не
может. locations-service делает предварительную проверку тем же SQL (см. `docs/services/locations-service.md`,
«Закон»).

### Контракты (аддитивно; только `bail_price` стал nullable)
- `LawEncounterOut` + `jail_facility` (`station|country|null`), `jail_name` — живой `resolve_jail` только для
  `pending`; у закрытых встреч оба null (снимок `has_jail` сохраняет смысл).
- `LawJailOut` + `facility`, `facility_name`, `country_id`, `district_id`, `district_name`, `bail_available`,
  `allowed_location_ids` (country — поддерево снимка района, `[]`, если район удалён; station — `[location_id]`);
  `bail_price` = null при `bail_available=false`; `escape_chance_pct` учитывает учреждение. Тот же блок — в staff
  `GET /characters/admin/law/characters/{id}`.
- `GET/PUT /characters/admin/law/settings` + `country_prison_min_level`, `country_escape_multiplier`,
  `country_escape_cooldown_hours` (на входе необязательны). Валидация (400): порог — один из 5 кодов («Порог тюрьмы
  страны должен быть одним из уровней розыска»), множитель 0…1 (0 = побег невозможен), перерыв 1…168 ч.
- `LawPrisonerOut` не менялся.

### Уведомление `law_jailed` (`law_notify.jailed_message(..., facility, country_name)`)
- station: «Стража края «{край}» заключила вас в отделение стражи — срок {остаток}»;
- country: «Стража края «{край}» отправила вас в тюрьму страны «{страна}» — срок {остаток}. Залога нет,
  передвигаться можно только внутри тюрьмы».

## Shadow: witnesses, hidden crimes, masks, suspicion, fame (FEAT-199, этап 2б репутации)

Не каждое преступление видят. При убийстве мирного NPC (или нокауте стражника через «Нападение») сервер **один раз**
бросает шанс свидетелей на всю группу; незамеченное или совершённое в маске преступление не применяется сразу, а
записывается **снимком** в `law_crimes` и раскрывается позже (ежедневный бросок, растущий с подозрением края) или
закрывается навсегда. Отдельно ведутся **слава** (публичная ступень) и **дурная слава** (видят только владелец и staff).
Всё состояние — в character-service; locations-service читает славу SQL-ом (порог задания) и пишет её через
internal-эндпоинт; inventory-service владеет флагом `items.is_mask`.

Модули: `shadow_core.py` (чистая математика, **без копий**), `shadow_crud.py` (sync, транзакция вызывающего, без
commit: оркестратор, раскрытие/закрытие, подозрение, staff, настройки), `renown_crud.py` (слава/дурная слава),
`shadow_api.py` (роутер, подключён в `main.py` до основного роутера), шаг `law_pass._reveal_crimes`, тексты в
`law_notify`. Новых прав нет: чтение `reputation:read`, правки staff `reputation:manage`, настройки
`reputation:settings`.

### Таблицы (миграция `040_shadow_renown`, revises `039_law`; без FK на `Regions`/`Locations`, без ENUM, перезапускаемая)
- **`law_crimes` + 11 колонок снимка:** `reputation_delta` INT NULL (вес убийства, отрицательный),
  `reputation_key` VARCHAR(191) NULL (**точный** ключ `apply_reputation` — `npc_kill:{npc}:{stamp}:{killer}`),
  `reputation_reason` VARCHAR(255) NULL, `wanted_floor` INT NULL (пол `heavy_wanted` у стражника), `masked` TINYINT(1)
  (была ли надета маска), `witness_chance_pct` / `witness_roll_pct` DECIMAL(5,2) NULL, `reveal_until` (создание +
  `reveal_days`), `next_roll_at` (следующий бросок раскрытия), `reveal_attempts` INT, `revealed_at`. Индекс
  `ix_law_crime_reveal (status, next_roll_at)`. Статусы (VARCHAR): `reported` | `unwitnessed` | `masked` | `closed`;
  старые строки остаются `reported`. Снимок заполняется и у сразу применённых убийств (для staff).
- **`shadow_settings`** — одна строка `id=1` (сид; без строки загрузчик отдаёт значения по умолчанию):

  | Группа | Поля (по умолчанию) |
  |---|---|
  | Свидетели | `witness_enabled` 1 (выключатель: 0 = каждое преступление замечено, поведение 2а); база по `Locations.marker_type` (**FEAT-201**): `safe` 100, `farm` 70, `dangerous` 40, `dungeon` 25, без локации / неизвестный тип 50; скрытность (FEAT-201): `stealth_pct_per_point` 0.5 (% шанса, снимаемый за эффективное очко скрытности), `stealth_max_reduction_pct` 90 (потолок снижения), очки скрытности подклассов `stealth_assassin_points` 30 (`rogue_assassin`), `stealth_trickster_points` 30 (`rogue_trickster`), `stealth_agent_points` 20 (`warrior_agent`); `witness_group_per_extra_pct` 10 (множитель: +N % за каждого участника после первого); `witness_min_pct` 5, `witness_max_pct` 100 (FEAT-201; было 95). Поля FEAT-199 `witness_stealth_per_point_pct`, `witness_agent_pct`, `witness_assassin_pct`, `witness_trickster_pct`, `witness_mask_pct` удалены миграцией 041 |
  | Раскрытие | `reveal_days` 3; `reveal_base_pct` 15; `reveal_per_suspicion_pct` 0.4; `reveal_mask_factor_pct` 50; `reveal_min_pct` 1, `reveal_max_pct` 90 |
  | Подозрение | `suspicion_max` 100; `suspicion_unwitnessed` 10, `suspicion_masked` 20 (за событие); `suspicion_decay_per_day` 5; пороги `suspicion_uneasy_at` 20, `suspicion_alarmed_at` 50, `suspicion_fear_at` 80 |
  | Дурная слава | `infamy_ratio` 1.0, `infamy_min_gain` 10 |
  | Слава | `fame_quest_default` 5, `fame_rep_ratio` 0.5, `fame_guild_ratio` 0 |
- **`region_suspicion`** — `region_id` PK (без FK), `value` (материализованное, 0…`suspicion_max`), `decay_at` (якорь
  ленивого спада, NULL при 0), `updated_at`.
- **`character_renown`** — `character_id` PK (FK `characters` CASCADE), `fame` ≥ 0, `infamy` ≥ 0, `updated_at`. Нет
  строки = 0 / 0.
- **`renown_tiers`** — `(scale, code)` PK, `sort_order` (UNIQUE `(scale, sort_order)`), `name`, `min_value`,
  `witness_pct` (только у славы — узнаваемость; с FEAT-201 это **множитель** `× (1 + witness_pct/100)` к шансу свидетелей, а не прибавка п.п.). По 5 фиксированных кодов на шкалу;
  редактируются имя, порог, `witness_pct`:

  | scale | code | name | min_value | witness_pct |
  |---|---|---|---|---|
  | fame | nameless | Безвестный | 0 | 0 |
  | fame | familiar | Знакомое имя | 50 | 2 |
  | fame | known | Известный | 200 | 5 |
  | fame | famous | Знаменитый | 600 | 10 |
  | fame | legend | Легенда | 1500 | 15 |
  | infamy | none | О вас не говорят | 0 | — |
  | infamy | whispers | Шёпот в тавернах | 100 | — |
  | infamy | rumored | О вас ходят слухи | 400 | — |
  | infamy | notorious | Дурная слава | 1000 | — |
  | infamy | dreaded | Имя, которое произносят шёпотом | 2500 | — |
- **`renown_log`** — журнал: `event_key` UNIQUE `uq_renown_log_key` (идемпотентность), `character_id` (FK CASCADE,
  индекс `(character_id, created_at)`), `scale`, `source` (`quest` | `reputation` | `crime` | `staff`), `delta`
  (применённая, после зажима в 0), `value_after`, `tier_before/after`, `ref_id`, `reason` (staff), `actor_user_id`,
  `created_at`.
- Откат: `downgrade()` удаляет 5 таблиц, индекс и 11 колонок.

### Эффективные статы (`stat_caps.py`, 4-я копия)
`character-service/app/stat_caps.py` — байтовая копия канона `character-attributes-service/app/stat_caps.py`
(FEAT-195; копии также в battle-service и dungeon-service, сверяет группа `stat_caps` в
`scripts/check_econ_copies.sh`). С FEAT-201 `attributes_of` / `effective_attributes_of` удалены; вместо них
`law_crud.stealth_info(db, character_id, shadow_settings=None)` → `StealthInfo(raw, subclass_key, subclass_points,
effective, reduction_pct, eff_agility)` (см. «Скрытность (FEAT-201)»). Используется броском свидетелей, шансами
бегства / побега и `GET /{id}/stealth`. `law_core.chance` принимает Decimal и любое число статов (целые дают прежний
результат).

### Формула свидетелей (`shadow_core`, FEAT-201 — мультипликативная)
Для каждого игрока группы:
```
eff       = stat_caps.effective_stat(max(0, stealth) + subclass_stealth_points)        — 2 знака
reduction = min(stealth_max_reduction_pct, max(0, eff) × stealth_pct_per_point)        — 2 знака
member    = base(marker_type) × (1 − reduction/100) × (в маске ? 1 : 1 + witness_pct ступени славы/100)
group     = clamp(max(member) × (1 + group_per_extra/100 × (n − 1)), witness_min, witness_max)   — 2 знака
```
`subclass_stealth_points`: `rogue_assassin` → `stealth_assassin_points`, `rogue_trickster` → `stealth_trickster_points`,
`warrior_agent` → `stealth_agent_points`, иначе 0 (имена — `shadow_core.SUBCLASS_LABELS`). Ловкость, удача, плоский
бонус подкласса и плоский бонус маски в броске **больше не участвуют**. Маска — только анонимность: слава участника в
маске не учитывается, дело откладывается со статусом `masked`. Пустой список участников → `clamp(base_default)`.
Примеры (настройки по умолчанию, слава 0): поселение, скрытность 0 → 100 %; поселение, 100 → 50 %; дикие места
(40), 100 → 20 %; Ассасин без вложений в поселении → eff 30, снижение 15 → 85 %; Ассасин со 100 → 130 → eff 115 →
снижение 57.5 → 42.5 %; скрытность 400 → eff 200 → снижение 90 (потолок) → 10 %, в подземелье (25) → 2.5 → 5 %
(минимум); дикие места, «Легенда» (15) → 46 %, в маске → 40 %; группа из двух с шансами 50 и 20 → 50 × 1.10 = 55 %.

Шанс группы определяет **наименее скрытный** участник; участник в маске анонимен — его слава не учитывается. Бросок
один на событие: `law_core.roll_succeeds(chance, law_crud.rng())` (`secrets.SystemRandom`, успех при `roll < chance`).
Читатели чужих таблиц (`text()`, ошибки не глотаются): `Locations.marker_type`; подкласс — `law_crud.subclass_of`
(FEAT-201: перенесён из `shadow_crud`, там оставлен алиас `shadow_crud.subclass_of`): `character_tree_progress`
⨝ `tree_nodes` (`node_type='subclass_choice'`, последний; тот же SQL, что в inventory `equipment_rules`); скрытность и
ловкость — `law_crud.stealth_agility_of` (`character_attributes`, в `begin_nested()`; **только** ошибка про
отсутствующую колонку `stealth` → WARNING «character_attributes.stealth is missing (attributes migration 009 not
applied?) — treating stealth as 0» и повторный `SELECT 0, agility`, остальное пробрасывается); маска —
`equipment_slots` ⨝ `items` с `is_mask = 1` (в `begin_nested()`; **только** ошибка про отсутствующую колонку
`is_mask` → WARNING и «без маски», остальное пробрасывается); бой встречи со стражей — `battles.law_encounter_id`.
Маска читается в момент отчёта о смерти NPC (экипировка в бою заморожена).

### Оркестратор преступления: `shadow_crud.npc_kill_consequences`
Вызывается из `update_npc_status` при реальном переходе `alive→dead` (или в нокаут стражника) и непустых
`killer_character_ids`; повтор отчёта battle-service — no-op (условный переход), бросок происходит ровно один раз.
1. Игроки = `killer_ids` с `is_npc = 0` без самого NPC; регион — по локации NPC. Нет игроков или региона → ничего.
2. `points = npc_kill_points`, `crime_points = crime_weight(points)`, пол `heavy_wanted` у стражника.
3. **Не преступление** (`crime_points ≤ 0` без пола; бандит +20 …) → `apply_npc_kill` как раньше, без броска
   (положительная репутация даёт славу через хук, ниже).
4. **Принудительно «замечено»** — `witness_enabled = 0` или бой встречи со стражей (`battles.law_encounter_id IS NOT
   NULL`): маски игнорируются, `witness_chance_pct = 100`, `witness_roll_pct = NULL`.
5. Иначе — бросок группы (формула выше).
6. Для каждого игрока (`stamp` = `battle_id` или `tYYYYmmddHHMMSS`; ключи прежние — репутация
   `npc_kill:{npc}:{stamp}:{killer}`, преступление `crime:npc_kill:{npc}:{stamp}:{killer}`):
   - **сразу** (замечено и без маски, либо принудительно): `reputation_crud.apply_npc_kill_for` (репутация) +
     `register_crime(status=reported)` (строка + розыск + дурная слава);
   - FEAT-201: каждый `register_crime` броска получает `stealth_reduction_pct` участника (снимок для раскрытия);
     на принудительном пути (п. 4) — `NULL`. Побег из тюрьмы и прочие прямые вызовы `record_crime` пишут `NULL`;
   - **отложено**: `register_crime(status = masked, если замечен в маске, иначе unwitnessed)` со снимком,
     `reveal_until = now + reveal_days`, `next_roll_at = now + 24 ч`; ни репутации, ни розыска. Уведомление
     `law_masked` или `law_unseen`. Дубликат строки — ничего.

   В одной группе замеченный участник без маски получает всё сразу, а участник в маске — отложенное дело.
7. **Подозрение края** — один раз на событие, если что-то отложено: `+suspicion_masked`, если среди отложенных есть
   участник в маске (в т.ч. незамеченный), иначе `+suspicion_unwitnessed`.
8. Дурная слава начисляется в `record_crime` для каждой строки (замеченной или нет, включая побег из тюрьмы):
   `max(infamy_min_gain, floor(wanted_points × infamy_ratio))`.

Результат `KillOutcome(tier_changes, wanted_changes, fame_changes, notices)` публикуется после коммита
(`outcome.publish()`). Ответ эндпоинта не изменился.

### Раскрытие (`shadow_crud.reveal_crime` / `close_crime` / `roll_reveal`)
- `reveal_crime` — условный `UPDATE law_crimes SET status='reported', revealed_at=now WHERE id AND status IN
  (unwitnessed, masked)`; rowcount ≠ 1 → None (уже раскрыто / закрыто). Затем `apply_reputation(action='npc_kill',
  idem_key=reputation_key, delta=reputation_delta, reason)` — тот же ключ, что у немедленного пути, поэтому повтор —
  тихий `duplicate`; `apply_crime_wanted(floor=wanted_floor)` (ключ журнала `law:crime:{id}` — вторая защита);
  журнал `reveal` (`law:reveal:{id}`, шанс / бросок) или `staff_reveal` (`law:staff_reveal:{id}`, актор + причина).
  После коммита — `law_revealed` + обычные уведомления о ступени репутации и розыска. Раскрытие не снижает подозрение.
- `close_crime` — условный `UPDATE … SET status='closed', resolved_at` для открытых; журнал `crime_closed`
  (`law:closed:{id}`) или `staff_close` (`law:staff_close:{id}`). **Игроку ничего не сообщается.**
- Шаг прохода закона `law_pass._reveal_crimes` (5-й шаг `run_pass`, тот же захват / троттлинг 55 с; проход идёт и
  при выключенном тике экономики): `status IN (unwitnessed, masked) AND next_roll_at ≤ now`, по `next_roll_at, id`,
  пачка 200, каждая строка — своя транзакция. `roll_reveal`: блокировка строки `FOR UPDATE` с перепроверкой статуса и
  срока, `chance = clamp((reveal_base + эффективное_подозрение × per_suspicion) × (masked ? factor/100 : 1) ×
  (1 − stealth_reduction_pct/100), min, max)` (FEAT-201: снимок снижения скрытности преступника на момент
  преступления, 1:1; `NULL` у старых / принудительных строк = 0). Пример: подозрение 50 (15 + 20 = 35), снимок 50 →
  17.5 %; то же в маске → 8.75 %. Успех → `reveal_crime`. Неудача → `reveal_attempts + 1`, журнал `reveal_fail` (ключ
  `law:reveal_roll:{id}:{attempt}`), `next_roll_at += 24 ч` (от прежнего значения — после простоя догоняет по одному
  броску за проход); если новое `next_roll_at > reveal_until` → `close_crime`. При `reveal_days = 3`: броски на +1, +2,
  +3 сутки, затем дело закрыто.

### Подозрение края
Ленивый линейный спад по математике розыска (`law_core.effective_wanted` / `materialise`, ставка
`suspicion_decay_per_day`); писатель блокирует / создаёт строку `region_suspicion`, материализует, прибавляет с
зажимом в `suspicion_max`. Игроку — только текст: `uneasy` «В крае неспокойно» (≥ 20), `alarmed` «Край встревожен»
(≥ 50), `fear` «Край охвачен страхом» (≥ 80); `calm` не показывается (`null`). Смена `suspicion_decay_per_day` в
настройках сначала материализует все строки с `value > 0` по старой ставке.

### Слава и дурная слава (`renown_crud`)
- `add_renown` — единственная точка записи: NPC или нулевая дельта → `skipped`; повтор `event_key` → `duplicate`
  (проверка + UNIQUE); блокировка строки `character_renown`, `new = max(0, old + delta)`, журнал со ступенями до /
  после. Возвращает `RenownResult(duplicate, skipped, value_before, value_after, tier_before, tier_after, change)`;
  `change` (`RenownChange`) — только при смене ступени. Строка славы блокируется последней в транзакции.
- **Источники славы:** задание (internal-эндпоинт, ключ `fame:quest:cq:{id}`, `quests.fame_reward` или
  `fame_quest_default`); **хук в `reputation_crud.apply_reputation`** — автоматическое (не staff) положительное
  изменение репутации в регионе-источнике (без отголосков) даёт `floor(delta × fame_rep_ratio)`, у `guild_delivery` —
  `× fame_guild_ratio` (0), у `quest_complete` — 0 (у задания свой источник); ключ `fame:rep:{idem_key}` (FEAT-200: если не влезает в 191 символ — `fame:rep:sha1:{sha1(idem_key)}`, `reputation_crud.fame_rep_key`, вместо обрезки);
  `ApplyResult.fame_changes`. Публикуют после коммита: npc-status, `POST /characters/internal/reputation/apply`,
  сдача заказа гильдии. Правка staff.
- **Дурная слава:** каждое преступление (`infamy:crime:{crime_id}`), правка staff.
- Слава и дурная слава **не убывают**.

### API (префикс `/characters`)
| Метод и путь | Доступ | Ответ |
|---|---|---|
| `GET /renown/fame-tiers` | без авторизации | `[{code, name, sort_order}]` — ступени славы (для редакторов и легенды) |
| `GET /{character_id}/renown` | JWT + `require_private_access` (владелец или staff с `characters:read`) | `{fame {tier_code, tier_name, progress 0…1, next_tier_name}, rumors {tier_code, tier_name}}` — **без чисел и без списка преступлений**; 404 / 403 |
| `GET /{character_id}/stealth` | JWT + `require_private_access` (владелец или staff с `characters:read`) | **FEAT-201** `StealthPlayerOut` `{stealth (хранимая сумма: очки + снаряжение + еда + перки), subclass_bonus (0 без подкласса скрытности), subclass_name («Ассасин» / «Фокусник» / «Агент» или null), effective (кап от stealth + бонус), reduction_pct («−X % к шансу быть замеченным»), pct_per_point, max_reduction_pct}`; 404 / 403. Только чтение, для строки профиля |
| `GET /{character_id}/public` | публично | + `fame_tier_code`, `fame_tier_name` |
| `GET /economy/regions/{region_id}/card` | публично | + `suspicion {code, label} \| null` в обеих формах |

Админ (префикс `/characters/admin/shadow`):

| Метод и путь | Право | Описание |
|---|---|---|
| `GET /settings` | `reputation:read` | `{settings {все поля shadow_settings}, fame_tiers [{code, sort_order, name, min_value, witness_pct}], infamy_tiers [{code, sort_order, name, min_value}]}` |
| `PUT /settings` | `reputation:settings` | то же тело; 400 с русским текстом: проценты 0…100 и `min ≤ max`, «за очко» 0…10, `reveal_days` 1…30, `suspicion_max` 1…10 000, прибавки подозрения 0…max, спад ≥ 0, пороги `1 ≤ uneasy < alarmed < fear ≤ max`, доли 0…10, `fame_quest_default` и `infamy_min_gain` 0…1000; FEAT-201: `stealth_pct_per_point` 0…10 «Снижение за очко скрытности», `stealth_max_reduction_pct` 0…100 «Предел снижения скрытностью», очки подклассов 0…500 «Скрытность подкласса «Ассасин»: от 0 до 500», `witness_max_pct` ≤ 100; ровно 5 кодов на шкалу, первая ступень с 0, пороги строго растут, имя 1…60, `witness_pct` 0…50 |
| `GET /crimes?status=open\|unwitnessed\|masked\|closed\|reported\|all&region_id=&character_id=&page=1&page_size=20` | `reputation:read` | `{items [{id, character_id, character_name, crime_type, region_id, region_name, location_id, location_name, victim_id, victim_name, status, masked, witness_chance_pct, witness_roll_pct, stealth_reduction_pct (FEAT-201, null = 0), reputation_delta, wanted_points, wanted_floor, reveal_attempts, next_roll_at, reveal_until, created_at, resolved_at, revealed_at}], total}`; по умолчанию `open` (= unwitnessed + masked), `page_size ≤ 50`, неизвестный статус → 422 |
| `POST /crimes/{id}/reveal` | `reputation:manage` | `{reason 3…500, request_id: UUID}` → `{message: "Преступление раскрыто", crime}`; 404 «Преступление не найдено», 409 «Дело уже раскрыто или закрыто»; применяет и уведомляет как проход |
| `POST /crimes/{id}/close` | `reputation:manage` | то же тело → `{message: "Дело закрыто", crime}`; 404 / 409; без уведомления игрока |
| `GET /regions/suspicion` | `reputation:read` | `[{region_id, region_name, value (эффективное), code, label}]` — только регионы с подозрением > 0 |
| `POST /characters/{id}/renown-adjust` | `reputation:manage` | `{scale: fame\|infamy, delta −10 000…10 000 ≠ 0, reason, request_id}` → `{scale, value_before, value_after, tier_before, tier_after, duplicate}`; ключ `renown:staff:{request_id}`; NPC → 400 «У NPC нет славы» |

Internal: `POST /characters/internal/fame/apply` (`X-Internal-Token`; nginx 403 снаружи) — `{character_id ≥ 1, source:
"quest", idempotency_key ≤ 191, points?: 0…1000 (null = fame_quest_default), ref_id?}` → `{applied, duplicate,
tier_changed}`; 404 неизвестный персонаж; NPC → `applied=false`; гонка на UNIQUE → `duplicate=true`. Вызывающий —
locations-service при завершении задания. Рост ступени публикуется после коммита.

Internal (FEAT-228): `POST /characters/internal/infamy/apply` (`X-Internal-Token`; nginx 403 снаружи) — тень
(`character_renown.infamy`) за задание / концовку: `{character_id ≥ 1, points: 1…1000, idempotency_key ≤ 191, ref_id?}`
→ `{applied, duplicate, tier_changed}`; `renown_log` источник `quest`, шкала `infamy`; повтор с тем же ключом
(`infamy:quest:cq:{id}`) → `duplicate=true`, ничего не добавляет; 404 неизвестный персонаж; NPC → `applied=false`;
0 / отрицательное → 422 (тень заданием не уменьшается). Без уведомлений (смена ступени дурной славы молчит, как и
у преступлений). Вызывающий — locations-service при завершении задания.

Internal (FEAT-233): `POST /characters/internal/titles/grant` (`X-Internal-Token`; nginx 403 снаружи; `main.py`) —
титул-награда за задание / концовку: `{character_id ≥ 1, title_id ≥ 1}` → `{granted, already_had, title_name}`.
Идемпотентно: титул уже есть (повтор, выдан вручную, за другое задание) → 200 `already_had=true`, ничего не меняется.
Новый титул выдаётся через `crud.grant_title` (`is_custom`, опыт за титул с книгой опыта — множитель спрашивается
только если у титула есть опыт, запись в журнал персонажа) и игрок получает уведомление «Вы получили новый титул:
…!» (`send_title_unlocked_notification`, сбой уведомления не ломает выдачу). 404 «Титул не найден» / «Персонаж не
найден». Вызывающий — locations-service при завершении задания. Тесты: `app/tests/test_quest_title_grant.py`.

### Уведомления (`law_notify`, после коммита, best effort)
| ws_type | Категория | Текст |
|---|---|---|
| `law_unseen` | progress | «Похоже, никто не видел, что произошло» |
| `law_masked` | progress | «Свидетели видели лишь неизвестного в маске» |
| `law_revealed` | system | «Ваше преступление в крае «{регион}» раскрыто — стража знает, кто это был» (+ ступень репутации / розыска) |
| `fame_tier` | progress | «Ваша слава растёт: теперь вы — «{ступень}»» — только при росте ступени славы; дурная слава молчит |

### Безопасность
Игрокам не уходят числа славы / дурной славы / подозрения, шансы, броски и список дел. Случайность только на сервере;
шанс и бросок хранятся в строке и в `law_log`. Reveal / close идемпотентны за счёт условного UPDATE.

## Скрытность (FEAT-201)

Стат `character_attributes.stealth` (character-attributes-service, миграция `009_add_stealth`) — 11-й первичный,
прокачивается очками и приходит со снаряжения / еды / перков (`items.stealth_modifier`, inventory `035`).
character-service читает его SQL-ом и применяет в трёх местах: бросок свидетелей, бегство от стражи (скрытность +
ловкость), побег из тюрьмы (только скрытность); через снимок на деле — и в раскрытии. **В бою скрытность ничего не
даёт.** Противовеса (внимательности стражи) нет.

- **Бонус подклассов** — очки скрытности из `shadow_settings` (Ассасин 30, Фокусник 30, Агент 20), добавляются к
  хранимому стату **до** капа FEAT-195 в момент расчёта (`law_crud.stealth_info`); в `character_attributes` не
  пишутся и в цифре стата в профиле не видны (видны в строке «−X %» через `GET /{id}/stealth`). Действуют на
  свидетелей, бегство и побег.
- **Миграция `041_stealth`** (revises `040_shadow_renown`; каждый шаг защищён проверкой `information_schema`, повторный
  прогон — no-op):
  - `shadow_settings` + `stealth_pct_per_point` DECIMAL(6,3) 0.500, `stealth_max_reduction_pct` DECIMAL(5,2) 90.00,
    `stealth_assassin_points` / `stealth_trickster_points` / `stealth_agent_points` INT 30 / 30 / 20;
  - удалены `witness_stealth_per_point_pct`, `witness_agent_pct`, `witness_assassin_pct`, `witness_trickster_pct`,
    `witness_mask_pct`;
  - базы 100 / 70 / 40 / 25 и `witness_max_pct` 100 — и умолчания колонок, и существующая строка `id=1`;
  - `law_crimes.stealth_reduction_pct` DECIMAL(5,2) NULL;
  - `law_settings.escape_per_point_pct` по умолчанию 0.300; строка `id=1` поднимается 0.150 → 0.300, только если
    значение заводское (настроенное админом не трогается);
  - откат: возвращает 5 колонок FEAT-199 с их умолчаниями (свои значения теряются), удаляет новые, базы 70/45/25/15
    и максимум 95, удаляет `stealth_reduction_pct`, возвращает 0.150 там, где 0.300.
- **Рассинхрон деплоя.** Если character-service читает скрытность раньше, чем применена миграция атрибутов 009,
  `law_crud.stealth_agility_of` пишет WARNING и считает скрытность 0 (ловкость читается). Любая другая ошибка БД
  пробрасывается — тихих отказов нет. Аналогично `items.is_mask` (inventory 034).
- **Маска** (`items.is_mask`, в интерфейсе «Скрывает личность») — для свидетелей только анонимность, без бонуса к шансу.
  FEAT-203: против стражи на входе маска убирает славу и умножает шанс обнаружения на `detect_mask_factor_pct` (0,75).
- Формулы и примеры — в «Формула свидетелей», «Раскрытие» и разделе «Law» (бегство / побег).

## Стража замечает не всегда (FEAT-203)

Разыскиваемый (или «Вне закона») при входе в локацию с живым стражником попадает на встречу со стражей только при
успешном **броске обнаружения**; иначе он «проскальзывает» — без встречи, без блокировки, без кулдауна.

### Миграция `043_guard_detection` (revises `042_country_prison`; каждый шаг защищён `information_schema`, без ENUM / FK, повторный прогон — no-op)
- `law_settings`: `detect_enabled` TINYINT(1) 1; `detect_base_safe_pct` / `_farm_` / `_dangerous_` / `_dungeon_` /
  `_default_pct` DECIMAL(5,2) 100 / 70 / 40 / 25 / 50 (свои колонки, независимо от баз свидетелей);
  `detect_per_guard_pct` 10; `detect_mask_factor_pct` 75; `detect_min_pct` 5; `detect_max_pct` 100.
- `law_levels.detect_pct` DECIMAL(5,2) 100 — множитель тяжести, %. Засев 60 / 80 / 100 / 120 / 140 (Подозреваемый …
  Враг края) — **только в момент добавления колонки**; повторный прогон правки админа не трогает.
- Откат удаляет 11 колонок (значения теряются).

### Формула (`law_core.detection_chance`, чистая)
```
chance = base(marker)                                  # detection_base_pct: safe/farm/dangerous/dungeon, иначе default
       × (1 + per_guard × (n − 1))                     # n — живые неоглушённые стражники в локации (guards_at)
       × (1 − stealth_reduction)                       # эффективная скрытность (подкласс + кап FEAT-195), shadow_settings
       × (1 + fame_witness_pct)  — только без маски    # ступень славы (renown_tiers.witness_pct)
       × detect_mask_factor      — только в маске      # 0,75; слава под маской не считается (решение PM)
       × level.detect_pct                              # ступень встречи (у «вне закона» — не ниже outlaw_min_level)
clamp(detect_min_pct, detect_max_pct), 2 знака ROUND_HALF_UP
```
Примеры (умолчания): Подозреваемый, поселение, 1 стражник → 60 %; Преступник, 2 стражника, эфф. скрытность 100
(−50 %) → 55 %; Враг края → 140 → 100 %; Враг края в маске, эфф. скрытность 180 (−90 %) → 10,5 %; мелочь → 5 %.
Бросок — `lc.roll_succeeds(chance, law_crud.detection_rng())` (`secrets.SystemRandom`; `detection_rng` — точка
подмены в тестах, по умолчанию `rng()`): заметили, если `roll < chance` (бросок 0…99,99, поэтому 100 % — всегда).

### Путь входа (`law_crud.check_entry` → `EntryResult(encounter, slipped, chance_pct, roll_pct)`)
Пропуски FEAT-198 — в прежнем порядке и **без броска**: NPC, открытая встреча, тюрьма, локация без региона, нет
живого стражника, **кулдаун бегства** (1 ч), розыск 0 и не «вне закона», нет ступени. Затем:
1. `detect_enabled = false` → заметили всегда (поведение FEAT-198), `chance/roll = NULL`;
2. иначе `detection_chance_for` (тип локации, число стражников, скрытность, маска, слава, `level.detect_pct`) и бросок;
3. **не заметили** → запись `law_log` `action='slipped'` (`chance_pct`, `roll_pct`, `wanted_before = wanted_after`,
   `ref_id` = локация, `reason` = source, ключ `law:slip:{cid}:{loc}:{время µs}:{случайный суффикс}` — уникален на
   каждый бросок); встречи, `law_encounter_id` и кулдауна нет;
4. **заметили** → встреча как раньше; строка журнала `encounter` теперь несёт `chance_pct` / `roll_pct`.

Каждый вход — новый бросок; пост в той же локации стражу не проверяет (оба вызывающих проверяют реальную смену
локации). Свиток домой, админский перенос, возврат после бегства — без проверки (как раньше). Телепорт у мастера —
вход, бросок применяется.

### Ответы и уведомление
- `PUT /characters/internal/{id}/update_location` → `{detail, character_id, current_location_id, law_encounter, law_slipped: bool}`.
- `POST /characters/npcs/{npc_id}/teleport` → `TeleportResult` + `law_slipped: bool` (по умолчанию false).
- Игроку только булево — ни шанса, ни броска, ни розыска.
- После коммита перемещения (best-effort) — `law_crud.slip_notice`: `ws_type = law_slipped`, категория `progress`,
  текст «Вы проскользнули мимо стражи в «{локация}»» (без названия — «Вы проскользнули мимо стражи»),
  `ws_data = {character_id, location_id}`. Сбой уведомления перемещение не откатывает.

### Настройки (`GET/PUT /characters/admin/law/settings`, вкладка «Закон», право `reputation:settings`)
10 полей `detect_*` и `levels[].detect_pct` — во входе необязательны (старый клиент сохраняет хранимые значения).
Валидация (`lc.validate`, русские тексты): базы / за стражника / маска / минимум / максимум — 0…100 («Обнаружение
стражей: проценты должны быть от 0 до 100»); минимум ≤ максимума; `detect_pct` ступени — 0…500
(`MAX_DETECT_LEVEL_PCT`, «Заметность ступени розыска: от 0 до 500 %»). Журнал персонажа в админке показывает
действие `slipped` с шансом и броском.

## Патрули стражи (FEAT-204)

Стражник-НПС (`npc_role = 'guard'`) либо стоит на посту (по умолчанию; нет строки = пост), либо патрулирует: по
**маршруту** (упорядоченный список локаций, «по кругу» `loop` или «туда-обратно» `pingpong`) или по **зоне** (район
с поддеревом подрайонов или явный набор локаций; каждый шаг — в случайную соседнюю локацию внутри зоны). Пришедший
патруль проверяет всех разыскиваемых в локации — **в том числе игроков не в сети** — тем же броском обнаружения
FEAT-203. Погони нет (точка расширения `patrol_crud._override_target`, сейчас всегда None).

### Миграция `044_guard_patrols` (revises `043_guard_detection`; каждый шаг защищён `information_schema`, без ENUM / FK, повторный прогон — no-op)
- `guard_patrols` (PK `npc_id`): `mode` VARCHAR(10) `post|route|zone` ('post'), `route_style` `loop|pingpong`
  ('loop'), `zone_kind` `district|locations` ('district'), `zone_district_id` BIGINT NULL, `interval_min` SMALLINT 20
  (5…1440), `jitter_pct` SMALLINT 25 (0…50, ± %), `next_move_at` DATETIME NULL (NULL — не запланирован),
  `route_index` / `route_dir` (+1 / −1), `last_location_id` (откуда пришёл — против возврата назад в зоне),
  `last_moved_at`, `updated_at`, `updated_by_user_id`; индекс `ix_guard_patrols_due (mode, next_move_at)`.
- `guard_patrol_points`: `npc_id`, `kind` `route|zone`, `position`, `location_id`; `uq_guard_patrol_point (npc_id,
  kind, position)`, `ix_guard_patrol_point_loc (location_id)`. Оба списка хранятся независимо от режима (смена режима
  их не теряет).
- `law_settings.patrols_enabled` TINYINT(1) 1 — общий рубильник «Патрули стражи ходят»;
  `law_settings.patrol_encounter_hold_min` INT 30 — сколько минут открытая встреча держит патрульного на месте (0…1440).
- Индекс `ix_law_enc_guard (guard_npc_id, status)` на `law_encounters`.
- Откат удаляет индекс, 2 колонки и обе таблицы (конфиги теряются).

### Чистая математика (`patrol_core.py`)
- `validate(...)` — русские ошибки (активный список проверяется полностью, неактивный — только по размеру): режим,
  порядок обхода, вид зоны, интервал 5…1440, разброс 0…50, id > 0, маршрут 2…30 точек без одинаковых соседних
  (для `loop` — и последняя ≠ первой), зона-набор 2…100 без повторов, у зоны-района район обязателен.
- `next_delay(interval, jitter, u)` = `interval × (1 + jitter × (2u − 1))`, не меньше 1 мин (20 мин ± 25 % = 15–25).
- `route_step` — на своей точке: `loop` → следующая по кругу, `pingpong` → `index + dir` с разворотом на концах;
  стоит на другой точке маршрута → пересинхронизация на её первую позицию; вне маршрута → прыжок на `points[0]`.
  Соседство точек не требуется (админ получает предупреждение).
- `zone_step` — кандидаты = соседи (`LocationNeighbors`, хранятся в обе стороны) ∩ зона − текущая; `last` убирается,
  если есть другой кандидат; кандидатов нет (изолированная локация / стражник вне зоны) → случайная локация зоны ≠
  текущей (`jumped`, лог INFO); в живой зоне < 2 локаций — шага нет.
- `departure_bucket(next_move_at, now, held)`: `held` → `long`; нет расписания → None; осталось ≤ 5 мин (в т.ч.
  просрочено) → `soon`; ≤ 15 → `short`; иначе `long`.

### Шаг патрульного (`patrol_crud.step_guard(db, npc_id, now, force=False)`, коммитит)
Вызывается из `law_pass._guard_patrols` для `due_guards` (`mode IN (route, zone) AND next_move_at <= now`, по
`next_move_at, npc_id`, пачка 200) и админским «Шаг сейчас» (`force=True` — игнорирует расписание, но не блокировки).
1. **Txn A**: строка `guard_patrols` `FOR UPDATE`; нет строки / `post` → `not_patrolling`; не пора и не `force` →
   `not_due` (повтор / второй раннер ничего не делает). Строка стражника `FOR UPDATE`; NPC удалён → его конфиг и
   точки удаляются, `not_patrolling`.
2. **Блокировки** (`blocked_reason`, те же проверки показывает админка): не стражник (`not_guard`), мёртв (`dead`),
   оглушён (`ko`), в активном бою (`battle`), держит открытая встреча (`encounter`: любая `fighting` или `pending`,
   созданная меньше `patrol_encounter_hold_min` минут назад — `law_crud.held_guards` / `guard_held`). Заблокирован →
   шага нет, `next_move_at = now + 2 мин` (`BLOCKED_RETRY`), исход `blocked`.
3. Цель: `_override_target` (погоня, None) → маршрут / зона. Зона-район — `law_facility.prison_location_ids`
   (поддерево); удалённые локации отбрасываются (`Locations`); меньше 2 живых точек → `stayed` (лог WARNING).
   `patrol_rng()` (по умолчанию `law_crud.rng()`) — выбор в зоне и разброс; точка подмены в тестах.
4. `next_move_at = now + next_delay(...)`; цели нет / та же локация → `stayed`. Иначе `UPDATE characters SET
   current_location_id`, `last_location_id`, `route_index/dir`, `last_moved_at`; COMMIT. Строки `law_log` на шаг нет.
5. **Проход по прибытии** (после коммита шага; его сбой шаг не откатывает): игроки `is_npc = 0` в новой локации,
   по id, не больше `PATROL_SWEEP_LIMIT = 200`; **каждый — своя транзакция** (`lock_character` →
   `law_crud.check_patrol_arrival` → COMMIT → уведомление); сбой одного не мешает остальным.

Исход — `StepOutcome(outcome: moved|stayed|blocked|not_patrolling|not_due, blocked_reason, from_location_id,
to_location_id, checked, encounters, slipped)`.

### Проверка прибывшим патрулём (`law_crud.check_patrol_arrival`)
Общее ядро — `law_crud._check` (тело FEAT-203 `check_entry`; `check_entry` не изменился и по-прежнему берёт
`guards[0]`). Сначала пропуски патруля (без броска): не игрок / не в этой локации; любая блокировка активности
(тюрьма, открытая встреча, нокаут, подземелье, сон, чтение); внутри дома (`house_room_id`); в активном бою. Дальше —
FEAT-203 как есть: кулдаун бегства в этой локации, розыск / «вне закона», ступень, бросок с `n = guards_at(...)`
(прибывший патрульный считается вместе со стоящими); `detect_enabled = false` → заметили всегда.
- **Заметили** → встреча `source = 'patrol'` (`lc.SOURCE_PATROL`, входит в `ENTRY_SOURCES`), стражник встречи —
  **прибывший патрульный**, `from_location_id = NULL` (успешное бегство оставляет на месте, защищает кулдаун 1 ч),
  `expires_at = now + encounter_timeout_hours` (24 ч), авторазрешение — прежним проходом. После коммита —
  `encounter_notice`: «Вас заметил патруль стражи в «{локация}». Решите, как поступить, в течение {осталось}»
  (`law_notify.patrol_encounter_message`; без названия — «Вас заметил патруль стражи. …»), `ws_type = law_encounter`,
  категория `system`.
- **Не заметили** → строка `law_log` `slipped` с `reason = 'patrol'`, **без уведомления** (решение PM).
- Каждое прибытие — новый бросок (грейса после проскальзывания нет).
- `encounter_out` (DTO игрока) += `by_patrol: bool`.
- «Драться» после ухода патрульного (удержание 30 мин истекло): прежний `pick_free_guard` — другой свободный
  стражник в локации встречи, иначе исход `guard_gone`. Штраф / сдача / бегство доступны как раньше.

### Подсказка игроку (`GET /characters/npcs/by_location`, публичный)
Каждому НПС добавлено `patrol_departure: 'soon' | 'short' | 'long' | null` (`patrol_crud.departure_hints`, 2 запроса
на весь список): только патрулирующим стражникам (`mode IN (route, zone)`); удерживаемый встречей → `long`; при
выключенном рубильнике — null у всех. Минут игрок не видит. locations-service пробрасывает поле в `client/details`
(`NpcInLocation.patrol_departure`). Фронтенд опрашивает список НПС раз в 60 с.

### Админ-API (`patrol_api.py`, префикс `/characters`; существующие права, без RBAC-миграции)
| Метод | Путь | Право | Описание |
|-------|------|-------|----------|
| GET | `/characters/admin/npcs/{npc_id}/patrol` | `npcs:read` | `PatrolOut`: конфиг (без строки — умолчания: `post`, 20 / 25, пустые списки), `route` / `zone_locations` с названиями, `zone_district_name`, `current_location_*`, `next_move_at`, `last_moved_at`, живой `blocked_reason`, `patrols_enabled`, `warnings` |
| PUT | `/characters/admin/npcs/{npc_id}/patrol` | `npcs:update` | `PatrolIn {mode, route_style?, route_location_ids?, zone_kind?, zone_district_id?, zone_location_ids?, interval_min?, jitter_pct?}` → `PatrolOut` |
| POST | `/characters/admin/npcs/{npc_id}/patrol/step` | `npcs:update` | «Шаг сейчас»: `step_guard(force=True)` → `{outcome, blocked_reason, from_location_id, to_location_id, checked, encounters, slipped, patrol}` |

- 404 «NPC не найден» — не NPC, моб, нет такого. 400 — русские тексты `patrol_core.validate` (несколько — через
  «; »), а также «Патруль доступен только стражникам» (режим ≠ post у не-стражника), «Локация не найдена: {ids}»
  (активный список), «Район не найден», «В районе должно быть хотя бы 2 локации». 422 — неверные типы / списки длиннее
  200. 409 — гонка уникального ключа точек.
- Опущенное поле / список сохраняет хранимое значение; явный `zone_district_id: null` очищает район. Неактивный
  список молча очищается от несуществующих локаций.
- Планирование: `post` → `next_move_at = NULL` (точки сохраняются); смена режима / точек / интервала / разброса или
  отсутствие расписания → `next_move_at = now + next_delay`, `route_index` = позиция текущей локации в маршруте
  (иначе 0), `route_dir = 1`; сохранение без изменений расписание не трогает.
- `warnings` (мягкие): «„A“ и „B“ не соседние — стражник перейдёт напрямую» (соседние точки маршрута; для `loop` из
  3+ точек — и замыкающая пара), «Локации зоны находятся в разных регионах», «Между локациями зоны нет переходов —
  стражник будет перемещаться напрямую».

### Прочие точки
- `PUT /characters/admin/npcs/{id}`: смена роли со `guard` на другую → `patrol_crud.disable_patrol` (`mode = post`,
  `next_move_at = NULL`, точки сохраняются). Перенос НПС админом — ничего (шаг вернёт его на маршрут).
- `DELETE /characters/admin/npcs/{id}`: `patrol_crud.delete_patrol` в той же транзакции (FK нет).
- `GET/PUT /characters/admin/law/settings`: `patrols_enabled`, `patrol_encounter_hold_min` — во входе необязательны
  (старый клиент сохраняет значения); «Сколько патрульный ждёт ответа: от 0 до 1440 мин».
- battle-service не менялся: стражник, ушедший до старта боя, даёт прежний 409 → прежний откат в `pending`.
- Тесты: `tests/test_guard_patrols.py` (мир с таблицей `LocationNeighbors`; точки подмены `patrol_rng`,
  `detection_rng`).

## Фракции — этап 1, ядро (FEAT-205)

Лорные фракции, которые создаёт админ (контракт: `features/FEAT-205-factions-core.md` §3). Модули: `faction_core.py`
(чистые правила: условия вступления, лестница званий, очки/штраф/сгорание), `faction_crud.py` (чтения + потоки игрока
и внутренний хук квеста), `faction_admin_crud.py` (админка), `faction_rewards.py` (outbox наград за звание),
`faction_hooks.py` (диспетчер после коммита + хук повышения уровня), `faction_pass.py` (периодический проход),
`faction_notify.py` (RabbitMQ `general_notifications`, `ws_type=faction`), `faction_api.py` (роутер, подключён до
основного).

### Миграция `045_factions_core` (revises `044_guard_patrols`; шаги защищены `information_schema`)
`factions`, `faction_ranks`, `faction_conditions`, `faction_hostilities` (a_id < b_id), `faction_members` (строка на пару
персонаж-фракция, переживает выход), `faction_applications` (`pending_key` UNIQUE пока заявка висит),
`faction_rank_grants` (UNIQUE персонаж+звание — награда навсегда один раз), `faction_reward_deliveries` (outbox),
`faction_log` (журнал, UNIQUE(event_key, faction_id) — идемпотентность), `faction_settings` (строка id=1: 3 д / 7 д /
50 % / 50 % / 24 ч + `pass_last_run_at`). FK на `characters` — ON DELETE CASCADE. Без ENUM.

### Правила
- Условия вступления (И): `region_reputation`, `fame`/`infamy` (по ступеням, числа не раскрываются), `level`, `class`,
  `subclass`, `race`, `quest` (только неповторяемые), `not_in_faction`; непримиримая пара — неявное условие. Тайная
  фракция игроку не называется («Не состоит в некоторых тайных организациях»). Подкласс в тексте условия — название из `tree_nodes` (`subclass_choice`), без него — ключ.
- Звания: низшее — вступительное (без условий); повышение автоматическое (очки/уровень/квест), без понижения.
- Очки ≥ 0; прирост за квест снимает `hostile_penalty_pct` % у каждой враждебной фракции, где персонаж активен.
  Ручное начисление админом штраф не вызывает.
- Выход/исключение: сгорает `leave_burn_pct` %, повторно — через `rejoin_cooldown_days`; звание при возвращении
  пересчитывается с вступительного, награды повторно не выдаются.

### Награды (outbox)
Грант + строки выдачи пишутся в транзакции повышения; после коммита `deliver_pending`: `xp` (атомарно с отметкой
`done`, затем `check_and_update_level`), `title` (`crud.grant_title`), `item` (HTTP в inventory; неоднозначная ошибка —
`failed`/`uncertain`, без авто-повтора, кнопка «Повторить» в админке), `voucher` (HTTP
`POST /locations/houses/internal/vouchers`, идемпотентно по `source_key`). Хук повышения уровня в
`crud.check_and_update_level` (несмертельный) перепроверяет звания; во время выдачи только записывает (ContextVar),
рекурсии нет.

### Периодический проход (`econ_scheduler.run_faction_pass`, раз в 5 мин, claim по `faction_settings`)
Предупреждение → снятие → исключение через `warning_days`; повтор выдачи наград и «зависших» `sending`.

### API (префикс `/characters`)
Игрок: `GET factions/catalog?character_id=`, `GET factions/{fid}/public`, `GET {cid}/factions` (приватно),
`GET {cid}/factions/history`, `GET {cid}/factions/public`, `POST {cid}/factions/{fid}/join|apply|leave`,
`DELETE {cid}/factions/applications/{aid}`. Админ (`factions:read/edit/delete/manage/settings`):
`/admin/factions[...]` — CRUD фракций/званий/условий/враждебности, заявки, участники (очки/исключение), карточка
персонажа, повтор выдачи, настройки. Внутренний: `POST /internal/factions/quest-completed` (идемпотентно по `cq_id`).

## Фракции — этап 2, экономика фракций (FEAT-206)

Контракт: `features/FEAT-206-faction-economy.md` §3. Модули: `faction_econ.py` (чистая математика: параметры шаблонов
с белым списком и границами, богатство 0–100 и слова, план шага тика, очки за пожертвования, цена интенданта),
`faction_econ_crud.py` (строки экономики, очередь долгов, пожертвования, шаг тика, админка экономики/шаблонов),
`faction_qm_crud.py` (интендант: probe/просмотр/покупка, outbox выдачи предметов, возвраты, админка интендантов и
ассортимента). Роуты — в `faction_api.py`.

### Общая книга (копии `econ_core.py` ×4 + `tests/econ_contract_cases.py` ×4)
Новый тип счёта `faction_treasury` (ref_id = `factions.id`, в `REF_KINDS`; НЕ отрицательный, НЕ источник налога, НЕ
источник денег), `AccountRef.faction(fid)`, имя — `SELECT name FROM factions`. Операции `FACTION_OP_TYPES` (все без
налога, без комментария, не трогают эмиссию/корректировки):
`faction_tick` (шаг тика: кошелёк/казна края → фракция; фракция → кошелёк жалованье и закупки; фракция → персонажи
выплаты долгов), `faction_donation` (персонаж → фракция), `faction_qm_sale` (персонаж → фракция), `faction_qm_refund`
(фракция → персонаж), `faction_payout` (фракция → персонажи, очередь долгов). Стартовый капитал — существующий
`admin_emission` (`EMISSION_TARGET_KINDS` включает `faction_treasury`); корректировка админом разрешена. В сводке
(`GET /admin/economy/summary`) — итог `totals.factions`. Боевой пропуск: марки за звания/возвраты — «заработано»,
пожертвования и покупки у интенданта — «потрачено» (`LEDGER_EXCLUDED_OP_TYPES` не менялся).

### Миграция `046_faction_economy` (revises `045_factions_core`; шаги защищены `information_schema`, без ENUM)
- `faction_ranks` + `reward_marks` (0..1 000 000), `qm_discount_pct` (0..50);
- `faction_settings` + `donation_marks_per_point` (10; на проде с FEAT-226 выставлено 1 через админку), `donation_points_daily_cap` (50), `econ_enabled` (1),
  `econ_purse_share_pct` (2), `econ_treasury_share_pct` (1), `members_leave_pct` (5), `members_grow_pct` (1),
  `qm_take_share_pct` (5);
- `faction_econ_templates` (сид: `order` «Орден», `merchants_guild` «Гильдия торговцев», `dark_guild` «Тёмная
  гильдия», `temple` «Храм», `academy` «Академия»; `params` JSON, дробные — строками);
- `faction_economy` (1:1 с `factions`, бэкфилл; шаблон + `overrides`, участники + дробный остаток, границы,
  `payout_seq`, `last_run_id` и последние цифры шага), `faction_econ_history` (UNIQUE run+фракция),
  `faction_debts` (очередь выплат: `rank:g<grant>` / `refund:p<purchase>`, UNIQUE `source_key`),
  `faction_donation_days` (PK персонаж+фракция+день UTC), `faction_quartermasters` (NPC ↔ фракция),
  `faction_qm_items` (ассортимент, UNIQUE фракция+предмет, `min_rank_id` RESTRICT), `faction_qm_purchases`
  (журнал + outbox выдачи, UNIQUE `op_key`).
Удаление звания из ассортимента → 409; удаление фракции с деньгами в казне или с любым долгом → 409.

### Правила (`faction_econ.py`)
- Параметры: код ← `template.params` ← `overrides` (неизвестный ключ/выход за границы → 422 при записи; битое
  хранимое значение игнорируется с предупреждением).
- Богатство `clamp(0..100, round(50 × казна / норма))`, норма = `max(1, участники × norm_per_member)`; слова:
  ≥75 «Процветает», 40–74 «Держится», 15–39 «В затруднении», <15 «Бедствует». Игроку — только слова (у тайной
  фракции — только участникам), числа — только админке.
- Шаг: взносы + доход по профилю (`members_purse` / `income_share` — из кошелька края штаба, `treasury_share` — из
  положительной казны края) ограничены долей края на все фракции (`econ_purse_share_pct` / `econ_treasury_share_pct`,
  делится пропорционально желаниям) и балансом → жалованье → долги FIFO (частично) → закупки интенданта с рынка края
  штаба (только товары рынка; бюджет `floor(max(0, доступно − 0.5×норма) × qm_budget_share)`, цена — оптовая,
  деньги — в кошелёк жителей, товар — из запаса края, не больше `qm_take_share_pct` % запаса группы) → участники
  (недоплата жалованья: до −`members_leave_pct` %, богатство ≥ 50: до +`members_grow_pct` %, дробный остаток копится,
  границы `members_min..members_max`).

### Шаг в 6-часовом тике (`econ_tick._faction_econ_pass`, после чеканки, до банков)
Тикают: глобальный переключатель включён, фракция активна, экономика фракции включена, шаблон выбран, штаб задан и
лежит в симулируемом крае. Одна транзакция на фракцию: `econ_regions(штаб)` → товары края (по коду группы) →
`faction_economy` (пропуск, если `last_run_id` = этот прогон) → строки ассортимента → открытые долги → одна операция
`faction_tick` (ключ `faction_tick:<run>:f<fid>`) → запасы, долги, строка экономики, история → COMMIT.
`DuplicateOperation` → пропуск; иная ошибка → откат только этой фракции, «фракции — ошибка: …» в ошибке прогона.
Скрытая фракция / без штаба / без шаблона не тикает, но пожертвования, продажи интенданта и выплаты долгов работают.

Глобальный порядок блокировок: `econ_regions → econ_region_goods → econ_region_events → econ_caravans →
econ_guild_orders → econ_guild_xp_days → econ_mint_seasons → npc_shop_items → econ_banks → bank_deposits → bank_loans →
faction_members → faction_economy → faction_qm_items → faction_debts → faction_donation_days → faction_qm_purchases →
character_inventory → characters → econ_accounts → character_attributes`. Каждое списание с казны фракции сначала
блокирует `faction_economy` (сериализация с тиком и выплатами). HTTP внутри транзакций нет.

### Очередь долгов (марки за звания)
`grant_rank` при `reward_marks > 0` пишет строку `faction_debts` (один раз за грант, задним числом не платим).
`settle_debts` (своя транзакция: `faction_economy` FOR UPDATE → открытые долги по id → одна `faction_payout`, ключ
`faction_payout:f<fid>:s<payout_seq+1>`) вызывается после коммита: после повышения (`deliver_pending`), пожертвования,
покупки, «Заполнить по шаблону», эмиссии в казну фракции, в 5-минутном проходе и внутри шага тика. Долг переживает
выход/исключение/скрытие фракции. Уведомления: «записаны в долг» (один раз), «выплатила долг» (если было
уведомление о долге); частичные выплаты молча.

### Пожертвования (`POST /characters/{cid}/factions/{fid}/donate`, владелец, активный участник)
`{amount 1..1 000 000, request_id}`; ключ `faction_donation:c<cid>:<request_id>` (повтор → 409 «Это пожертвование уже
выполнено»), нехватка → 400. Очки: `floor((марки за день) / donation_marks_per_point)`, не больше дневного лимита
(UTC-день); марки сверх лимита просто идут в казну. Очки считаются заработанными: штраф враждебным фракциям как за
квест. В журнале — событие `donation`. Порядок в транзакции: участники → строка дня → очки/журнал → проверка званий
(новая строка `faction_debts` за звание с марками) → проводка `faction_donation` **последней** (блокирует
`characters` → счета); нехватка марок откатывает всё.

### Интендант (`faction_qm_crud.py`)
Привязка — `faction_quartermasters`; роль `quartermaster` — только видимая метка. Не торговец `npc_shop_items`.
- `GET /characters/factions/quartermaster/npc/{npc_id}/probe?character_id=` → `none | silent | open`.
- `GET /characters/factions/quartermaster/npc/{npc_id}?character_id=` — владелец, NPC привязан (404); не-участник
  тайной фракции → 403 «Этот человек с вами не разговаривает», если роль NPC «Интендант» (probe = `silent`), иначе
  ровно ответ обычного NPC — 404 «Интендант не найден» (probe = `none`); эта проверка идёт до «жив» (409), «та же
  локация» (400) и блокировки активности, чтобы ответ не выдавал тайного интенданта. Так же отвечает `…/buy`.
- `POST …/buy {character_id, qm_item_id, quantity 1..99, request_id}` — + блокировка активности, диалоговый гейт
  FEAT-145; одна транзакция: участник → строка ассортимента → списание запаса → покупка `pending` → `faction_qm_sale`
  (проводка последней);
  после коммита выдача через inventory (claim до HTTP; неоднозначная ошибка → `failed`/`uncertain`; 5 явных неудач →
  авто-возврат; возврат при пустой казне → долг `refund`).

### Админка (`factions:read` / `factions:economy`; «Заполнить» — ещё и `economy:emit`)
`GET/PUT /admin/factions/{fid}/economy` (PUT частичный: не переданные поля, в том числе `template_code` /
`overrides`, сохраняются; явный `null` очищает), `POST …/economy/fill` (повторный клик — в том числе одновременный
двойной — эмитирует 0),
`GET …/economy/history`, `GET …/economy/operations`, `GET /admin/factions/{fid}/debts`,
`GET/POST/PUT/DELETE /admin/factions/econ-templates[/{code}]`, `GET/PUT /admin/factions/{fid}/quartermasters`,
`GET/POST /admin/factions/{fid}/qm-items`, `PUT/DELETE /admin/factions/qm-items/{id}` (предмет вне рынка с нормой
запаса → 422), `GET /admin/factions/{fid}/qm-purchases`, `POST /admin/factions/qm-purchases/{id}/retry|refund`;
настройки и звания — новые поля в существующих эндпоинтах; карточка персонажа — `debts`, `qm_purchases`.


## Фракции — этап 3: территории, пассивки, враги, запрет (FEAT-207)

Контракт: `features/FEAT-207-factions-territory-crime.md` §3. Модули: `faction_core.py` (чистые правила: решение о
доступе и тексты, словарь ключей пассивок и валидация, суммирование пассивок, очки за победы), `faction_territory.py`
(правила доступа, ворота перемещения, внутренние проверки для данжей, выдворение, чтение «вне закона»),
`faction_kills.py` (пассивки для боя, колбэк конца боя → очки, админка врагов и краёв вне закона), `faction_items.py`
(пожертвование предметов, склад фракции, цены края штаба), `faction_econ.py` / `faction_econ_crud.py` (продажа склада
в шаге тика). `econ_core.py` ×4 не менялся.

### Миграция `047_faction_territory` (revises `046_faction_economy`; шаги защищены `information_schema`, без ENUM)
- `faction_access_rules` (kind `location|dungeon`, target_id, faction_id CASCADE, `min_rank_id` RESTRICT; UNIQUE
  kind+target — одна фракция на территорию);
- `faction_ranks` + `passive_name`, `passive_description`, `passive_modifiers` (JSON `{ключ: int}`);
- `faction_enemies` (kind `mob` = шаблон моба / `npc` = конкретный NPC (не моб) / `hostile` = открытые участники
  враждебных фракций, points 1..10000; UNIQUE фракция+kind+ref), `factions.kill_points_daily_cap` (NULL = общий),
  `faction_donation_days.kill_points` (свой дневной счётчик), `faction_pvp_kills` (правило «тот же противник — раз в N ч»);
- `faction_outlaw_regions` (фракция+край, `level_code` — уровень шкалы закона);
- `faction_item_stock` (PK фракция+предмет — пожертвованные предметы до продажи);
- `faction_settings` + `kill_points_daily_cap` (50), `pvp_kill_repeat_hours` (24), `outlaw_check_cooldown_hours` (24),
  `econ_item_sale_share_pct` (2); `faction_economy.last_item_sales`, `faction_econ_history.item_sales` / `items_sold`.
Удаление звания, которое стоит условием доступа к территории → 409; удаление фракции, у которой на складе остались
предметы → 409 (правила/враги/края/склад удаляются вместе с фракцией). Новых прав нет (`factions:read|edit|settings`).

### Закрытые локации и данжи
- Решение (`faction_core.access_decision`): нет правила или фракция **скрыта** → открыто; активный участник
  (и звание ≥ нужного, если задано) → проходит («Территория фракции «X»»); иначе закрыто. Тайная фракция не называется
  не-участникам: метка «Закрыто», отказ «Сюда вас не пускают». Тексты: «Вход только для членов фракции «X»», «Нужно
  звание «Y» во фракции «X»». NPC (патрули, стража) не проверяются. Обхода для админов нет.
- Авторитетная проверка: `PUT /characters/internal/{id}/update_location` → 409 с текстом (locations-service отдаёт его
  игроку); мастер телепорта → 403 до списания платы, в списке направлений — `locked_reason`. Принудительные переносы
  (админ, тюрьма, возврат после бегства, свиток дома, возврат из данжа) не проверяются — их догоняет выдворение.
- Выдворение (`faction_territory.eject`): соседняя открытая локация (по возрастанию id) → штаб фракции правила →
  пост стражи края; персонаж в бою / в забеге / под любой блокировкой активности пропускается и повторяется в
  5-минутном проходе (`faction_pass.run_pass`, шаг 3). После коммита — сразу после выхода, исключения админом и
  сохранения правила на локацию. Запись в журнал персонажа (`faction_eject`) и в журнал фракции `ejected` (только если
  у персонажа есть строка членства — не раскрываем тайную фракцию), уведомление «Вас выдворили из «A» в «B»: …».

### Пассивки званий (только в бою)
Набор модификаторов звания (≤10 ключей, значения −100..100, не 0; ключи — 5 боевых первичных, урон, уклонение,
сопротивление эффектам, 12 `res_*`, крит. шанс/урон, 12 `vul_*`). Действуют накопительно: все звания лестницы до
текущего включительно, всех активных членств (в том числе скрытых фракций). battle-service на старте боя берёт сумму
`GET /characters/internal/factions/{cid}/passive-modifiers` и вшивает в снимок атрибутов; в `character_attributes`
ничего не пишется (в профиле не видны, на скрытность не влияют).

### Очки за победы над врагами (`POST /characters/internal/factions/battle-result`)
battle-service после каждого боя с победителем шлёт `{battle_id, battle_type, winner_team, participants[{character_id,
team, alive, mob_template_id}]}` (3 попытки). Победители — игроки команды-победителя (живые и павшие); побеждённые —
все из других команд. Враги фракции A: мобы шаблона из списка, NPC из списка, в `pvp_death` / `pvp_attack` (не
тренировочные) — открытые участники фракций, враждебных A (тайные не считаются), не чаще раза в
`pvp_kill_repeat_hours` за одного противника. Дневной лимит (UTC) — `factions.kill_points_daily_cap` или общий;
штраф враждебным фракциям — как за любые очки. Идемпотентно: ключ `faction:kill:b<battle>:c<cid>` в `faction_log`.
Одна транзакция на победителя: участники → строки дня → `faction_pvp_kills` (+ гранты званий). Журнал «Победа над
врагами фракции «X»: +N очков» (жертвы не называются); 0 из-за лимита — запись «лимит на сегодня исчерпан» без
уведомления.

### Членство как преступление (`law_crud._check`)
Если у персонажа есть активное членство во фракции, объявленной вне закона в этом крае, и за последние
`outlaw_check_cooldown_hours` не было правонарушения `faction_membership` в этом крае: открытый участник узнаётся
стражей без броска, тайный — только при удачном броске обнаружения (скрытность FEAT-201; проскользнул → ничего).
Правонарушение `faction_membership` (без id/имени фракции; минимальный прирост слухов, как у любого
правонарушения) поднимает розыск до порога выбранного уровня, дальше — обычная встреча со стражей / тюрьма страны.
Работает при входе, телепорте и патрулях; фильтр патрулей (`patrol_crud._SQL_SUSPECTS`) включает таких участников
даже без розыска. Чтение недоступно → проверка членства пропускается (ход не ломается).

### Пожертвование предметов (`GET/POST /characters/{cid}/factions/{fid}/donate-items`, владелец, активный участник)
Только если экономика фракции тикает (иначе 409 «Фракция сейчас не принимает предметы: <причина>»). Принимаются
только обычные стопки (без заточки, камней, прочности), не квестовые, торгуемые на рынке края штаба; ценность —
оптовая цена края штаба × количество; марки-эквивалент идут в ту же строку дня, что и пожертвование марок (тот же
курс и лимит 50 очков). `request_id` — идемпотентность (`faction:donate_items:c<cid>:<id>`, повтор → 409). Денег при
сдаче нет: предметы уходят со склада персонажа (прямые записи в `character_inventory`) в `faction_item_stock`.
Порядок блокировок: участники → склад фракции → строка дня → инвентарь. В шаге тика склад продаётся на рынок края
штаба (доля `econ_item_sale_share_pct` кошелька жителей на все фракции края, делится по стоимости складов) — нога
`purse(штаб) → фракция` той же операции `faction_tick`; единицы товара возвращаются в запас края. Нельзя продать
сейчас — строка остаётся (видна в админке экономики: `item_stock`).

Глобальный порядок блокировок (заменяет этап 2): `econ_regions → econ_region_goods → econ_region_events →
econ_caravans → econ_guild_orders → econ_guild_xp_days → econ_mint_seasons → npc_shop_items → econ_banks →
bank_deposits → bank_loans → faction_members → faction_economy → faction_qm_items → faction_item_stock →
faction_debts → faction_donation_days → faction_pvp_kills → faction_qm_purchases → character_inventory → characters
→ econ_accounts → character_attributes`. Пути закона (`update_location`, патрули) блокируют `characters` первыми и
таблицы фракций только читают.

### API (префикс `/characters`)
- Внутренние (`X-Internal-Token`): `POST /internal/factions/access/check` `{kind, target_id, character_ids ≤20}` →
  `{rule, allowed, failed_character_ids, detail}`; `POST /internal/factions/access/labels` `{kind, target_ids ≤200,
  character_id, user_id}` → `{items[{target_id, access_label, access_allowed}]}` (с учётом зрителя — только если
  персонаж принадлежит `user_id`); `GET /internal/factions/{cid}/passive-modifiers` → `{modifiers}`;
  `POST /internal/factions/battle-result`.
- Игрок: `GET /{cid}/factions` (+ у активных членств `passives`, `outlaw_regions`, в `donation` —
  `items_enabled` / `items_disabled_reason`; сверху — `passive_total`), каталог и `GET /factions/{fid}/public`
  (+ у званий `passive`, у фракции `outlaw_regions`), `GET|POST /{cid}/factions/{fid}/donate-items`.
- Админ: `GET|PUT|DELETE /admin/factions/access/{kind}/{target_id}` (read / edit), `GET /admin/factions/{fid}/territory`,
  `GET|PUT /admin/factions/{fid}/enemies` (`{enemies[{kind, ref_id, points}] ≤50, kill_points_daily_cap}`),
  `GET|PUT /admin/factions/{fid}/outlaw-regions` (`{regions[{region_id, level_code}] ≤50}`); звания — поля пассивки;
  настройки — 4 новых поля; экономика — `item_stock`, `last.item_sales`, история — `item_sales` / `items_sold`.

## Админка НПС: фильтр по стране/региону и «Готов» (FEAT-209)

| Метод | Путь | Права | Описание |
|-------|------|-------|----------|
| GET | `/characters/admin/npcs` | `npcs:read` | Список НПС (без мобов): `q, npc_role, location_id, npc_status, page, page_size ≤100` + FEAT-209 `country_id ≥1`, `region_id ≥1`, `ready` (bool). `NpcListItem` дополнен `location_name` (FEAT-208) и `npc_ready`, `npc_ready_at`, `npc_ready_by` |
| GET | `/characters/admin/npcs/{id}` | `npcs:read` | Детали НПС; FEAT-209 — те же три ключа `npc_ready*` |
| PUT | `/characters/admin/npcs/{id}/ready` | `npcs:update` | `NpcReadyUpdate {ready: bool}` (лишние поля → 422) → `NpcReadyResponse {id, npc_ready, npc_ready_at, npc_ready_by}`. Моб / не-НПС / нет такого → 404 «NPC не найден». Идемпотентно: повторное `true` сохраняет исходные «кто/когда»; `true` ставит `at = utcnow()`, `by = username` админа; `false` обнуляет все три |

**Гео-фильтр.** `region_id` (при заданной `country_id` — только если регион принадлежит этой стране, иначе пустой
ответ) или все регионы страны (`reputation_crud.country_region_ids`). Локации — `reputation_crud.region_location_ids`
(`SQL_REGION_LOCATION_IDS`): рекурсивный CTE «сверху вниз», зеркальный `econ_core.SQL_RESOLVE_LOCATION` — локация
входит, если её `COALESCE(Districts.region_id, Locations.region_id)` в наборе; дочерние по `parent_id` без своего
региона наследуют (глубина ≤ `LOCATION_PARENT_DEPTH`), дочерняя со своим другим регионом — нет. Вложенные районы
рекурсии не требуют (у каждого района свой `region_id`). Нет регионов / локаций → `{items: [], total: 0}`; НПС без
локации при гео-фильтре не попадают. Все фильтры сочетаются между собой и с пагинацией.

**Отметка «Готов»** (миграция `048_npc_admin_ready`) видна только в этих админских ответах; публичные схемы НПС
перечисляют поля явно и её не содержат.
Разрешение гео-области вынесено в `reputation_crud.admin_geo_location_ids(db, country_id, region_id)` (FEAT-210):
`None` — фильтра нет, `[]` — пустая область; им же пользуется список шаблонов мобов.

## Админка мобов: фильтр по стране/региону, спавны и «Готов» (FEAT-210)

| Метод | Путь | Права | Описание |
|-------|------|-------|----------|
| GET | `/characters/admin/mob-templates` | `mobs:manage` | `q, tier, page, page_size ≤100` + FEAT-210 `country_id ≥1`, `region_id ≥1`, `ready` (bool). `MobTemplateResponse` дополнен `spawn_count` (число строк `location_mob_spawns` шаблона, включённых и нет; один сгруппированный запрос по странице) и `admin_ready`, `admin_ready_at`, `admin_ready_by` |
| GET | `/characters/admin/mob-templates/{id}` | `mobs:manage` | Детали; FEAT-210 — те же три ключа `admin_ready*` |
| PUT | `/characters/admin/mob-templates/{id}/ready` | `mobs:manage` | `NpcReadyUpdate {ready: bool}` (лишние поля → 422) → `MobReadyResponse {id, admin_ready, admin_ready_at, admin_ready_by}`. Нет шаблона → 404 «Шаблон моба не найден». Идемпотентность — как у НПС |
| PUT | `/characters/admin/mob-templates/{id}/loot` | `mobs:manage` | ⚠️ **Заменяет лут-таблицу целиком** (`crud.replace_mob_loot`): строки, которых нет в теле, удаляются. Чтобы дописать добычу — сначала `GET` шаблона, добавить строки к существующим и отправить всё (FEAT-276, заметка для массовой заливки). Так же целиком работает `PUT …/spawns` |

**Гео-фильтр** — та же семантика, что у НПС (`admin_geo_location_ids`), но по местам спавна: шаблон попадает, если
хоть одна его строка `location_mob_spawns` (в т.ч. выключенная) стоит в локации области
(`mob_templates.id IN (SELECT mob_template_id FROM location_mob_spawns WHERE location_id IN …)`). Шаблоны без спавнов
при гео-фильтре не попадают. Фильтры сочетаются с `q`, `tier` и пагинацией (`crud.get_mob_templates`).

**Отметка «Готов»** (миграция `049_mob_admin_ready`) не входит в `MobTemplateCreate`/`MobTemplateUpdate` (обычное
сохранение её не трогает) и не попадает в публичные ответы (`/mobs/by_location` → `MobInLocation` и др.).

## Физические караваны — этап 1: дороги и движение (FEAT-211)

Часть караванов NPC (FEAT-192) едет **по локациям**. Модули: чистые `app/caravan_route.py` (BFS по графу,
торговые ворота) и хелперы в `app/econ_caravan.py` (`choose_physical`, `guard_count`, `guard_multiplier`,
`remaining_payout`, `refund_split`, `stolen`, `bale_count`, `split_loot`, `physical_roll`); БД —
`app/economy_caravan_crud.py` (`RoutePlanner`, `deliver_physical`, удержание, админ-чтения); проход —
`app/caravan_pass.py`; админ-роутер — `app/caravan_api.py` (подключён после экономического).

### Выбор и маршрут (3.2)

- **Торговые ворота края** = `econ_regions.trade_gate_location_id` (переопределение админом) иначе
  `Regions.jail_location_id` (отделение стражи) иначе нет.
- **Граф** — `LocationNeighbors` (обе стороны, межрегиональные стрелки включены), грузится один раз за проход тика;
  через локации `marker_type='dungeon'` не ходят (концы маршрута — можно). Кратчайший путь по числу переходов, соседи
  по возрастанию id (детерминированно); длиннее `caravan_route_max_steps` → «нет дороги».
- **Правило** (после `clamp_dispatch`): выключено / нет дороги / на дорогах уже `caravan_physical_max_active` →
  абстрактный; `value ≥ caravan_physical_min_value` или межстрановой → физический; иначе — при
  `u < caravan_physical_small_chance`, `u` = sha256 от `(run, from, to, group)` (стабилен при возобновлении прогона).
  Ошибка построения планировщика → все караваны прогона абстрактные (тик не падает).
- Физическая строка: `is_physical=1`, `route` (JSON id локаций, ≥ 2), `route_index=0`, `current_location_id`,
  `next_move_at = now + caravan_step_minutes ± 25 %` (`patrol_core.next_delay`), `guard_count`. `travel_runs/runs_left`
  пишутся, но для физических не используются; фаза прибытия тика (`advance_and_finish`, `finish`) их не трогает.

### Проход `caravan_pass` (3.3)

Из `econ_scheduler.run_scheduled_once` — после прохода фракций, до тика. Захват
`econ_sim_settings.caravan_pass_last_run_at` (раз в 55 с); пропускается, когда тик экономики выключен в БД. Шаги (каждый
— своими короткими транзакциями, пачки по 200):
1–3. Рейдовые шаги из `caravan_raid_crud` (см. «Налёты на караваны» ниже): `expire_stale_raids`,
`poll_raid_battles`, `raid_followups`.
4. Шаг: блокируется только строка каравана; **удержан** → `hold_started_at` (один раз) и ждёт; иначе `route_index+1`;
   последняя точка → `arrived_at`.
5. Доставка прибывших — `deliver_physical` (порядок блокировок как у `finish`, без логики run-id); пропускается целиком,
   пока прогон экономики в статусе `running`. Доезжают `units − stolen_units`; деньги — остаток эскроу
   `R = paid − raid_paid`: пошлина `floor(duty × R / (value + duty))` (полная без налёта), продавцу остальное
   (`caravan_delivery`, ключ `:done`, метаданные `physical, stolen_units, raid_paid`). Край назначения исчез / вышел из
   экономики → отмена (`caravan_cancel`, `:back`): товар назад, возврат `R` пропорционально плательщикам.

### Удержание (3.4)

Не двигается, пока: налёт `starting`/`fighting`; или (только без налёта и внутри окна `hold_started_at +
caravan_post_hold_max_min`, одно на весь маршрут) открыт гейт locations-service `action_gates(action_type='caravan',
target_ref=<id>, location_id=<текущая>, status='open')` либо висит `post_gate_requests(status='pending')` в этой локации
с `{"action_type":"caravan","targets":[…id…]}`.

### Видимость, инварианты

- Карточка края (`card_caravans`) — только `is_physical = 0`: физические не видны ни в пути, ни после доставки.
- Подинвариант эскроу: `escrow = Σ (paid_purse + paid_treasury − raid_paid)` караванов в пути. «В пути» для
  планировщика и гильдии — `SUM(units − stolen_units)`.
- Новая операция ledger `caravan_raid` (`caravan_escrow → character`, без налога) — в `CARAVAN_OP_TYPES`
  (копии `econ_core.py` / контрактных кейсов во всех 4 сервисах). Действие репутации `caravan_attack` — `has_source=1`.

### Миграция `050_physical_caravans`

`econ_caravans` + `is_physical, route, route_index, current_location_id, next_move_at, arrived_at, hold_started_at,
guard_count, stolen_units, raid_paid` (индексы `ix_econ_caravans_move`, `ix_econ_caravans_loc`); новые таблицы
`econ_caravan_raids` (UNIQUE `caravan_id`), `econ_caravan_raid_shares` (UNIQUE `raid_id, character_id`),
`econ_caravan_guard_templates` (FK `mob_templates` ON DELETE CASCADE), `econ_fences`; `econ_regions.
trade_gate_location_id`; `econ_sim_settings.caravan_pass_last_run_at`; `reputation_actions.has_source=1` для
`caravan_attack`. Всё с проверками information_schema; откат удаляет всё (налётные деньги в пути сломали бы
подинвариант — до беты допустимо).

### Параметры (JSON `econ_sim_settings.params`, входят в карточку караванов `overview.params`)

`caravan_physical_enabled` (1), `caravan_physical_min_value` (1000), `caravan_physical_small_chance` (0.1),
`caravan_physical_max_active` (30), `caravan_step_minutes` (18, 5…120), `caravan_route_max_steps` (40),
`caravan_post_hold_max_min` (120), `caravan_raid_battle_max_hours` (48), `caravan_raid_marks_share` (0.2),
`caravan_raid_goods_share` (0.3), `caravan_guard_count_base` (2), `caravan_guard_value_per_extra` (1000),
`caravan_guard_count_max` (5), `caravan_guard_mult_per_1000` (0.1), `caravan_guard_mult_max` (2.0),
`caravan_guard_mult_dangerous` (1.25), `caravan_rep_trade_share` (0.5), `fence_purse_share` (0.1). Диапазоны —
`schemas.ECON_SIM_PARAM_BOUNDS`.

### Админ API (A4–A9)

| Метод | Путь | Права | Описание |
|-------|------|-------|----------|
| GET | `/characters/admin/economy/caravans` | `economy:read` | + `kind=all\|physical\|abstract`; элементы + `is_physical, current_location_id/name, route_index, route_len, next_move_at, arrived_at, hold_started_at, guard_count, stolen_units, raid_paid, raid_status` |
| GET | `/characters/admin/economy/caravans/{id}` | `economy:read` | элемент A4 + `route [{index, location_id, name, region_id, region_name}]`, `held_by` (`post`/`raid`/null), `raid` (участники, добыча, охрана) или null; нет → 404 «Караван не найден» |
| GET | `/characters/admin/economy/caravans/roads` | `economy:read` | ворота участвующих краёв (`station / override / gate`, `gate_source`) + `no_road` по парам (своя страна + разрешённые пары) с причиной `no_gate / no_path / too_long` |
| PUT | `/characters/admin/economy/caravans/gates/{region_id}` | `economy:settings` | `{location_id: int\|null}` → элемент края; 404 «Край не найден», 400 «Локация не принадлежит этому краю» / «Подземелье не может быть торговыми воротами» |
| GET | `/characters/admin/economy/caravans/guards` | `economy:read` | пул шаблонов охраны `{templates: [{mob_template_id, name, level}]}` |
| PUT | `/characters/admin/economy/caravans/guards` | `economy:settings` | `{mob_template_ids}` (≤ 20, без повторов → 422) — заменяет пул; 400 «Шаблон моба не найден: N» |

`crud.despawn_dungeon_mobs(db, ids)` — тело `POST /internal/despawn-dungeon-mobs`, вынесено для уборки охраны
караванов (поведение эндпоинта не изменилось).

## Налёты на караваны — этап 2 (FEAT-211, 3.6 / 3.8)

Модули: `app/caravan_raid_crud.py` (вся логика), эндпоинты — в `app/caravan_api.py`, клиент боя —
`battle_client.create_caravan_raid_battle` (`POST /battles/internal/caravan-raid`), последствия —
`shadow_crud.caravan_raid_consequences`.

| Метод | Путь | Доступ | Описание |
|-------|------|--------|----------|
| GET | `/characters/caravans/here?character_id=` | JWT, владелец | A1: физические караваны в пути в **своей** локации персонажа (параметра локации нет): `{location_id, caravans: [{id, group_code, group_name, guard_count, state (on_road/held/under_attack/raided), departs_in_sec, can_attack, reason}]}` — без откуда/куда/маршрута/ценности |
| POST | `/characters/caravans/{caravan_id}/raid` | JWT, владелец; nginx `caravan_raid_limit` | A2: `{character_id, group}` → 201 `{raid_id, battle_id}`; 404 «Караван не найден», 400 «Каравана нет в вашей локации», 409 «Этот караван уже ограблен или на него уже напали» / «Караван уже прибыл» / «Охрана караванов не настроена — налёт невозможен», 403 «Нужен боевой пост с этим караваном, чтобы напасть», 500 «Не удалось собрать охрану каравана», 4xx battle-service — как есть, 503 «Сервис боя недоступен — налёт не начат» |
| POST | `/characters/internal/caravans/raid-result` | X-Internal-Token | A3: колбэк battle-service `{battle_id, caravan_raid_id, winner_team, aborted, fallen_character_ids?}` → `{status: won/repelled/aborted/already/unknown}`; идемпотентен. `fallen_character_ids` (FEAT-212, необязательное; старый battle-service не шлёт → `null`) — выбывшие участники боя |

**Старт.** Tx A: блокировка каравана, проверки, предпроверка открытого гейта поста `caravan` лидера (чтобы не плодить
охрану; окончательно гейт потребляет battle-service), строка `econ_caravan_raids` `starting` (UNIQUE `caravan_id` =
один налёт на караван). Охрана: шаблон из пула с уровнем ближе всего к `Locations.recommended_level` (ничья → меньший
id), `guard_count` каравана штук, множитель `guard_multiplier`, `spawn_mob_from_template(..., "dungeon")` (скрыты из
списков локации). Затем бой (команда 0 — налётчик/его отряд, 1 — охрана) и Tx B → `fighting` (`battle_id`,
`attacker_ids`). Любой сбой после строки налёта — охрана убрана, строка удалена.

**Итог** (`settle_raid`, колбэк и опрос — одна функция). Tx 1 (караван → налёт → доли → персонажи → счета): победа
команды 0 → `won`: украдено `floor3((units − stolen) × caravan_raid_goods_share)` (стоимость по `unit_price`), тюки =
`round_half_up(стоимость / items.price)` краденого тюка группы (`items.is_stolen=1, bale_group`), марки =
`floor(paid × caravan_raid_marks_share)` — операция `caravan_raid` эскроу → налётчики (ключ `caravan:c<id>:raid`),
делёж поровну (остаток лидеру), тюки по кругу с лидера; доли в `econ_caravan_raid_shares`, `character_logs`
(`caravan_raid`). Иначе `repelled` / `aborted` / `expired` (без добычи). Каждый исход отпускает караван
(`next_move_at = now + шаг`). Уведомления — после коммита. Tx 2 (`law_step`, только `won`, захват `law_done`):
преступление `caravan_attack` в крае налёта (дельта = очки действия `caravan_attack`, розыск `crime_weight`),
свидетели — принудительно при выключенной системе или страже в локации, иначе бросок как за убийство NPC; при свидетелях
— репутация края налёта (с эхом) + `round(дельта × caravan_rep_trade_share)` в краях продавца и покупателя (без эха);
скрыто/в маске — отложенное преступление + подозрение (раскрытие применит репутацию `caravan_attack`). Затем тюки через
inventory-service (`POST /inventory/internal/characters/{id}/items`, отметка `bales_delivered_at`; 4xx — лог и отметка,
5xx/сеть — повтор проходом) и уборка охраны (`crud.despawn_dungeon_mobs`, `guards_despawned`).

**Проход:** `expire_stale_raids` — `starting` без боя старше 10 мин: если бой с этим `caravan_raid_id` есть в
`battles` — строка переводится в `fighting`, иначе удаляется вместе с охраной; `poll_raid_battles` — `fighting` старше
2 мин: опрос `GET /battles/internal/{id}/result` (404 → `aborted`), дольше `caravan_raid_battle_max_hours` → `expired`;
`raid_followups` — закон, недоставленные тюки (налёты, завершённые > 1 мин назад), уборка охраны.

## Скупщик краденого — настройки и касса (FEAT-211, 3.11)

Модули: `app/fence_schemas.py` (Pydantic v1), `app/fence_crud.py`, `app/fence_api.py` (роутер подключён в `main.py`
после патрулей). Таблица `econ_fences` (миграция 050): строка на НПС, нет строки = значения по умолчанию
(`is_active=1`, `price_pct=40`, `accepted_groups=NULL` = все 12 групп, `cash_target=2000`). Игровые эндпоинты продажи
(A13/A14) — в locations-service, читают `econ_fences` сырым SQL.

| Метод | Путь | Права | Описание |
|---|---|---|---|
| GET | `/characters/admin/npcs/{npc_id}/fence` | `npcs:read` | `{npc_id, is_active, price_pct, accepted_groups, cash_target, cash, region_id, region_name, refill_active}`; 404 «НПС не найден» |
| PUT | `/characters/admin/npcs/{npc_id}/fence` | `npcs:update` | `{is_active, price_pct 1..100, accepted_groups, cash_target 0..10 000 000}` → тело GET; 409 «Настройки скупки доступны только скупщику» (сохранённая роль ≠ `fence`); 400 «Неизвестная группа товаров» / диапазоны |

Группы нормализуются (без повторов, канонический порядок `econ_core.GOODS_GROUPS`); пустой список хранится как NULL.
`refill_active` = роль `fence`, активен, жив, край участвует в экономике.

**Пополнение кассы** — `econ_tick._fence_pass` после фракций, до банков: по каждому участвующему краю со скупщиками одна
транзакция `econ_regions(row) FOR UPDATE → characters скупщиков (asc) → econ_accounts`; бюджет
`floor(кошелёк населения × fence_purse_share)`, каждому скупщику (по возрастанию id) `min(cash_target − касса, остаток)`;
одна операция `merchant_trade` `population_purse → character`, без налога, ключ `fence:<run>:r<region>` (повтор в том же
прогоне → `DuplicateOperation`, пропуск), метаданные `fence: true`. Сбой края — откат, `RunSummary.fence_failed_region_ids`
и префикс ошибки прогона «скупщики — ошибка в регионах: », повтор в следующем тике. Счётчики `fences_refilled`,
`fence_cash_added`.

## Охрана караванов из игроков — фундамент (FEAT-212, задача 1)

### Миграция `051_caravan_escorts` (revises `050_physical_caravans`; шаги защищены information_schema, без ENUM/FK)

- `characters.escort_caravan_id BIGINT NULL` + индекс `ix_characters_escort_caravan` — караван, который игрок сейчас
  охраняет (причина блокировки `caravan_escort`). Пишет только character-service; battle/locations/inventory/party
  читают сырым SQL.
- `econ_caravan_escorts` — строка на (караван, персонаж), UNIQUE `uq_caravan_escort` = обратно в тот же караван не
  берут. `status`: `active|left|fallen|delivered|cancelled|released`; `hire_location_id` — «застывшая» публичная
  локация; `in_raid`, `fee`, `bonus`, `payout_op_id`, `rewards_done`, `joined_at`, `ended_at`.
- `econ_caravan_messages` — караванный канал (`caravan_id, character_id, body ≤500, created_at`).
- `econ_caravan_raids` + `escort_ids JSON`, `faction_done` (старые налёты помечены `1` — без ретро-очков фракций).
- `reputation_actions`: встроенные `caravan_escort` «Охрана каравана» (10, лимит 40/день, sort 55) и
  `caravan_defense` «Отбит налёт на караван» (25, без лимита, sort 56); зеркало — `reputation_core.DEFAULT_ACTIONS`
  (копия в locations-service, `scripts/check_econ_copies.sh`).
- Откат удаляет всё перечисленное (активные охранники просто теряют блокировку).

### Параметры (JSON `econ_sim_settings.params`, входят в `CARAVAN_PARAM_KEYS` → карточка караванов)

`caravan_departure_minutes` (45, 0…720) — новорождённый физический караван стоит у ворот продавца столько минут
(«сборы», окно найма; 0 = прежнее поведение — один обычный шаг 18 мин ±25 %), `economy_caravan_crud.departure_delay`;
`caravan_escort_seats` (3, 0…4; 0 = найм выключен), `caravan_escort_fee_share` (0.05, 0…0.5),
`caravan_escort_bonus_share` (0.03, 0…0.5), `caravan_escort_defense_fame` (5, 0…1000).

### Видимость охранника (`caravan_escort_public.py`)

- `GET /characters/by_location` — охранники не попадают в список (фильтр `escort_caravan_id IS NULL`).
- Публичный `GET /characters/{id}/short_info`, `GET /characters/{id}/public`, `GET /characters/list` — у активного
  охранника `current_location_id` = `hire_location_id`, `activity_lock` (в short_info) считается без колонки охраны
  (выглядит незаблокированным; прочие причины видны как раньше).
- `GET /characters/internal/{id}/short_info` — реальные значения (баннер `/users/me`); `?masked=true` — тот же вид
  для чужих (для сервисов, показывающих карточку посторонним).
- `GET /characters/{id}/profile` (публичный, без JWT; фронтенд его не вызывает) — замаскирован так же
  (Task 16). Реальные значения — `GET /characters/internal/{id}/profile` (+ `X-Internal-Token`, тело то же):
  его читают locations-service (проверки «персонаж на этой локации»/перемещение) и dungeon-service (вход в данж,
  `activity_lock`); при 404 от старого CS оба откатываются на публичный путь. battle-service (имя/аватар),
  autobattle-service (`user_id`) и `get_post_details` в locations остаются на публичном — маска их не задевает.

### `caravan_escort_crud.py` — `release`

`release(db, character_id, status='released')` — снять с охраны без оплаты (без commit; порядок блокировок караван →
строка охраны → персонаж; идемпотентно, «висячую» колонку тоже чистит). Зовётся из `_prepare_move` (админ-перенос,
свиток дома).

## Охрана караванов из игроков — ядро (FEAT-212, задача 2)

Модули: `app/caravan_escort_crud.py` (логика), `app/caravan_escort_schemas.py` (Pydantic v1),
`app/caravan_escort_api.py` (роутер, подключён в `main.py` сразу после `caravan_api`).

### Эндпоинты игрока (JWT + владелец персонажа на каждом вызове)

| # | Метод | Путь | Ответ / ошибки |
|---|---|---|---|
| C1 | GET | `/characters/caravans/caravaneer/{npc_id}?character_id=` | `{npc_id, location_id, my_escort_caravan_id, seats_enabled, caravans: [{id, group_code, group_name, departs_in_sec, has_seats, pay_estimate, can_hire, reason}]}` — караваны, которые «собираются» у ворот караванщика. **Без числа мест/охранников** (решение PM 1: только «есть места» / «мест нет»), без откуда/куда/маршрута/ценности. `pay_estimate` = гарантированная плата на голову при полностью занятых местах (`fee_pool // seats`, не зависит от текущего числа охранников) |
| C2 | POST | `/characters/caravans/{caravan_id}/escort/hire` | `{character_id, npc_id}` → 201 тело C3 (`EscortJob`); ошибки ниже |
| C3 | GET | `/characters/caravans/escort?character_id=` | `{escort: EscortJob или null}`; `EscortJob = {caravan_id, group_code, group_name, from_region_name, to_region_name, route: [{index, location_id, name}], route_index, current_location_id, current_location_name, state (preparing/on_road/held/under_attack/arrived), next_move_in_sec, seats_total, escorts: [{character_id, name, avatar}], pay_estimate (на голову сейчас, + надбавка если налёт отбит), raid_status, battle_id (бой налёта, если охранник в нём), joined_at}` |
| C4 | POST | `/characters/caravans/escort/leave` | `{character_id}` → `{left: true, location_id}`; 404 «Вы не в охране каравана», 409 «Идёт бой — сойти с каравана нельзя» (налёт `starting`/`fighting`) |
| C5 | GET | `/characters/caravans/escort/messages?character_id=&after_id=0` | `{caravan_id, messages: [{id, character_id, name, avatar, body, created_at}]}` от старых к новым, ≤ 100; `after_id=0` — последние 100, иначе следующие после `after_id`; 404 «Вы не в охране каравана» |
| C6 | POST | `/characters/caravans/escort/messages` | `{character_id, text}` → 201 элемент сообщения; 404, 400 «Сообщение: от 1 до 500 символов» (после strip), 429 «Слишком часто — подождите пару секунд» (3 с на персонажа) |

**Порядок проверок C1/C2** (как у банкира/гильдии): 1) владелец + персонаж игрока (404 «Персонаж не найден» / 403
«Вы можете управлять только своими персонажами» / 403 «Охрану караванов нанимают только персонажи игроков»);
2) НПС с ролью `caravaneer`, жив → иначе 404 «Караванщик не найден»; 3) персонаж в локации НПС → 400 «Вы не у
караванщика»; 4) гейт FEAT-145 `npc_dialogue` через `locations_client.check_npc_gate` **без открытой транзакции**
(fail-closed: 503 «Не удалось проверить обращение к караванщику, попробуйте позже», закрыт → 403 «Нужен
пост-намерение «Диалог с НПС» с этим персонажем»); 5) порог репутации НПС (`reputation_crud.require_npc_tier`, 403).

**Найм (C2, одна транзакция: караван FOR UPDATE → активные строки охраны → персонаж)**, ошибки по порядку: 404
«Караван не найден» (нет / не физический / не в пути); 409 «Караван уже ушёл» (`route_index > 0` или прибыл); 400
«Этот караван собирается не здесь»; 409 «На этот караван уже напали» (есть строка налёта); 409 «Караванщик сейчас не
нанимает охрану» (`caravan_escort_seats = 0`); 409 «Мест в охране больше нет»; 409 «Вы уже в охране каравана»; 409
«В этот караван вас больше не возьмут» (была строка — сошёл/пал; также UNIQUE); 409 текст блокировки активности; 409
«Персонаж в бою»; 409 «Сначала закончите сбор ресурсов» (`gathering_sessions.status='active'`, таблица отсутствует →
пропуск); 403 «Вас разыскивают в краю, откуда идёт караван — караванщик не возьмёт» (`law_crud.read_wanted` в крае
продавца); 403 «Нужна репутация: …» (ниже «Скиталец» в крае продавца). Край продавца удалён → проверки закона и
репутации пропускаются. Успех: строка `active`, `hire_location_id` = текущая локация, колонка `escort_caravan_id`,
`house_room_id = NULL`, `character_logs` `caravan_escort`, уведомление WS `caravan_escort` после коммита.
«Собирается» = физический, `in_transit`, не прибыл, `route_index = 0`, налёта не было.

**Контрабандисты у Скупщика (FEAT-216, C7/C8).** Контрабандный караван (`is_contraband = 1`) караванщик не показывает
и не нанимает (404 «Караван не найден»). `GET /characters/caravans/fence/{npc_id}?character_id=` — список охраны
контрабанды у НПС с ролью `fence` (те же гейты 1–5, 404 «Скупщик не найден», 400 «Вы не у скупщика»): контрабандные
караваны края скупщика, собирающиеся у торговых ворот (`from_region_id` = край скупщика, `route_index = 0`, налёта не
было), формат элемента как у C1 (без пометки «контрабанда») + `gate_location_id`, `gate_location_name`;
`pay_estimate` от `customs_smuggler_fee_share`. Найм — тот же C2 с `npc_id` скупщика (скупщик может стоять где угодно
в крае): караван должен быть контрабандным из края скупщика; без проверок розыска и репутации; активный таможенник →
403 «Вы служите на таможне — скупщик не станет с вами связываться»; `hire_location_id` = локация скупщика (маска
FEAT-212), персонаж сразу переносится к каравану (сырая запись, как `move_escorts`), лог «Нанялся в охрану каравана у
скупщика». Плата: пул `customs_smuggler_fee_share` вместо `caravan_escort_fee_share` (бонус за отбитый налёт тот же);
награды за ходку контрабанды — только плата (без репутации, славы защиты и очков фракций; `rewards_done` ставится).

### В пути, доставка, награды

- **Шаг** (`caravan_pass.step_caravan`, та же транзакция): после сдвига каравана активные охранники (строки asc id →
  персонажи asc id) переезжают сырым UPDATE `current_location_id`, `house_room_id = NULL` (без проверки входа закона и
  территории фракций — едут «в фургоне»). Удержанный караван (налёт/пост) охранников не двигает.
- **Доставка** (`deliver_physical`, операция `caravan_delivery`, без новой op и без правок `econ_core`): `seller_part`
  после налёта → `fee_pool = floor(seller_part × caravan_escort_fee_share)`, `bonus_pool = floor(seller_part ×
  caravan_escort_bonus_share)` если налёт `repelled`; на голову `pool // n` (остаток продавцу); доп. ноги `escrow →
  character`; метаданные `escorts: [{character_id, fee, bonus}]`. Строки → `delivered` (`fee`, `bonus`,
  `payout_op_id`), колонка очищается (персонаж у ворот покупателя), лог «Охрана каравана (<группа>): плата N марок (+M
  за отбитый налёт)», уведомления после коммита (`FinishResult.notices`). Ограбление уменьшает плату само (доля от
  остатка). Отмена → строки `cancelled`, без оплаты, уведомление «Караван отменён — оплаты не будет». Инвариант мира и
  подинвариант эскроу не меняются.
- **Шаг прохода 6 `escort_rewards`** (своя транзакция на охранника): сначала очки фракций
  (`faction_kills.apply_caravan_deed(kind='escort')`, свои коммиты, идемпотентно по ключу
  `faction:caravan_escort:c<caravan>:<cid>`), затем захват `rewards_done` + репутация `caravan_escort` в краях
  продавца и покупателя (`echo=False`, ключ `caravan_escort:<caravan>:<cid>:r<region>`); если налёт отбит и охранник
  был в бою (`in_raid` / `raid.escort_ids`) — `caravan_defense` в обоих краях и слава `caravan_escort_defense_fame`
  (источник `caravan_defense`, ключ `caravan_defense:<caravan>:<cid>`). Уведомления — после коммита.
- **Шаг прохода 7 `escort_housekeeping`**: активные строки закончившихся/исчезнувших караванов → `released`;
  «висячая» колонка без активной строки → очищается; сообщения канала караванов, завершённых > 7 дней назад, удаляются
  (1000 за проход).

### Фракции: «дело фракции»

`faction_enemies.kind` получил одиночные виды `escort` «Охрана караванов» и `raid` «Налёты на караваны» (`ref_id = 0`,
как `hostile`; повтор → 422 «Строка «Охрана караванов» может быть только одна» / «…«Налёты на караваны»…»). Очки
начисляются членам (тайным тоже, уведомление только игроку) по `faction_enemies.points` под общим дневным лимитом побед
(`faction_donation_days.kill_points`, `fc.kill_cap`); события журнала `caravan_escort` / `caravan_raid`. Очки за налёт
(`raid`) начисляет задача 3 через тот же `apply_caravan_deed`.

### Админ

A4 `GET /characters/admin/economy/caravans` — у элемента `escort_count` (активные охранники). A5
`GET /characters/admin/economy/caravans/{id}` — `escorts: [{character_id, name, status, joined_at, ended_at, fee, bonus,
in_raid}]`, у налёта `escort_ids`.

### Гильдия торговцев — окно тоже по посту (3.11)

`GET /characters/economy/guild/npc/{npc_id}` стал `async`: шаги 1–4 (`resolve_guild`, транзакция закрыта) → гейт
`npc_dialogue` (503 «Не удалось проверить обращение к гильдии, попробуйте позже» / 403 «Нужен пост-намерение «Диалог с
НПС» с этим персонажем») → окно. Сдача товаров была под гейтом и раньше.

### Порядок блокировок (3.15)

`econ_regions → econ_region_goods → econ_region_events → econ_caravans (asc) → econ_caravan_raids →
econ_caravan_escorts (asc id) → econ_caravan_raid_shares → … → characters (asc id, один отсортированный захват) →
econ_accounts (asc) → character_attributes`. Репутация/слава/фракции — только в своих транзакциях шага наград.

## Охрана караванов из игроков — налёт (FEAT-212, задача 3)

Модули: `app/caravan_raid_crud.py`, `app/battle_client.py`, `app/caravan_api.py`, схема `CaravanRaidResultIn`.

- **A2, старт.** `begin_raid` до блокировки каравана отказывает лидеру с любой блокировкой активности (409, текст
  `activity_lock.lock_message`; для охранника — нейтральный «Персонаж: действие сейчас недоступно») — охрана не
  спавнится. `spawn_guards`: охранники-игроки = активные строки каравана (asc `character_id`, не больше 4), мобов
  `max(1, min(guard_count, 5 − охранников))`; `RaidStart.escort_ids`. В B1 уходит `escort_character_ids` (только когда
  охранники есть — иначе вызов как в FEAT-211). Ответ B1 `escort_character_ids` = кого battle-service реально поставил
  (старый battle-service без поля → `[]`, охранники в бой не попадают и остаются в караване); CS берёт пересечение с
  отправленными.
- **Tx B** `mark_fighting(..., escort_ids=)`: `econ_caravan_raids.escort_ids` (JSON, `[]` если никого) и `in_raid = 1`
  у их активных строк. Если колбэк обогнал Tx B — `escort_ids` дописывается, только если был NULL.
- **Итог** (`settle_raid`, колбэк и опрос; `fallen_character_ids` из колбэка или из `GET /battles/internal/{id}/result`):
  охранники боя = `raid.escort_ids`, а если NULL (Tx B потерян) — игроки команды 1 боя, которые ещё в охране этого
  каравана. Их активные строки блокируются после строки налёта (asc id), им ставится `in_raid = 1`:
  `won` → все выбывают (`fallen`, «Охрана каравана разбита — вы выбыли из каравана»); `repelled` → выбывают только те,
  кто в `fallen_character_ids` (`fallen`, «Вы пали в бою за караван — вы выбыли из каравана, оплаты не будет»; поля нет
  → никто), остальным «Налёт отбит! Надбавка будет выплачена по прибытии»; `aborted` → остаются; `expired` → `released`
  («Бой за караван затянулся — караван ушёл дальше без вас»). Выбывший остаётся в локации налёта, без «без сознания»
  и без оплаты; колонка `escort_caravan_id` очищается, `character_logs` `caravan_escort`, уведомление WS
  `caravan_escort` после коммита. Персонажи налётчиков и выбывающих охранников блокируются **одним** отсортированным
  захватом.
- **Очки фракций за налёт** `raid_faction_points` (после `law_step` в колбэке и в `raid_followups`): игрокам долей
  `won`-налёта `faction_kills.apply_caravan_deed(kind='raid')` с ключом `faction:caravan_raid:r<raid>:<cid>` (свои
  транзакции, идемпотентно), затем отметка `faction_done = 1` (повтор после сбоя — пустые повторы).

## Морские пути: корабли-локации (FEAT-213)

Корабль — строка `sea_ships`, привязанная 1:1 к обычной локации-**палубе** (`deck_location_id`) и к НПС-**капитану**
(`npc_role = 'captain'`). Пассажиры просто стоят на палубе (`characters.current_location_id = палуба`), поэтому посты,
НПС, бои, сбор, отряды работают там без нового кода. Корабль «плывёт», меняя своё состояние; пассажиров система
двигает только при высадке на берег. Блокировки активности «в плавании» нет: у палубы нет переходов, сойти можно
только через проход порт↔палуба, который существует, пока корабль у причала.

Модули: `sea_core.py` (чистые правила: порядок остановок туда-обратно / по кругу, рейсы, цена, ETA, право на борт,
длина поста), `sea_crud.py` (план рейсов, капитан, билет/матрос/заяц, шапка палубы, проверка перемещения, высадка,
возвраты), `sea_api.py` (S1–S5), `sea_pass.py` (проход планировщика), `sea_admin.py` (A1–A7 + схемы админки),
`sea_schemas.py` (схемы игрока).

### Миграция `052_sea_ships` (revises `051_caravan_escorts`; без FK, стиль econ-таблиц)

- `sea_ships` — настройки (`name`, `captain_npc_id` UNIQUE, `deck_location_id` UNIQUE, `capacity` 0..200,
  `crew_slots` 0..20, `boarding_minutes` 1..1440, `zone_minutes` 1..1440, `fare_base`, `fare_per_zone`, `is_loop`,
  `is_active`) и состояние (`status` docked|sailing, `stop_index`, `next_stop_index`, `direction` ±1, `trip_no` —
  число отплытий, следующее отплытие = рейс `trip_no + 1`; `docked_port_id`, `next_port_id`, `current_zone_id`,
  `leg_path` JSON + `leg_pos`, `departs_at`, `next_zone_at`, `last_port_id`, `blocked_reason` no_path|no_valid_stop|
  no_deck). Состояние пишут только `sea_crud` / `sea_pass` / `sea_admin` под блокировкой строки корабля.
- `sea_ship_stops` (`ship_id`, `idx`, `port_location_id`, `path_override` JSON — ручной путь участка idx→idx+1, для
  круга у последней остановки — последний→первый; обратный участок туда-обратно берёт его перевёрнутым).
- `sea_passes` — права на борт: `kind` ticket|sailor|stowaway, `first_trip..last_trip`, снимки портов, `zones`,
  `fare`, `fare_op_id` / `refund_op_id`, `post_floor_id` (матрос: считаются только посты с id больше), `status`
  active|completed|burnt|ashore|caught|refunded|expired.
- `sea_settings` (строка id=1): `pass_last_run_at` (захват прохода), `sailor_post_min_chars` 300..20000 (800),
  `stowaway_base_pct` 0..100 (60), `stowaway_wanted_points` 1..1000 (50), `path_max_zones` 10..1000 (200).

Locations-service (`060_sea_zones`) владеет географией: `Locations.is_port`, `is_sea_zone`, `port_sea_zone_id`;
соседство зон — обычные `LocationNeighbors` между зонами скрытой страны «Моря». CS читает эти таблицы SQL-ом
терпимо (нет колонки → «нет зоны»), LS читает `sea_ships` / `sea_passes` / `sea_ship_stops` в `sea_read.py`.

### Путь участка и деньги

Зоны от `port_sea_zone_id` порта отправления до зоны порта прибытия включительно: ручной путь, если он верен (цепочка
соседних зон, концы — зоны портов), иначе BFS по графу только морских зон (`caravan_route.shortest_route`,
детерминированно). Один и тот же порт-зона → `[z]`. Длительность = `len(path) × zone_minutes`. Путь фиксируется при
отплытии в `leg_path` (правки графа влияют только на следующие участки). Цена билета = `fare_base + fare_per_zone ×
Σ зон` покрытых участков; деньги — `sea_fare` в казну края порта отправления (+ налог стране, как телепорт),
возврат — `sea_refund` (только при действиях админа и безопасной высадке, никогда по желанию игрока).

### Эндпоинты игрока (JWT + владелец; `sea_api.py`)

| # | Метод / путь | Что |
|---|---|---|
| S1 | `GET /characters/sea/captain/{npc_id}?character_id=` | диалог капитана (только присутствие рядом): корабль, направления с ценой/ETA/местами, матрос, заяц, мои места |
| S2 | `POST /characters/sea/ships/{ship_id}/tickets` `{character_id, npc_id, to_trip}` | билет; ворота «Диалог с НПС» (503/403) + уровень репутации; 402 `insufficient_gold` |
| S3 | `POST /characters/sea/ships/{ship_id}/sailor` `{character_id, npc_id}` | матрос на следующий рейс (бесплатно, нужен пост на палубе) |
| S4 | `POST /characters/sea/ships/{ship_id}/stowaway` `{character_id}` | попытка «зайцем» — в порту стоянки или на палубе; ответ нейтральный |
| S5 | `GET /characters/sea/decks/{location_id}?character_id=` | шапка палубы: корабль, зона/море, ETA, корабли рядом, пассажиры, мои места; 404 — не палуба; поля шторма/налёта FEAT-214 в `ship` |

Перемещение (`PUT /characters/internal/{id}/update_location`): блокировка корабля(ей) палубы до блокировки персонажа
(порядок ship → character, как у отплытия); морская зона — никогда не цель («В открытое море не выйти»); на палубу —
только из порта стоянки активного корабля с правом на рейс `trip_no + 1`; с палубы — только в порт стоянки
(«Корабль в море — сойти на берег нельзя»). Телепорт / свиток дома не ведут на палубу или в зону; админ-перенос — не в
зону.

### Проход `sea_pass` (планировщик)

`econ_scheduler.run_scheduled_once` → `run_sea_pass` сразу после прохода фракций. Работает **и при выключенной
экономике**. Захват — условный UPDATE `sea_settings.pass_last_run_at` (`RUN_INTERVAL_SECONDS = 25`; планировщик
опрашивает раз в 60 с). Нет таблиц/строки → пропуск. Каждый корабль — своя короткая транзакция (сбой — в лог, повтор на
следующем проходе). Тесты зовут `sea_pass.run_pass(factory, now=..., force=True)` / `process_ship`.

1. **Палуба удалена** → безопасная высадка всех, кто числится на старом id палубы, корабль выключен, `no_deck`.
2. **Отплытие** (у причала, активен, `departs_at <= now`), рейс `k = trip_no + 1`: план следующего участка (неверные
   остановки пропускаются); нет пути / остановки → остаётся у причала с `blocked_reason`, повтор каждый проход.
   Блокируются места, затем игроки на палубе (asc id). Для каждого: в активном бою — не трогаем, плывёт; билет — плывёт;
   матрос — плывёт, если на палубе есть пост с `id > post_floor_id` длиной (без HTML) ≥ `sailor_post_min_chars`, иначе
   место `ashore` и высадка без последствий; заяц — бросок (ниже); без права — высадка без последствий. Места с рейсом
   `k` у тех, кого нет на палубе: билет `burnt` (без возврата), матрос/заяц `expired`. Корабль → `sailing`
   (`trip_no = k`, `leg_path`, `current_zone_id = leg_path[0]`, `next_zone_at = now + zone_minutes`), капитан → палуба.
3. **Бросок зайца** (машинерия FEAT-199/201): `chance = member_chance(stowaway_base_pct, снижение скрытности,
   маска, слава)` в пределах `law_settings.detect_min_pct..detect_max_pct`, бросок `law_crud.detection_rng()`. Не
   поймали — плывёт бесплатно, следов нет. Поймали — место `caught`, преступление `stowaway` в крае порта
   (`wanted_points = stowaway_wanted_points`, ключ `law:stowaway:{pass_id}`, снимок шанса/броска/скрытности): без
   маски (или при выключенных свидетелях) — `reported` (розыск сразу), в маске — `masked` + подозрение края
   (`suspicion_masked`), затем высадка.
4. **Высадка** (`sea_crud.put_ashore`): в порт стоянки (если его нет — запасной вариант без проверки закона),
   `house_room_id = NULL`, журнал `sea`, `law_crud.check_entry(..., SOURCE_VOYAGE)` в той же транзакции. После
   коммита (`sea_pass.after_commit`): отмена сбора (`cancel_gathering`, reason `sea`) для тех, кто собирал,
   `notify_character_left_location_sync` (палуба), уведомления о встрече со стражей / «проскользнули», розыск,
   уведомления `ws_type = "sea"` (события `departed`, `ashore`, `sailor_ashore`, `caught`, `burnt`, `arrived`,
   `rerouted`, `safe_landing`, `refund`, `ship_deleted`).
5. **Шаги по зонам** (в море, `next_zone_at <= now`): `leg_pos += 1`, `current_zone_id`, `next_zone_at += zone_minutes`;
   догоняет пропущенное за один проход (ограничено длиной пути).
6. **Прибытие**: следующая остановка верна → у причала (`departs_at = now + boarding_minutes`, если активен), капитан →
   порт, места с `last_trip <= trip_no` → `completed` (их владельцам — «билет использован, купите новый до
   отплытия, иначе высадят»). Остановка стала неверной → корабль идёт к следующей верной остановке из текущей зоны
   (билеты до пропущенного порта заканчиваются при реальном прибытии). Верных остановок нет / нет пути →
   **безопасная высадка** (`sea_crud.safe_land`: все с палубы — в последний порт → любой существующий порт маршрута →
   стартовую локацию; неначатые места возвращены, корабль выключен, `blocked_reason`), корабль ставится «у причала» в
   последнем порту, чтобы админ мог поправить маршрут.
7. **Место капитана**: живой НПС с ролью `captain` стоит не там (у причала — порт, в море — палуба) → переставляется
   (ручной перенос админом откатывается). Нет капитана / мёртв / снята роль / в бою → ничего (продажи закрыты, корабль
   ходит).

### Админка (`sea_admin.py`, префикс `/characters/admin/sea`; права `locations:*`, новых разрешений нет)

| # | Метод / путь | Право | Что |
|---|---|---|---|
| A1 | `GET /ships` | `locations:read` | все корабли: настройки, состояние, капитан (+ `captain_problem`), палуба, остановки с ручными путями, участки (`legs`, как A5), `passengers_count`, `active_passes`, `blocked_reason` |
| A2 | `POST /ships` | `locations:create` | `ShipCreate` → 201; у причала на остановке 0, отплытие через `boarding_minutes`, капитан переставлен в порт |
| A3 | `PATCH /ships/{id}` | `locations:update` | `ShipUpdate` (всё необязательно; `captain_npc_id: null` — снять капитана; смена палубы → 409); маршрут/круг — только у причала, порт стоянки должен остаться в маршруте; смена маршрута: неначатые места — возврат, начатые — `completed`; выключение — возврат неначатых, у причала `departs_at = NULL`; включение — `departs_at = now + boarding_minutes` |
| A4 | `DELETE /ships/{id}` | `locations:delete` | только у причала (иначе 409 «Корабль в море — выключите его и дождитесь швартовки»): все с палубы высажены в порт, неначатые места — возврат, начатые — `completed`, корабль и остановки удалены (места остаются историей, палуба — обычная локация) |
| A5 | `POST /legs/preview` | `locations:read` | `{stops: [{port_location_id, path_override}], is_loop, zone_minutes?}` → `[{index, from, to, zones: [{id,name}], minutes_per_zone_hint, minutes, override, ok, problem, problem_text}]`; `problem`: no_zone / no_path / bad_override / same_port / not_port |
| A6 | `GET /candidates?ship_id=` | `locations:read` | `{decks: [{id, name, region_name, country_name}], captains: [{id, name, avatar, location_name}]}` — свободные (свои у `ship_id` тоже) |
| A7 | `GET/PUT /settings` | `locations:read` / `locations:update` | `{sailor_post_min_chars, stowaway_base_pct, stowaway_wanted_points, path_max_zones}` + 18 чисел FEAT-214 (см. ниже; в PUT необязательны — не переданы = прежние) |

Проверки сохранения (409 с русским текстом): палуба существует, в скрытой стране, не зона и не порт, без соседей и
стрелок, не палуба другого корабля; капитан — НПС с ролью «Капитан», жив, не командует другим кораблём; 2..30
остановок, соседние разные (и последняя ≠ первой для круга), каждая — порт с морской зоной; каждый участок (для круга
и последний→первый) проходим, неверный ручной путь — 409. Диапазоны чисел — 422 (Pydantic). Ручной путь у последней
остановки маршрута туда-обратно не хранится.

Порядок блокировок: `sea_ships (asc id) → sea_passes → characters (asc id) → econ_accounts` → строки закона/тени.

## Шторма и морские монстры (FEAT-214)

Продолжение морских путей. Модули: `sea_core.py` (чистые хелперы: `season_mult`, `pass_chance`, `split_groups`,
`pack_size`, `storm_zones`, `storm_extra`, `relief`, `pick_drift`, `weather_rng` — шов для тестов), `sea_weather.py`
(шаг погоды, поиск шторма по зоне, админские хелперы, клиент урона CAS), `sea_raid_crud.py` (жизненный цикл налёта),
хуки в `sea_pass.py`, поля вида в `sea_crud.ship_public`, админка в `sea_admin.py`, колбэк в `sea_api.py`. Новых прав
нет (`locations:*`), блокировки активности и копии `activity_lock.py` / `econ_core.py` не менялись.

### Миграция `053_sea_storms_raids` (revises `052_sea_ships`; без FK)

- `sea_settings` + `weather_last_run_at` и 18 чисел (диапазоны — `sea_core.*_RANGE`, по умолчанию):
  `storm_min_minutes` 10..1440 (60), `storm_max_minutes` 10..1440 (180, ≥ min), `storm_move_pct` 0..100 (30),
  `storm_max_moves` 0..10 (2), `storm_slow_mult` 1..10 (2.0 — время зоны в шторм), `storm_drift_pct` 0..100 (15),
  `storm_hp_pct` 0..100 (10 % max HP за вход), `storm_stamina_pct` 0..100 (20), `storm_postpone_minutes` 1..240 (15),
  `storm_postpone_max_minutes` 0..1440 (240), `storm_sailor_relief_pct` 0..100 (50), `season_mult_spring/summer/
  autumn/winter` 0..10 (1.0 / 0.5 / 1.5 / 2.0), `raid_chance_mult` 0..10 (1.0; 0 = налётов нет),
  `raid_hold_max_minutes` 0..1440 (120), `raid_repelled_delay_minutes` 0..120 (5).
- `sea_ships` + `hold_until` (стоянка на время боя), `storm_hold_since` (отплытие отложено штормом с …),
  `storm_extra_minutes`, `storm_post_floor_id` (пост матроса после входа в шторм).
- `sea_storm_seas` (PK `region_id` = регион LS скрытой страны «Моря»): `is_enabled`, `chance_per_hour_pct` 0..100,
  `radius` 0..5. Нет строки = море выключено, радиус 1.
- `sea_storms` (`region_id`, `center_zone_id`, `status` active|ended, `source` auto|admin, `moves`, `started_at`,
  `ends_at`, `ended_at`) + `sea_storm_zones` (`storm_id`, `zone_id`; индекс по зоне — его читает и locations-service).
- `sea_raids` — строка на группу боя: `attack_key` (`ship:trip:leg_pos:drift`) + `group_no` UNIQUE (идемпотентность),
  `player_ids` / `placed_ids` / `mob_ids` (JSON), `battle_id`, `status` starting|fighting|won|lost|aborted|expired,
  `mobs_despawned`.

Код терпим к отсутствию 053: шторма и налёты «молчат», вид корабля отдаёт `storm: null`, `raid: null`.

### Погода (`sea_weather.run_weather`, раз за проход до кораблей, своя транзакция)

1. Истёкшие шторма: бросок `storm_move_pct` (если `moves < storm_max_moves` и у центра есть соседняя зона того же
   моря) → сдвиг центра, новые зоны по радиусу, новая длительность; иначе `ended`. Смена сезона идущий шторм не трогает.
2. Новые: по каждому включённому морю без активного шторма (не больше одного на море) — шанс
   `pass_chance(chance_per_hour_pct, season_mult, прошедшие минуты ≤ 60)`; центр — случайная зона моря, длительность
   `uniform(min, max)`. Сезон — `economy_mint_crud.current_period` (нет календаря → множитель 1.0).
3. `weather_last_run_at = now`. Уведомлений нет — о шторме сообщает корабль при входе в зону.

### Хуки прохода кораблей (`sea_pass.process_ship`, без HTTP под блокировкой)

- **Отложенное отплытие**: шторм над зоной порта → `departs_at = now + storm_postpone_minutes`, первый раз —
  уведомление палубе (`storm_delay`); после `storm_postpone_max_minutes` корабль уходит всё равно. Места рейса в силе.
- **Вход в зону** (только «настоящий» шаг, догонялка после простоя тихая; не у причала, `leg_pos >= 1`): в шторм — время
  зоны × `storm_slow_mult`, урон `storm_hp_pct` / `storm_stamina_pct` всем на палубе **не в бою** (после коммита, CAS
  `POST /attributes/internal/storm-damage`, HP не ниже 1), уведомление `storm`, бросок сноса `storm_drift_pct` в
  соседнюю зону (новый путь от неё, `drift`). Затем бросок налёта (если нет активного).
- **Матросы**: пост матроса на палубе после входа в шторм (длина ≥ `sailor_post_min_chars`) снимает
  `storm_sailor_relief_pct` % задержки (`storm_relief`), один раз на зону.
- **Удержание на время боя**: пока есть активные налёты — корабль стоит (`hold_until`, ≤ `raid_hold_max_minutes`); бои
  кончились раньше — неиспользованное время возвращается (`hold_released`); срок вышел — корабль идёт дальше, бой на
  палубе продолжается (`hold_expired`).
- WS `ws_type = "sea"`, новые `data.event`: `storm`, `drift`, `storm_delay`, `storm_relief`, `raid`, `raid_repelled`,
  `raid_won`, `raid_lost`, `hold_released`, `hold_expired`; у `raid` после старта боя ещё `battle_id` и `location_id`
  (палуба) — ссылка «К бою».

### Налёты монстров (`sea_raid_crud.py`)

- **Бросок** (в транзакции корабля): кандидаты — включённые `location_mob_spawns` текущей зоны (редактор мобов); шанс
  шаблона = `spawn_chance × raid_chance_mult`, первый успешный (в случайном порядке) нападает. Участники — игроки на
  палубе не в бою, без блокировки активности, с HP > 0, не на сборе; капитан никогда. Никого → `raid_repelled`,
  `next_zone_at += raid_repelled_delay_minutes`. Иначе группы `split_groups` (≤ 5, поровну: 6 → 3+3, 11 → 4+4+3),
  строка на группу, удержание корабля, уведомление `raid`.
- **Старт** (после коммита): мобы шаблона (`pack_size = min(max_active ≤ 5, размер группы)`, скрытые, `dungeon`) →
  `battle_client.create_sea_raid_battle` (BS `POST /battles/internal/sea-raid`) → `fighting` + `battle_id` +
  `placed_ids`; отказ BS → `aborted` + деспаун.
- **Итог** — `POST /characters/internal/sea/raid-result` (`X-Internal-Token`; `{battle_id, sea_raid_id, winner_team,
  aborted}` → `{status}`: won | lost | aborted | already | unknown); победа команды 0 = `won`. Уведомления
  `raid_won` / `raid_lost` поставленным игрокам, деспаун мобов (`mobs_despawned`). Корабль колбэк не блокирует —
  удержание снимает следующий проход.
- **Страховки прохода**: `starting` > 10 мин → привязать найденный бой или `expired` + деспаун; `fighting` > 2 мин →
  опрос `GET /battles/internal/{id}/result`; финальные без деспауна → деспаун. Пачка 200.
- Позднее вступление — обычная заявка, только за команду 0 (проверяет battle-service).
- `safe_land` не трогает игроков в бою (их высадит следующий проход); списание корабля при бое на палубе или активном
  налёте → 409 «На палубе идёт бой — списать корабль можно после его окончания».

### Вид корабля для игрока (S1 капитан, S5 палуба — `ShipPublicOut`, поля добавлены)

```
storm:               {zone_id, zone_name, ends_at} | null    # активный шторм над current_zone_id
departure_postponed: bool                                    # у причала и storm_hold_since не NULL
raid:                {monster_name, hold_until | null, battles: [{battle_id}]} | null
                                                             # активные налёты; battles — только fighting
```

### Админка погоды (`sea_admin.py`, префикс `/characters/admin/sea`)

| Метод / путь | Право | Что |
|---|---|---|
| `GET /weather` | `locations:read` | `{season (spring/summer/autumn/winter/null), season_mult, seas: [{region_id, name, zones_count, is_enabled, chance_per_hour_pct, radius}], storms: [{id, region_id, sea_name, center_zone: {id,name}, zones: [{id,name}], started_at, ends_at, moves, source}], raids: [{id, ship_id, ship_name, zone: {id,name}, monster_name, players: [{id,name}], battle_id, status, created_at}]}`; моря = регионы с ≥ 1 морской зоной; шторма — активные; налёты — активные (новые сначала) + 20 последних завершённых; `players` — поставленные (до старта — запланированная группа) |
| `PUT /seas/{region_id}` | `locations:update` | `{is_enabled, chance_per_hour_pct 0..100, radius 0..5}` → строка моря (как в `seas`); регион без морских зон → 404 «Море не найдено» |
| `POST /storms` | `locations:update` | `{zone_id ≥ 1, minutes 10..1440}` → 201 шторм (как в `storms`, `source = "admin"`): центр + радиус его моря, правило «один шторм на море» не действует; не морская зона → 400 «Это не морская зона» |
| `DELETE /storms/{storm_id}` | `locations:update` | 204; не найден / уже закончился → 404 «Шторм не найден или уже закончился» |
| `GET/PUT /settings` (A7) | `locations:read` / `locations:update` | + 18 чисел выше; `storm_max_minutes < storm_min_minutes` (с учётом сохранённых) → 400 «Максимальная длительность шторма меньше минимальной»; вне диапазона → 422 |

Нет таблиц 053 → 503 «Шторма пока недоступны».

## Караваны по морю (FEAT-215)

Этап 2 морских путей: торговля между регионами без сухопутной дороги идёт физически — по суше до порта, на корабле
(одним рейсом, без пересадок), по суше до покупателя. Модули: `sea_cargo.py` (пары портов, посадка / выгрузка /
высадка, фрахт), `sea_core.serves` / `reached_from` (чистые), `econ_caravan.py` (план с фрахтом,
`cargo_loss_units`), `economy_caravan_crud.RoutePlanner.sea_route` / `reach`, `caravan_pass._sea_housekeeping`,
хуки в `sea_pass.py` / `sea_admin.py`, потеря груза в `sea_raid_crud.py`. Новых эндпоинтов и прав нет.

### Миграция `054_sea_caravans` (revises `053_sea_storms_raids`; без ENUM)

- `econ_caravans` + `sea_stage` (NULL = сухопутный; `to_port` → `waiting` → `aboard` → `landed`; `stranded`),
  `sea_split_index` (индекс порта посадки в `route`, `route[i + 1]` — порт высадки), `sea_board_port_id`,
  `sea_alight_port_id`, `sea_ship_id`, `sea_waiting_since`, `sea_boarded_at`, `sea_unloaded_at`, `freight`
  (зарезервированный фрахт, внутри `paid_purse + paid_treasury`), `freight_paid` (0 или `freight`), `freight_op_id`,
  `sunk_units` (утонуло). Индексы `ix_econ_caravans_sea_wait`, `ix_econ_caravans_sea_ship`. Новые `cancel_reason`:
  `sea_wait_expired`, `sea_route_lost` (`no_path` — только метка).
- `sea_ships.cargo_capacity` (караванов за рейс, 0..20, по умолчанию 2; 0 = без трюма).
- `sea_raids.caravan_ids` (JSON: караваны в трюме на момент планирования налёта, на каждой строке группы),
  `sea_raids.cargo_settled_at` (потеря груза применена / нечего применять).
- `econ_caravan_sea_losses` (`caravan_id` FK CASCADE, `ship_id`, `attack_key`, `lost_groups`, `decided_groups`,
  `loss_pct`, `units_lost`, `created_at`; UNIQUE `(caravan_id, attack_key)` — потеря одного налёта применяется один раз).
- Откат: `alembic downgrade 053_sea_storms_raids` (морские караваны в пути лучше сначала отменить).

### Параметры (JSON `econ_sim_settings.params`, группа «Морские караваны»)

`caravan_sea_freight_pct` 0..50 (5.0 — фрахт = `floor(стоимость × pct / 100)`), `caravan_sea_wait_hours` 1..168
(24 — ожидание корабля в порту, потом отмена с возвратом), `caravan_sea_loss_pct` 0..100 (25.0 — доля груза, которую
уносят монстры, если проиграли все группы защитников; при нескольких группах — пропорционально доле проигравших среди
решённых: `pct × lost / (won + lost)`).
`caravan_no_path_abstract` 0..1 (1 — пара без сухопутной дороги и без морского пути торгует по-старому, абстрактным
караваном без фрахта, пока мир не дорисован; 0 — такой сделки нет).

### Планирование и отправка

| Пара (ворота продавца ↔ ворота покупателя) | Итог |
|---|---|
| Есть сухопутная дорога | как раньше: физический или абстрактный (`choose_physical`) |
| Дороги нет, есть морской путь | всегда физический морской караван (нужны `caravan_physical_enabled = 1` и свободный слот `caravan_physical_max_active`) |
| Ни того, ни другого | **сделки нет** (регионы без ворот торговать перестают) |

- Морские пары (`sea_cargo.sea_pairs`, раз за прогон): по каждому активному кораблю с трюмом план на `2 × stops`
  рейсов; пара (A, B) — если B достижим из A без возврата в A; минимальное число зон. `RoutePlanner.sea_route` выбирает
  минимум `len(суша1) + len(суша2) + зоны`. Планировщик строится всегда; сбой → в этом прогоне караваны не идут.
- Фрахт платит **покупатель** при отправке: `cost = value + duty + freight`. Морская строка: `route = суша1 + суша2`,
  `sea_stage = "to_port"`, порты, `freight`. Путь пропал к отправке → `skipped` (сделки нет).

### Этапы морского каравана

```
to_port (шаги по суше) ──► waiting (в порту посадки, next_move_at NULL)
waiting ──► aboard  (sea pass: отплытие корабля, который идёт в порт высадки, есть место в трюме)
waiting ──(caravan_sea_wait_hours)──► cancelled sea_wait_expired      (caravan pass)
aboard  ──► landed  (sea pass: у причала порта высадки, нет активного налёта игроков; фрахт списан)
aboard  ──(корабль удалён / выключен / сменил маршрут / аварийная высадка)──► stranded ──► cancelled sea_route_lost
landed  ──► arrived ──► deliver_physical
```

- Отмена (`cancel_physical`): товар `units − stolen_units − sunk_units` — продавцу, `paid − raid_paid −
  freight_paid` — покупателю, охрана без оплаты. Доставка: платёж из `paid − freight − raid_paid`; невзятый фрахт
  (теоретически) — обратно покупателю.
- Морской проход игнорирует выключатель экономики (груз не застревает на палубе); шаги по суше, отмены по сроку /
  «застрял» и доставка — по выключателю (проход караванов).
- Охрана-игроки плывут с караваном без билета (блокировка `caravan_escort`), сходят с ним. По решению пользователя
  **охрана-игроки дерутся с морскими монстрами** наравне со всеми на палубе (CS и battle-service не отсеивают
  блокировку `caravan_escort` для морского налёта); NPC-охрана каравана с монстрами не дерётся.

### Деньги: фрахт (операция `caravan_freight`, «Фрахт каравана»)

При выгрузке (в транзакции корабля): эскроу → казна региона **порта посадки** `F − налог` + казна страны
`core.tax_amount(F, country_tax_rate)` (явная нога — `caravan_escrow` не источник налога); порт без страны / региона —
всё в регион / мир. Ключ `caravan:c<id>:freight`, `apply_tax=False`; затем `freight_paid = F`. Сорвавшийся рейс фрахт
не берёт. Под-инвариант эскроу: `escrow == Σ(paid_purse + paid_treasury − raid_paid − freight_paid)` по `in_transit`.
`caravan_freight` добавлен в `CARAVAN_OP_TYPES` всех 4 копий `econ_core.py` (`scripts/check_econ_copies.sh`).

### Налёт игроков в море (`caravan_raid_crud`)

- Налёт на караван в трюме (`sea_stage = "aboard"`) идёт на палубе как на суше (охрана, пост B1, добыча, репутация),
  но **преступление — по законам края порта отправления**: `raid.region_id` = регион `ship.docked_port_id` (у причала)
  или `ship.last_port_id` (в море) — `crime_location` / `departure_port`, чтение `sea_ships` без блокировки; корабль
  не найден → регион локации налёта. Налёт на ждущий в порту караван — как на суше.
- Добыча (`_pay_out`): остаток считается как `units − stolen_units − sunk_units`, марки ограничены
  `econ_caravan.raid_marks_cap(paid, freight, raid_paid)` — фрахт порта налётчикам не достаётся.
- A1 `caravans_here`: + `sea_stage`; у `waiting` / `aboard` `departs_in_sec = null` (уходит с кораблём, не по
  таймеру). Вид охраны C3 (`escort_job`): + `sea_stage`, `sea_split_index`, `sea_board_port_name`,
  `sea_alight_port_name`, `ship_name`; у `waiting` / `aboard` `next_move_in_sec = null`.

### Потеря груза от монстров (`sea_raid_crud.apply_cargo_loss`)

- Когда **все** строки налёта (`attack_key`) финальны: `lost` = проигравшие группы, `decided` = выигравшие +
  проигравшие (aborted / expired не считаются; 0 решённых → потерь нет). Каждый караван из `caravan_ids` в пути теряет
  `econ_caravan.cargo_loss_units(units − stolen − sunk, caravan_sea_loss_pct, lost, decided)` =
  `floor3(остаток × pct/100 × lost/decided)` → `sunk_units`, строка `econ_caravan_sea_losses`. Затем
  `cargo_settled_at` на всех строках налёта. Деньги не двигаются: продавцу платят полностью, покупатель получает меньше.
- Вызывается после `settle` в колбэке (`battle_result`) и опросе (`_poll_one`), страховка — `cargo_followups` в
  `raid_followups` (финальные налёты без `cargo_settled_at`, пачка 200; статистика прохода `cargo_settled`).
  Повтор / гонка — no-op (UNIQUE + `cargo_settled_at`).
- Пустая палуба → нападения нет (`raid_repelled`, строк нет) → груз цел.
- Охране — WS `caravan_escort`, `event = "cargo_sunk"`: «Часть груза утащили в пучину: …».

### Глобальный порядок блокировок (заменяет FEAT-212 3.15 / FEAT-213 3.7 для этих таблиц)

`sea_ships (asc) → sea_passes → econ_regions → econ_region_goods → econ_region_events → econ_caravans (asc) →
econ_caravan_raids → econ_caravan_escorts (asc) → econ_caravan_sea_losses → sea_raids → … (цепочка FEAT-207) … →
characters (asc, ОДИН отсортированный вызов на транзакцию) → econ_accounts (asc) → character_attributes`.
Коротко: корабль → места → караваны → охрана → персонажи → счета. Транзакция корабля не берёт блокировки регионов /
товаров / налётов на караваны; ни один путь караванов / налётов / доставки не блокирует `sea_ships`.

### API (дополнения, обратно совместимы)

- Админ: список / карточка каравана — `sea_stage`, `sea_split_index`, `sea_board_port_id/_name`,
  `sea_alight_port_id/_name`, `sea_ship_id/_name`, `sea_waiting_since`, `sea_wait_deadline`, `sea_boarded_at`,
  `sea_unloaded_at`, `freight`, `freight_paid`, `sunk_units`; в карточке ещё `sea_losses: [{attack_key, units_lost,
  loss_pct, created_at}]`; фильтр `kind=sea`. Карточка дорог: `no_road` — только пары без суши и моря, новый `by_sea:
  [{from_region_id, from_name, to_region_id, to_name, directions, board_port_name, alight_port_name}]`.
- Корабли: `cargo_capacity` в create / update / out, `cargo_aboard` (только чтение); удаление корабля высаживает груз
  (`stranded`), при налёте на караван в трюме → 409 «На корабле идёт налёт на караван — удалите корабль позже».
- Палуба S5: `cargo: [{caravan_id, group_name, alight_port_name}]`; `passengers_count` без охраны каравана.

## Таможня и контрабанда — фундамент (FEAT-216, задача 2)

Схема, константы, параметры и денежные формулы. Маршруты через пост, досмотр, обнаружение, бой и конфискация —
следующие задачи FEAT-216. Модули: `customs_core.py` (чистый: виды боя `raid | customs | patrol`, состояния
`pending | inspecting | cleared`, причины `seized_customs | seized_patrol`, роль НПС `customs`, `detection_chance`,
`patrol_chance`, `caravan_stealth`, `illegal_in`, `is_banned`, `officer_split`, `officer_pool`, `normalize_ban_codes`).

### Миграция `055_customs_smuggling` (revises `054_sea_caravans`; без ENUM/FK, шаги защищены information_schema)

- `econ_caravans` + `is_contraband`, `markup_pct`, `customs_index` / `customs_location_id` (пост на маршруте),
  `customs_state`, `customs_until`, `duty_paid` (пошлина, уплаченная на посту), `duty_op_id`,
  `customs_alert_officer_id`, `customs_alert_until`, `seized_region_id`, `seized_country_id`;
  индекс `ix_econ_caravans_contraband (is_contraband, status)`.
- `econ_caravan_raids` + `kind` (`raid` по умолчанию | `customs` | `patrol`), `officer_paid`, `seized_done`;
  UNIQUE `uq_econ_caravan_raids_caravan` остаётся — один бой на караван любого вида.
- `econ_country_bans (country_id, group_code)` — запрещённые к ввозу группы товаров; `econ_customs_officers`
  (PK `character_id`, `country_id`, `npc_id`, `location_id`, `status active | resigned`, `seizures`, `earned`).
- Сиды: действие репутации `customs_seizure` «Конфискация контрабанды» (+20, порядок 57); вес роли `customs` −300 в
  `reputation_npc_role_weights` (только если таблица уже заполнена). Константы: `law_core.CRIME_SMUGGLING =
  "smuggling"`, `shadow_core.SOURCE_CUSTOMS_SEIZURE = "customs_seizure"`, `reputation_core.ACTION_CUSTOMS_SEIZURE`
  (+ роль `customs` в `DEFAULT_NPC_ROLE_WEIGHTS`; копия LS идентична).
- Откат: `alembic downgrade 054_sea_caravans` (удаляет таблицы, колонки, индекс и сиды).

### Деньги

- Новые операции `caravan_duty` (эскроу → казна страны назначения, пошлина на посту) и `caravan_seizure` (эскроу →
  казна страны конфискации + доля таможенников) в `CARAVAN_OP_TYPES` всех 4 копий `econ_core.py` (и в
  `econ_contract_cases.py`).
- Под-инвариант эскроу: `escrow == Σ(paid_purse + paid_treasury − raid_paid − freight_paid − duty_paid)` по
  `in_transit` (`escrow_expected`).
- `econ_caravan.settled_duty(customs_state, duty_paid)` — пошлина считается уплаченной только в состояниях
  `inspecting` / `cleared`, иначе `None`. `remaining_payout(..., duty_paid=None)`: `None` — как раньше; число →
  продавцу `paid − freight − raid_paid − duty_paid`, пошлина при доставке 0. `refund_split(..., duty_paid=0)` и
  `raid_marks_cap(..., duty_paid=0)` вычитают уплаченную пошлину (возврата и добычи с неё нет). Вызовы:
  `deliver_physical`, `_cancel_legs`, `caravan_raid_crud._pay_out`, `caravan_escort_crud._seller_part`.

### Параметры (JSON `econ_sim_settings.params`, `CUSTOMS_PARAM_KEYS` → та же карточка караванов)

`customs_enabled` 0..1 (1), `customs_inspection_minutes` 0..240 (30), `customs_contraband_share` 0..1 (0.3),
`customs_contraband_markup_pct` 0..500 (50), `customs_caravan_stealth` 0..200 (20), `customs_detect_base_pct` 0..100
(35), `customs_detect_min_pct` / `customs_detect_max_pct` 0..100 (5 / 90; min ≤ max, иначе 400),
`customs_patrol_detect_pct` 0..100 (5), `customs_alert_minutes` 1..60 (10), `customs_officer_share` 0..1 (0.2),
`customs_seizure_fame` 0..1000 (30), `customs_smuggler_fee_share` 0..0.5 (0.10), `customs_smuggling_wanted_points`
0..1000 (40).

## Таможня: планирование и маршруты (FEAT-216, задача 3)

- Загрузка (`economy_caravan_crud`): `load_bans` → `{страна: frozenset(групп)}` (нет таблицы → `{}`), лежит в
  `Snapshot.bans`; `load_customs_posts` → посты `Locations.is_customs` по странам (страна поста —
  `econ_ledger.resolve_location`) + таможенные порты (`is_customs AND is_port`); нет колонки (рассинхрон деплоя,
  фикстуры) → постов нет. `region_gates` дополнительно отдаёт `country_id` края.
- `RoutePlanner` (посты грузятся только при `customs_enabled = 1`): `legal_route(A, B) → (route, customs_index,
  reason)` — иностранный законный караван в страну с постами идёт через пост P этой страны с минимальной суммой
  `leg(ворота A, P) + leg(P, ворота B)` (ничья — по id), не длиннее `caravan_route_max_steps`; пост недостижим →
  сухопутного пути нет (дальше море, дальше `caravan_no_path_abstract`). Внутренние караваны пост не посещают.
  `sea_route` — вторая сухопутная часть проходит порт высадки, если он пост страны назначения, иначе лучший
  `leg(высадка, P) + leg(P, ворота)`; `SeaRoute.customs_index`. Контрабанда: `contraband_route` /
  `contraband_sea_route` обходят все посты всех стран, ворота покупателя и порт высадки не могут быть постом (ворота
  продавца и порт посадки — могут); `contraband_reach` — суша, иначе море, иначе нет (физических караванов нет → нет
  контрабанды; абстрактной контрабанды не бывает). `route()` — прежняя дорога без правила постов (админ «Дороги»).
  Таможня выключена или постов нет → маршруты как раньше.
- `econ_caravan.plan_caravans(..., bans, contraband_reach)`: иностранная сделка законна, если пара открыта и группа не
  запрещена в стране покупателя; заблокированная (закрытая пара или запрет) уходит контрабандистам, если
  `customs_enabled`, `customs_contraband_share > 0` и `contraband_reach` вернул путь: `caravan_travel_foreign`,
  пошлина 0, цена `contraband_price(цена, customs_contraband_markup_pct)`, объём ≤ `share × min(нужда, излишек)`.
  Законные кандидаты идут раньше контрабандных; любой контрабандный план (суша или море) занимает физический слот
  (`sea_slots`). `bans=None` и `contraband_reach=None` → план как до FEAT-216. Открытая пара без законного пути
  (например, пост недостижим) контрабандой не становится.
- `econ_tick._caravan_pass`: с таможней передаёт `bans` и `contraband_reach` (у слепого предплана — «всегда суша»,
  чтобы ранний выход не терял контрабанду).
- `dispatch`: законный план пропускается, если группу успели запретить; физический законный караван с постом на
  пути получает `customs_index`, `customs_location_id`, `customs_state = 'pending'`. Контрабандный план
  перепроверяется (таможня и физические караваны включены, пара иностранная и всё ещё заблокирована, есть путь в
  обход постов того же вида, есть свободный слот), всегда физический (без `choose_physical`), пишет
  `is_contraband = 1`, `markup_pct`; в метаданных операции отправки (только для админа) — `contraband`.

## Таможня: досмотр на посту (FEAT-216, задача 4)

- `customs_crud.start_inspection(db, row, now, params)` — караван дошёл до `route[customs_index]` в состоянии
  `pending`: `charge_duty` (операция `caravan_duty`, эскроу → казна страны назначения / мира, без налога, ключ
  `caravan:c<id>:duty`, сумма = `remaining_payout(..., duty_paid=None)` — после набега до поста пропорционально
  меньше; пошлина 0 → без операции), `duty_paid`, `duty_op_id`, `customs_state = 'inspecting'`,
  `customs_until = now + customs_inspection_minutes`, `next_move_at = customs_until`. При 0 минут — пошлина без
  остановки (`cleared` сразу).
- `caravan_pass.step_caravan`: шаг на индекс поста запускает досмотр вместо прибытия/дальнейшего хода (исход
  `inspecting`, счётчик в статистике прохода); первый срочный шаг после `customs_until` переводит в `cleared` и дальше
  как обычно (пост — конечный узел → прибытие и доставка). Пост в воротах продавца (`customs_index = 0`) — досмотр на
  первом срочном шаге. Доставка после поста платит продавцу `paid − freight − raid_paid − duty_paid`, второй пошлины
  нет; отмена после поста возвращает покупателю всё, кроме уже уплаченной пошлины.
- `sea_cargo`: высадка в таможенном порту (`customs_index == sea_split_index + 1`) не прибывает и не планирует шаг —
  после фрахта в той же транзакции `start_inspection` (счета последними).
- Набег во время досмотра разрешён; `settle_raid` ставит `next_move_at = max(now + шаг, customs_until)`.
- `held_by` → `"customs"` при открытой тревоге таможенника (`customs_alert_officer_id` + `customs_alert_until > now`,
  выставит задача 7); такая задержка не трогает `hold_started_at` (окно поста RP).
- `GET /caravans/here`: состояние `inspection` (`departs_in_sec` — до конца досмотра), поля `can_inspect` (только у
  встревоженного таможенника при открытой тревоге) и `inspect_in_sec`. `GET /caravans/escort`: состояние
  `inspection` (`next_move_in_sec` до конца досмотра) и `is_contraband` (только своя работа охранника).
- Админка караванов: `is_contraband`, `markup_pct`, `customs_state`, `customs_index`, `customs_location_id/name`,
  `customs_until`, `duty_paid`, `customs_alert_until`, `seized_region_id/name`, `seized_country_id/name`; у налёта
  `kind`, `officer_paid`; `held_by` может быть `customs`; фильтр списка `kind=contraband`.

## Таможня: служба таможенника и запреты стран (FEAT-216, задача 5)

Модули: `customs_crud.py` (служба + админка запретов; разделы для досмотра/конфискации добавят задачи 4 и 7),
`customs_api.py` (роутер подключён в `main.py` ПЕРВЫМ — `/admin/economy/caravans/customs` должен победить
`/admin/economy/caravans/{caravan_id}` из `caravan_api`), `customs_schemas.py`. Роль НПС «Таможенник» —
`npc_role = "customs"` (`customs_core.CUSTOMS_ROLE`). Блокировки: `econ_customs_officers(row) → characters(row)`;
`econ_country_bans` не блокируется (замена = DELETE + INSERT в одной транзакции).

| Метод | Путь | Доступ | Ответ |
|-------|------|--------|-------|
| GET | `/characters/customs/officer/{npc_id}?character_id=` | JWT + владелец, гейт «Диалог с НПС», тир НПС | `{npc_id, country_id, country_name, location_id, job, can_enlist, reason, params{officer_share, alert_minutes}}` |
| POST | `/characters/customs/officer/{npc_id}/enlist` `{character_id}` | то же | 201 `{job}` |
| POST | `/characters/customs/resign` `{character_id}` | JWT + владелец | `{ok: true}`; 409 «Вы не служите на таможне» |
| GET | `/characters/customs/job?character_id=` | JWT + владелец | `{job}` (`null`, если не служит) |
| GET | `/characters/admin/economy/caravans/customs` | `economy:read` | `{countries[{country_id, name, banned_groups[], posts[{location_id, name, is_port}]}], groups[{code, name}]}` |
| PUT | `/characters/admin/economy/caravans/customs/{country_id}` `{banned_groups[]}` | `economy:settings` | элемент страны; 404 страна, 400 неизвестная группа / больше 64 |

`job` = `{country_id, country_name, status: "active", enlisted_at, seizures, earned}` — только действующая служба.
Порядок проверок найма: владелец/игрок → НПС с ролью `customs` жив (404) → та же локация (400) → локация НПС в
регионе со страной (404) → гейт «Диалог с НПС» по HTTP без открытой транзакции (403 / 503) → тир НПС (403) → уже
служит (409) → блокировка активности / бой (409) → розыск в регионе НПС (403) → репутация ≥ «Скиталец» (403).
Уволиться можно всегда и откуда угодно; повторный найм переиспользует строку (счётчики `seizures` / `earned`
сохраняются). Посты читаются из `Locations.is_customs` с откатом на «постов нет», если колонки ещё нет.

## Таможня: обнаружение, бои, конфискация, последствия (FEAT-216, задача 7)

**Проверка на шаге** (`caravan_pass._customs_checks`, шаг 4a — после шагов, до доставки). Только контрабандные
караваны, которые на этом проходе *сдвинулись* (исход `moved`, не конечный узел); при `customs_enabled = 0` или
идущем прогоне экономики (`econ_tick_runs.status = 'running'`) шаг пропускается целиком. Караван незаконен в стране
локации, если это страна назначения или группа товаров там запрещена (`customs_core.illegal_in`).
`customs_crud.check_caravan`: 1) таможенники на вахте в этой локации (`econ_customs_officers` активные этой страны,
игрок, без блокировки активности, не в бою, не в розыске в регионе локации; по возрастанию id) — бросок каждого
`detection_chance(customs_detect_base_pct, внимательность, скрытность каравана, min, max)`, где внимательность =
`stealth_reduction_pct` эффективной скрытности таможенника, скрытность каравана = `customs_caravan_stealth` + лучшая
эффективная скрытность активных охранников; первый успех → тревога (`customs_alert_officer_id`,
`customs_alert_until = now + customs_alert_minutes`; `held_by = "customs"`), CharacterLog и уведомление только ему
(WS `customs_alert`, категория `system`, `data{character_id, caravan_id, location_id, inspect_in_sec}`);
2) иначе один бросок стражи в локации (`law_crud.guards_at`, не в бою, ≤ 5) с шансом
`patrol_chance(customs_patrol_detect_pct, скрытность, customs_detect_max_pct)`: нет активных охранников-игроков →
конфискация без боя; есть → автоматический бой «стража против охраны» (`battle_client.create_customs_battle` с
`enforcer_npc_ids`, через `asyncio.run`, без мобов каравана); BS 409 «Защитников каравана нет» → строка боя удаляется,
конфискация без боя; другая ошибка → строка удаляется, караван идёт дальше. Сид RNG — `customs_crud.rng()`.

**Досмотр таможенником (C5).** `POST /characters/caravans/{caravan_id}/inspect` `{character_id, group=false}` (JWT +
владелец; nginx-лимит `caravan_raid_limit`) → 201 `{raid_id, battle_id}`. `customs_crud.begin_inspection`: персонаж —
действующий таможенник; блокировка активности / бой → 409 со своим текстом; всё остальное (не контрабанда, не
в пути, тревога не его или истекла, он не в локации каравана, бой уже был) — один и тот же 404 «Здесь нечего
досматривать». Строка `econ_caravan_raids` `kind = 'customs'`, тревога снимается сразу (при сбое не возвращается);
дальше как налёт: `spawn_guards` (мобы каравана + активные охранники) → BS `customs-fight` (лидер = таможенник,
`group` = его свободный отряд) → `mark_fighting`; ошибки BS 4xx пробрасываются, 5xx/транспорт → 503, нет пула охраны →
409 «Досмотр сейчас невозможен».

**Итог боя** (`settle_raid`, тот же колбэк / опрос). Для `customs` / `patrol` деньги в Tx 1 не двигаются: `won` →
караван замораживается (`next_move_at = NULL`), охранники в бою выбывают (`fallen`), атакующим-игрокам «Контрабанда
задержана»; `repelled` → караван идёт дальше, «Контрабандисты отбились», выжившим охранникам «Досмотр отбит!»
(надбавка за отбитый бой — как у налёта). Тюков, долей налёта, очков фракций нет; окно победы
(`/caravans/raids/by-battle`) отдаёт `raid = false`.

**Конфискация** (`customs_crud.confiscate`, операция `caravan_seizure`, ключ `caravan:c<id>:seize`, без налога; в
отдельной транзакции; откладывается, пока идёт прогон экономики). Блокировки: `econ_regions (изъятие, откуда, куда)
→ econ_region_goods → econ_caravans → econ_caravan_raids → econ_caravan_escorts → econ_customs_officers →
characters (один отсортированный вызов) → econ_accounts`. `R = paid_total − raid_paid − freight_paid − duty_paid`;
`customs`: `floor(R × customs_officer_share)` делится поровну между игроками-атакующими (остаток — стране),
`patrol` — всё стране изъятия (регион/страна локации боя; на палубе — регион порта отправления; без страны — мир).
Покупателю ничего не возвращается. Товар `units − stolen − sunk` → склад региона изъятия (если он участвует в
экономике), иначе обратно в регион продавца, иначе списывается. Караван `cancelled`, `cancel_reason =
seized_customs | seized_patrol`, `seized_region_id / seized_country_id`, `finish_op_id`; активные охранники
`cancelled` без оплаты («Караван конфискован — оплаты не будет»); у налёта `seized_done = 1`, `officer_paid`;
у таможенников `seizures + 1`, `earned + доля`. Выигранный бой, чей караван уже исчез, просто закрывается
(`seized_done = 1`).

**Последствия** (law step после конфискации — для этих видов `law_done` ставится только при `seized_done = 1`):
`customs_crud.consequences` — преступление `smuggling` (reported, `customs_smuggling_wanted_points`, ключ
`law:smuggling:r<raid>:<cid>`) в регионе изъятия каждому охраннику каравана со статусом `fallen` / `cancelled`;
для `customs` — слава `customs_seizure_fame` (источник `customs_seizure`, ключ `fame:customs:r<raid>:<cid>`) и
действие репутации `customs_seizure` (с эхом) в регионе изъятия каждому игроку-атакующему. Конфискация без боя
(патруль) — без преступлений и наград.

**Маскировка.** Признак контрабанды не попадает в `caravans_here` (у всех, кроме встревоженного таможенника,
`can_inspect = false`), в тексты налётчиков и в ответы инспекта (один 404).

## Свои корабли, абордаж, НПС-пираты (FEAT-217)

Последний морской этап. Источник истины — `features/FEAT-217-player-ships-pirates.md` §3. Чистая логика —
`sea_owned_core.py` (без БД: классы, диапазоны, `boarding_groups`, `boarding_outcome`, корпус, ремонт/восстановление,
команда, ближайший порт, отказ в стоянке, доля марок, сезонный множитель пиратов, `clean_ship_name`).

### Миграция `056_player_ships` (revises `055_customs_smuggling`; без FK, идемпотентные проверки)

- `sea_ship_classes` (сид по `code`: шлюп / бриг / галеон, редактирует админ, не удаляется — `is_active`).
  Характеристики копируются на корабль при покупке (места, матросы, трюм, минуты на зону, `hull_max`); цена, цена
  ремонта за единицу и минимальная команда читаются вживую по `class_id`.
- `sea_ships` + `kind` (`line` | `owned`), `owner_character_id`, `class_id`, `home_port_id`, `hull_max`, `hull`,
  `guard_count` (охрана-мобы НПС-линии против игроков-пиратов, 0..5), `npc_sailors`, `voyage_port_id`,
  `ticket_price`, `autopilot`, `last_order_at`, `sunk_at`, `restore_ready_at`, `sink_count`; статус `sunk`.
- `sea_passes.payout_op_id`; `sea_raids.kind` (`monster` | `pirate`), `hull_applied_at` (бэкфилл всем старым строкам —
  без задним числом урона), `loot_done`.
- `sea_pirate_seas` (конфиг НПС-пиратов по морю = регион LS), `sea_boardings` (одна атака; UNIQUE
  `active_attacker_id` / `active_victim_id` — один абордаж на корабль) + `sea_boarding_groups` (один бой каждая).
- `sea_settings` + 22 колонки (§3.4, диапазоны в `sea_core`, `SeaParams` / `load_params`; нет колонки → умолчание).

### Корабли игроков (кратко)

Покупка у НПС «Владелец порта» (`npc_role = port_owner`); порт покупки — порт приписки. Палуба создаётся/переиспользуется
через LS `POST /locations/internal/ship-decks` в регионе `player_deck_region_id` (NULL → регион палубы с минимальным id).
Владелец = капитан, должен стоять на палубе; приказы (отплыть, курс в соседнюю зону, встать в порт) пишутся на
заблокированную строку корабля, исполняет проход `sea_pass`. Нет команды/капитана/приказов `owner_idle_minutes` →
автопилот в ближайший принимающий порт (× `autopilot_slow_mult`). Капитан в розыске в стране порта → отказ в
стоянке (кроме пиратских гаваней LS `is_pirate_haven`). Корпус бьют шторма (`hull_storm_pct`), монстры
(`hull_monster_pct`), НПС-пираты (`hull_pirate_pct`), абордаж (`hull_boarding_pct`); урон налётов/абордажей
применяется только внутри `process_ship` под блокировкой корабля. `hull ≤ 0` → потопление: все на борту — в ближайший
по морю порт без сознания (`sink_ko_minutes`), груз потерян, билеты возвращены; восстановление в порту приписки за
`restore_pct` % цены класса + `restore_hours`. НПС-линии чинятся бесплатно при каждой швартовке и восстанавливаются сами.

### Плавание своих кораблей (`sea_owned_pass.py`, приказы в `sea_owned_api.py`)

Приказы владельца (JWT + владелец персонажа + владелец корабля) только проверяют и пишут приказ на заблокированную
строку корабля; исполняет проход `sea_pass.process_ship` → `sea_owned_pass.owned_tick` (≤ 25 с). Все места, где
НПС-линии живут по расписанию (`plan`, `sea_pairs`, `board`, `arrive`, `place_captain`, отсрочка в шторм), для
`kind = 'owned'` идут отдельной веткой; поведение НПС-линий не изменилось (общий обход палубы вынесен в
`sea_pass.sweep_deck`).

| # | Метод / путь | Что |
|---|---|---|
| P6 | `GET /characters/sea/ships/{id}/bridge?character_id=` | `OwnedShipOut` + `owner_aboard, crew_count, crew_ok, wage_total, neighbours [{zone_id, name, storm}], ports_here [{id, name, refused, haven}], ports_reachable [ref] (у причала), cargo_waiting / cargo [{caravan_id, group_name, alight_port}], targets [{ship_id, name, kind, can_board, reason}] (`reason` — текст отказа абордажа или null), boarding, hold_until` |
| P9 | `POST .../ships/{id}/depart` `{character_id}` | 202 `OwnedShipOut`; 409 «Капитан должен быть на палубе» / «Не хватает команды: N из M» / «Корабль не в порту» / «Из этого порта не выйти в море»; 402 жалованье |
| P10 | `POST .../ships/{id}/course` `{character_id, zone_id}` | курс в соседнюю зону (`leg_path = [текущая, зона]`, через `zone_minutes` (+ задержка шторма текущей зоны)); снимает автопилот; 409 не в море / бой («На корабле идёт бой») / абордаж / «Туда отсюда не проплыть» / капитан не на палубе |
| P11 | `POST .../ships/{id}/dock` `{character_id, port_id}` | 202; порт текущей зоны, иначе 409 «Этого порта нет в текущей зоне»; розыск → 409 «Порт не принимает: капитан в розыске» |
| P12 / P13 | `POST` / `DELETE .../ships/{id}/cargo/{caravan_id}` | взять в трюм караван, ждущий в этом порту и идущий в порт рейса (не под налётом/таможней, есть место) / вернуть на причал (только погруженный здесь) |

Проход: **отплытие** — владелец на палубе (не без сознания / не в тюрьме), команда (владелец + матросы на палубе +
НПС-матросы) ≥ `min_crew` класса, жалованье `sea_crew_wage` (НПС × `npc_sailor_wage` → казна порта, ключ
`ship:s<id>:wage:t<k>`); отказ снимает `departs_at` и шлёт владельцу уведомление (`depart_refused`, нехватка марок —
`wage_unpaid`). Шторм отплытие своего корабля не откладывает (D6). Обход палубы — общий с НПС-линиями: владелец и
команда плывут без проверки поста, билеты рейса плывут, зайцы — бросок, конвой трюма плывёт, остальных высаживают;
билет без пассажира сгорает и выплачивается владельцу (D7). Затем корабль стоит в зоне порта и ждёт курса.
**Капитан:** владелец исчез / не на палубе / без сознания / в тюрьме, или нет приказов `owner_idle_minutes` при
стоящем корабле (D9) → автопилот в ближайший принимающий порт (BFS по зонам, время зоны × `autopilot_slow_mult`;
уведомление `autopilot`). **Шаг:** обычный `sea_pass.step` (эффекты зоны те же); простой курс заканчивается входом в
зону (корабль ждёт следующего приказа). **Стоянка** (`dock_owned`): отказ, если владелец в розыске в любом регионе
страны порта (`law_crud.wanted_in_country`) и порт не пиратская гавань (LS `Locations.is_pirate_haven`, нет колонки →
гаваней нет) — уведомление `dock_refused`; на автопилоте отказ ведёт в другой принимающий порт, а если такого нет —
корабль всё равно встаёт. Конец рейса: билеты до этого порта → `sea_owner_payout` владельцу (уведомление
`voyage_paid`), остальные → `sea_owner_refund`; держатели билетов сходят на берег (проверка закона порта), трюм:
груз для этого порта выгружается (фрахт `caravan_freight` целиком владельцу, без налога), прочий высаживается
(`stranded` → отмена проходом караванов); `voyage_port_id` сбрасывается. Между рейсами каждый проход возвращает на
причал груз, чей порт высадки уже не порт рейса или который ждёт в трюме дольше `caravan_sea_wait_hours`.
Владелец удалён → корабль встаёт на автопилоте и выключается (`blocked_reason = owner_missing`); стоящий у причала
корабль без владельца выключается на ближайшем проходе.

### Корпус, потопление, восстановление (`sea_owned_pass.hull_tick`, все корабли — и НПС-линии)

В начале `sea_pass.process_ship` (корабль заблокирован, палуба есть): **отложенный урон** — завершённые атаки
`sea_raids` корабля (все группы `attack_key` финальны, `hull_applied_at IS NULL`): `hull_monster_pct` (kind
`monster`) / `hull_pirate_pct` (kind `pirate`) от `hull_max` × проиграно/решено групп (ceil; прерванные не в счёт;
одна строка `lost` без боя — полная доля) и завершённые абордажи, где корабль — жертва, с `hull_damage > 0`
(абсолютный урон, его пишет задача #7). Захват — условный `UPDATE … SET hull_applied_at` в транзакции корабля
(порядок: пассажиры → трюм → `sea_raids` → `sea_boardings`), поэтому урон применяется ровно один раз; затонувший
корабль и стоящая у причала НПС-линия захватывают строки без урона. **Шторм**: каждое действительное вхождение в
штормовую зону снимает `hull_storm_pct` от `hull_max` (`sea_pass._zone_effects`); корпус 0 — дрейф и бросок монстров
пропускаются, потопление в конце того же прохода. НПС-линия при каждой швартовке (`sea_pass._dock`) чинится до
`hull_max` бесплатно.

**Потопление** (`hull ≤ 0`, стоящая у причала НПС-линия не тонет): место высадки — порт стоянки, иначе ближайший по
морю порт от зоны крушения (любой, розыск не важен), иначе `landing_target`. Все на палубе, кто не в бою, —
`put_ashore` (проверка закона порта, кроме запасного места) + без сознания `sink_ko_minutes` (только продлевается);
уведомление `sunk` с `location_id`. Трюм (кроме каравана под активным налётом — он тонет на следующем проходе):
`sunk_units += остаток`, строка `econ_caravan_sea_losses` (`attack_key = sink:s<id>:<n>`, 100 %), `sea_stage = 'sunk'`,
караван «на месте высадки» в конце маршрута (`arrived_at`) — проход караванов доставляет его с 0 единиц (продавцу
платят, покупатель ничего не получает, неснятый фрахт — обратно покупателю); конвой — на берег, уведомление
`cargo_sunk`. Все активные билеты возвращаются (`sea_owner_refund` из «Билетов в пути» / `sea_refund` у НПС-линий),
прочие пропуска (в т.ч. команда своего корабля) — `completed`. Корабль: `status = 'sunk'`, `sunk_at`, `sink_count + 1`,
`hull = 0`, `last_port_id` = место высадки, зона/путь/стоянка/удержание/автопилот/рейс сброшены; НПС-линия —
`restore_ready_at = now + restore_hours`, свой — `NULL` (ждёт оплаты P4); владельцу не на палубе — уведомление
`sunk`. `plan()` затонувшего корабля пуст (билеты, матросы, зайцы, планировщик караванов — нет); капитан НПС-линии не
переставляется до восстановления. Каждый проход по затонувшему кораблю высаживает (без сознания) тех, кого бой
удержал на палубе, и топит оставшийся трюм. **Восстановление** (`restore_ready_at ≤ now`): свой — у причала порта
приписки, НПС-линия — на первой остановке (`stop_index 0`, вперёд, отплытие через `boarding_minutes`); `hull =
hull_max`; владельцу — `ship_restored`. Порт пропал → корабль остаётся затонувшим (лог, повтор).

### Абордаж и НПС-пираты

- Абордаж (игрок-пират): бой BS `POST /battles/internal/sea-boarding`, колбэк `POST
  /characters/internal/sea/boarding-result`; бои `n = min(max(⌈A/5⌉, ⌈D/5⌉), A, D)`, стороны поровну; пираты
  победили, если выигранных боёв больше проигранных. Добыча: тюки из трюма (налёт `econ_caravan_raids.kind =
  boarding`), `boarding_marks_pct` % марок каждого проигравшего игрока (в обе стороны). Преступление `piracy`
  (`piracy_wanted_points`) в регионе порта отплытия жертвы. Нельзя: у причала, в шторм, при налёте монстров, второй
  пират на ту же жертву.
- Реализация — `sea_boarding.py` (задача #7). P14 `POST /characters/sea/ships/{id}/board` `{character_id,
  target_ship_id}` → 201 `{boarding_id, battles: [{battle_id}], free_win}`: транзакция старта (оба корабля asc id,
  проверки `attacker_refusal` / `target_refusal`, строки `sea_boardings` + `sea_boarding_groups`, удержание обоих
  кораблей как при налёте), затем по каждой группе после коммита: охрана-мобы НПС-линии (`guard_count`, шаблон из пула
  охраны караванов по `recommended_level` зоны) спавнятся на палубе жертвы, вызов BS; BS 409 «Палубу некому
  защищать» → группа `free_win`, прочие отказы → `aborted`. Все группы сорвались: BS недоступен → 503 «Абордаж
  временно недоступен», иначе 409 с текстом BS (абордаж `aborted`, без преступления). Нападающие — владелец + члены
  команды на палубе пирата; защитники — все годные игроки на палубе жертвы; места защитников — **сначала игроки (по
  id), затем охрана** (D10). Палубу некому защищать (ни игроков, ни охраны) → абордаж сразу `won`, без боя.
- Итог (I1 / опрос через 2 мин / «залипший» `starting` > 10 мин → привязка к бою по `battles.sea_boarding_id` или
  `expired`): когда все группы финальны — D2; при победе пиратов `hull_damage = ceil(hull_max × hull_boarding_pct)`
  (применяет следующий проход по жертве). Затем добыча (`loot_done`; откладывается, пока идёт экономический прогон):
  каждый караван из снимка трюма, всё ещё на борту жертвы и без строки налёта → `econ_caravan_raids` (`kind =
  boarding`, `won`, `law_done = faction_done = guards_despawned = 1`) + `caravan_raid_crud._pay_out` (тюки + марки
  эскроу; тюки доставляет и довозит проход караванов); марки D1 — операция `sea_boarding_loot` на каждого
  проигравшего (ключ `boarding:b<id>:c<loser>`). Закон (`law_done`) — `piracy` каждому вставшему в бой пирату
  (ключ `law:piracy:b<id>:<cid>`), нет региона → без преступления. Хвосты — `sea_boarding.boarding_followups` в конце
  `sea_pass.run_pass`. `sea_raid_crud.has_active_fight` (налёт ИЛИ абордаж) держит корабль в `release_hold` и
  блокирует бросок монстров.
- WS `sea` (события): старт — `boarding` обеим сторонам со ссылкой на свой бой (пиратам `location_id` = своя палуба);
  победа пиратов — жертвам `boarding_won`, пиратам `boarding_free` (и при победе без боя); отбит — защитникам
  `boarding_repelled`, пиратам `boarding`; сорвался — пиратам `boarding`, защитникам `boarding_repelled`.
- НПС-пираты — вид морского налёта (`sea_raids.kind = 'pirate'`): бросок на эффективном входе в зону по конфигу моря
  (`sea_pirate_seas`, × `pirate_season_mult_<сезон>`), не в «гаванных водах» (`pirate_skip_harbour_zones`); потеря
  груза `pirate_cargo_loss_pct`, марки проигравших игроков (`pirate_marks_pct`) уходят из игры.

### Деньги (econ_core ×4)

Счёт `sea_escrow` («Билеты в пути»). Операции `SHIP_OP_TYPES`: `ship_purchase`, `ship_repair`, `ship_restore`,
`sea_crew_wage` (с налогом, в казну порта), `sea_owner_fare` / `sea_owner_payout` / `sea_owner_refund` (через
эскроу, без налога), `sea_boarding_loot`. Фрахт на своих кораблях — `caravan_freight` сразу владельцу. Инвариант:
`balance(sea_escrow) == Σ fare` билетов своих кораблей без выплаты и без возврата.

### Порядок блокировок (заменяет FEAT-216 §3.3)

`sea_ships (asc) → sea_passes → econ_regions → econ_region_goods → econ_region_events → econ_caravans (asc) →
econ_caravan_raids → econ_caravan_escorts (asc) → econ_customs_officers → econ_caravan_raid_shares →
econ_caravan_sea_losses → sea_raids → sea_boardings → sea_boarding_groups → … → characters (asc, ОДИН
отсортированный вызов) → econ_accounts (asc) → character_attributes`. Старт абордажа: оба корабля по возрастанию id →
INSERT абордажа и групп. Итог боя (колбэк/опрос) корабли не блокирует. HTTP (LS палуба, BS бои, CAS, IS тюки) —
всегда вне транзакций.

### Админка (`sea_admin.py`, префикс `/characters/admin/sea`; права `locations:read` / `locations:update`, новых разрешений нет)

| # | Метод / путь | Право | Что |
|---|---|---|---|
| A1 | `GET /ship-classes` | `locations:read` | `{classes: [ShipClassOut]}`, `ShipClassOut = {id, code, name, price, hull_max, capacity, crew_slots, min_crew, cargo_capacity, zone_minutes, repair_price_per_point, deck_image_url, sort_order, is_active, ships_count, created_at, updated_at}`; сортировка `sort_order, id` |
| A2 | `POST /ship-classes` | `locations:update` | `ShipClassIn` (все поля, кроме `deck_image_url` / `sort_order` = 0 / `is_active` = true) → 201 `ShipClassOut`; занятый код → 409 «Класс с кодом «x» уже есть» |
| A3 | `PUT /ship-classes/{id}` | `locations:update` | частичное обновление (не переданы = прежние; `deck_image_url: null`/`""` — убрать картинку) → `ShipClassOut`; 404 «Класс корабля не найден»; удаления нет — `is_active = false` |
| A4 | `GET /pirates` | `locations:read` | `{season, season_mult (пиратский множитель сезона), seas: [{region_id, name, zones_count, is_enabled, attack_pct, mob_template_ids, templates: [{id, name}], pack_size}], boardings: [BoardingAdminOut]}`; море без строки = выкл., 0 %, без шаблонов, стая 3 |
| A5 | `PUT /pirates/{region_id}` | `locations:update` | `{is_enabled, attack_pct 0..100, mob_template_ids (≤ 10, дубли схлопываются), pack_size 1..5}` → строка моря; включено без шаблонов → 400 «Для пиратов нужно выбрать от 1 до 10 шаблонов мобов»; нет шаблона → 400 «Шаблон моба #N не найден»; регион без морских зон → 404 «Море не найдено» |

Границы классов (§3.3): цена 0..10 000 000, `hull_max` 1..100 000, места 0..200, матросы 0..20, `min_crew` 1..20
(и ≤ 1 + матросы + 20 → иначе 400), трюм 0..20, минуты на зону 1..1440, ремонт 0..100 000, `sort_order` 0..100 000,
название 1..100 без `<>`, код `^[a-z0-9_]{2,32}$`, картинка — http(s) до 512 символов; нарушения — 422 с русским
`msg` (свои валидаторы) / стандартный 422 Pydantic для чисел.

`BoardingAdminOut = {id, attacker: {id, name}, victim: {id, name}, zone: {id, name}, status (starting / fighting /
won / repelled / aborted), battles: [{group_no, battle_id, status}], hull_damage, created_at, ended_at}` — активные
(новые сначала) + 20 последних завершённых; то же поле `boardings` добавлено в `GET /weather`, у `raids[]` — `kind`
(`monster` | `pirate`). Нет таблиц 056 → A1–A5 503 «Корабли игроков пока недоступны», в погоде `boardings = []`.

**Дополнения к существующим эндпоинтам (обратно совместимы):**
- `GET/PUT /settings` (A7): 22 поля §3.4 — `player_deck_region_id` (null = не задан; в PUT явный `null` — сбросить,
  не передан — прежний; не регион скрытой страны → 400), `owner_max_ships`, `npc_sailor_wage`, `owner_idle_minutes`,
  `autopilot_slow_mult`, `hull_storm_pct`, `hull_monster_pct`, `hull_pirate_pct`, `hull_boarding_pct`,
  `line_hull_max_default`, `sink_ko_minutes`, `restore_pct`, `restore_hours`, `boarding_marks_pct`,
  `piracy_wanted_points`, `pirate_cargo_loss_pct`, `pirate_marks_pct`, `pirate_skip_harbour_zones` (bool),
  `pirate_season_mult_spring/_summer/_autumn/_winter`; в PUT все необязательны. В ответе ещё `deck_region_options:
  [{id, name, country_name}]` — регионы скрытых стран для выбора.
- Корабли (A1–A4): в ответе `kind`, `owner_id`, `owner_name`, `class_id`, `class_name`, `home_port: {id, name}|null`,
  `hull`, `hull_max`, `guard_count`, `sunk_at`, `restore_ready_at` (у своих кораблей `captain_problem = null`,
  `stops = legs = []`). Создание (только НПС-линии): `hull_max` (по умолчанию `line_hull_max_default`), `hull`
  (по умолчанию = `hull_max`), `guard_count` 0..5. Правка: `hull_max`, `hull` (`hull > hull_max` → 400 «Прочность
  корпуса не может быть больше максимальной»; уменьшение одного `hull_max` обрезает `hull`), `guard_count`. Для
  своих кораблей маршрут/круг → 409 «У корабля игрока нет маршрута — курс задаёт владелец», капитан → 409 «У корабля
  игрока нет НПС-капитана — капитан его владелец», охрана ≠ 0 → 409 «Охрана-мобы бывает только у НПС-кораблей»;
  включение/выключение своего корабля не планирует отплытие и не возвращает билеты (выключение у причала снимает
  приказ `departs_at`). Удаление при активном абордаже (атакующий или жертва) → 409 «Идёт абордаж с участием
  корабля — удалите корабль после его окончания».


## Уникальные мобы (FEAT-227)

Код: `app/unique_mobs.py` (проверки, запись смерти, сброс, админ-список), точки вызова — `crud.py` / `main.py`.

**Понятие.** Шаблон с `mob_templates.is_unique = 1` — одно существо. Правила действуют **только для спавнов не
`'dungeon'`** (`random` — шанс-спавн, `manual` — админ, стаи, моб диалога НПС). Подземелья, налёты на караваны,
морские монстры и пираты спавнят с `'dungeon'` и флаг не замечают (их смерти — не события мира).

* Живая копия одна на весь мир (решение владельца 1): пока копия жива (`alive` / `in_battle`), второй спавн отказан.
* Убитый уникальный моб больше не появляется — ни респавном (одиночным или стаи), ни шанс-спавном, ни вручную —
  пока админ не сбросит смерть.
* По умолчанию уникальны все боссы: бэкфилл миграции 058 + при создании шаблона без `is_unique` значение = `tier == 'boss'`.
  Именные мобы (Главарь «БезКонечности», Мелюзина, Элитная флибустьерша) включаются вручную в админке после деплоя.

**Таблица `unique_mob_deaths`** (без FK, кроме шаблона): `id`, `mob_template_id` (FK → `mob_templates` ON DELETE
CASCADE, индекс `ix_umd_template`), `active_mob_id`, `mob_character_id`, `location_id`, `battle_id`,
`killer_character_ids` JSON (победившая сторона, дубли схлопнуты, не больше 200), `killed_at`, `reset_at`,
`reset_by_user_id`, генерируемая `open_slot` (1, пока не сброшена) + `UNIQUE(mob_template_id, open_slot)` = не больше
одной открытой смерти на шаблон. Таблицу **читает locations-service** (общая БД, только чтение): мировые квесты,
скрытие квестов на мёртвую цель, летопись.

**Запись смерти.** `PUT /characters/internal/active-mob-status/{character_id}` принимает необязательные `battle_id`,
`killer_character_ids` (старые вызовы работают, убийцы тогда `NULL`). `crud.set_active_mob_status` при `dead` для
уникального шаблона и не-`dungeon` копии: `respawn_at = NULL` (таймер шаблона игнорируется) и в том же коммите
`unique_mobs.record_death` — блокировка строки шаблона `FOR UPDATE`, блокирующее чтение открытой смерти, вставка
(страховка — `IntegrityError` по `uq_umd_open` → «уже мёртв», статус всё равно коммитится). Повторный отчёт о той же
смерти новой строки не создаёт и возвращает тот же id. Ответ: `{ok, status, unique_death_id | null}`; при
`unique_death_id` после ответа уходит толчок в locations-service.

**Охрана спавна.** Центральная проверка `unique_mobs.check_can_spawn` вызывается в начале
`crud.spawn_mob_from_template` (не для `'dungeon'`): блокировка строки шаблона (держится до коммита в конце спавна —
два одновременных спавна выстраиваются в очередь), блокирующие чтения открытой смерти и живой копии; отказ —
`unique_mobs.UniqueMobBlocked` (`reason` = `dead` | `alive`).

| Путь | Поведение |
|---|---|
| ленивый респавн одиночек (`get_mobs_at_location`) | уникальные шаблоны не воскрешаются никогда (в т.ч. строки с таймером до 058) |
| шанс-спавн (`try_spawn_at_location`) | правила мёртвых / живых уникальных пропускаются |
| размещение стаи (`POST /admin/mob-packs/place`) | мёртвый или живой уникальный участник → **409** на всё размещение; уникальный участник ставится 1 раз при любом `quantity` |
| респавн стаи (`_respawn_pack`) | без мёртвых уникальных, уникальный ×1 и только если нет живой копии; если спавнить некого — стая остаётся `dead`, `respawn_at = NULL`, старые строки не трогаются |
| `POST /admin/active-mobs/spawn` | **409** «Уникальный моб «X» убит — сбросьте его в разделе «Мир», чтобы вернуть» / «Уникальный моб «X» уже есть в мире» |
| `POST /internal/mobs/spawn` (диалог НПС) | **409** с текстом для игрока: «Противник «X» уже повержен» / «Противник «X» сейчас в другом месте» |

**Админка** (`require_permission("mobs:manage")`):

* шаблоны: в create / update / list / detail поле `is_unique` (в PUT `null` = не менять); в list и detail —
  `unique_state: {dead, killed_at, killer_names}`;
* `GET /characters/admin/unique-mobs?status=alive|dead|all` → `[{template_id, name, tier, avatar, is_unique,
  status: 'alive'|'dead'|'absent', alive_at_location: {id, name}|null, killed_at, killers: [{id, name}], battle_id,
  death_location: {id, name}|null}]`. В список попадают уникальные шаблоны **и** шаблоны с открытой смертью, у
  которых флаг потом выключили. Фильтр `alive` = «не убит» (живой + не размещённый `absent`), `dead` = убитые;
  неизвестный фильтр → 422;
* `POST /characters/admin/unique-mobs/{template_id}/reset` → `{ok: true}`: закрывает открытую смерть (`reset_at`,
  `reset_by_user_id`), моба **не** размещает (спавнить / ставить стаю заново), шлёт толчок в locations-service
  (событие летописи `unique_mob_reset`). 404 «Шаблон моба не найден» / «Моб не уникальный» (нет открытой смерти и
  флаг выключен), 409 «Моб жив». Сброс шаблона с выключенным флагом, но с открытой смертью, разрешён.

Новых разрешений нет (`mobs:manage` уже есть).

## Запрет взаимодействия со своими персонажами (FEAT-239)

**Правило (FEAT-239).** Персонажи одного аккаунта не дают выгоды друг другу. «Один аккаунт» = оба — персонажи игроков (`is_npc = 0`) с одинаковым непустым `characters.user_id`; у НПС, мобов и отвязанных персонажей аккаунта нет — пути с ними не меняются. Админы без исключений. Проверка — модуль `app/account_links.py` (одинаковый контракт в locations / battle / inventory / character / party: `account_key`, `account_keys`, `characters_share_account`, `same_account_character_ids`, `drop_conflicting`); FEAT-240 расширит только `account_keys` (связанные аккаунты). Отказы — 403 с русским текстом (409 — страховка `create_battle` и одобрения админа). Проверки идут до списания гейта, денег и выдачи предметов. Лайки своих постов разрешены.

- Банк: перевод по имени (`economy_bank_crud._recipient`) персонажу своего аккаунта → 403 «Нельзя переводить деньги своему персонажу».
- Охрана караванов: второй охранник одного аккаунта на тот же караван → 409 «Этот караван уже охраняет ваш персонаж»; налёт лидера на караван, который охраняет его персонаж (`caravan_raid_crud.begin_raid`), и досмотр таможенником (`customs_crud.begin_inspection`) → 409 «Нельзя сражаться со своим персонажем» — до спавна охраны / строки налёта.
- Свои корабли: билет (`sea_owned.buy_owned_ticket`) и вступление в команду (`join_crew`) на корабль персонажа своего аккаунта → 403 «Нельзя плыть на корабле своего персонажа». Абордаж корабля своего аккаунта — причина отказа «Нельзя сражаться со своим персонажем» (`sea_boarding.target_refusal`, видна и в списке целей).
- Залог (`law_crud.bail_other`): за персонажа своего аккаунта → 403 «Нельзя вносить залог за своего персонажа» (отменяет решение 6 FEAT-198).

## Судьба жителя — внутреннее применение (FEAT-252)

`POST /characters/internal/npc-fate/apply` (`X-Internal-Token`, префикс `/characters/internal/`) — вызывает locations-service. Тело: `npc_id`, `op_key` (только в лог), `die`, `move_location_id`, `hide`, `set_role` (null — не менять, "" — снять), `bio_append` (≤500). Одна транзакция (`npc_fate.apply_fate`, строка НПС под `FOR UPDATE`):
- смерть «за кадром» — alive→dead без убийц: без репутации, преступления и свидетелей; стражник тоже умирает, его патруль выключается;
- переезд / уход из мира — ORM-присваивание `current_location_id` (+ `house_room_id = NULL`); хук ленты перемещений FEAT-250 НПС пропускает;
- роль — `npc_fate.apply_role_change` (общий с `PUT /characters/admin/npcs/{id}`: снятие телепорт-связей, выключение патруля);
- биография — строка дописывается через пустую строку, только если био ещё не заканчивается ею (повтор безопасен).
Ответ: `{ok, npc_id, changed, before: {npc_status, location_id, npc_role, bio_len}, after}`. Ошибки: 404 «НПС не найден» (нет / не НПС / моб), 409 «Житель сейчас в бою» (только для смерти/переезда/ухода), 422 «Локация не найдена» и неверные комбинации.

## Сопровождение жителя — следование за игроком (FEAT-253, миграция 061)

- Колонка `characters.npc_follow_character_id` (только у НПС, индекс `ix_characters_npc_follow`) — игрок, за которым житель идёт. Пишет только `npc_follow.py`; читают battle-service (нельзя напасть) и locations-service (сверка). Миграция `061_npc_follow`.
- **Следование**: слушатель `before_commit` (`npc_follow._before_commit`, регистрируется импортом в `main.py`) берёт перемещения игроков сессии из `location_events` (ORM и `note_arrivals`) и тем же коммитом двигает их последователей сырым `UPDATE` — без ленты перемещений и без событий заданий для НПС. Перемещение в тюрьму (`tag_move kind=jail`) и заключённый лидер не ведут за собой. Ошибки логируются и проглатываются — переход игрока никогда не ломается.
- `POST /characters/internal/npc-escort/start` `{npc_id, character_id}` → `{npc_id, npc_name, home_location_id, already}`; 404 «Житель не найден», 409 «Житель погиб» / «Стражника сопровождать нельзя» / «Житель уже в пути с другим» / блокировка игрока / «Житель в другой локации» / «Житель сейчас в бою». Повтор тем же игроком — 200.
- `POST /characters/internal/npc-escort/stop` `{npc_id, character_id, return_location_id?}` → `{stopped, returned, reason}`; снимает указатель, только если он на этого игрока; с `return_location_id` отправляет живого жителя домой (в бою — 409, LS повторит). Идемпотентно.
- Указатель снимается: админ сменил локацию или статус НПС (`PUT /characters/admin/npcs/{id}`), смерть в бою (`/internal/npc-status`), судьба FEAT-252 со смертью / переездом / уходом.
- `GET /characters/npcs/by_location` — поле `escorted_by: {id, name} | null` («В пути с …»).

## Тираж наград фракций (FEAT-277)

`faction_rewards._deliver_item` шлёт `check_copies: true`. При 409 `copies_exhausted` доставка закрывается (`done`),
а персонаж получает `price × 2 × quantity` марок: op `faction_payout`, мир → персонаж, ключ
`copies:faction:<delivery_id>` (повтор не платит дважды). Иной 409 — обычный повтор. После коммита игрок получает
уведомление «Этот предмет уже разошёлся по миру — вместо него вы получили N марок» (как за награды заданий; через
сборщик `faction_hooks.collecting`, повторная оплата того же ключа уведомление не повторяет).

Покупка у интенданта (`faction_qm_crud.deliver`) — тоже новая копия: шлёт `check_copies: true`. При 409
`copies_exhausted` покупка сразу возвращается (`refund_after_commit`: запас и марки назад, уведомление), без пяти
повторов; ответ покупки — «Этот предмет уже разошёлся по миру — покупка отменена, марки возвращены».
