# inventory-service

**Порт:** 8004
**Технологии:** FastAPI, SQLAlchemy (sync), PyMySQL, httpx
**Путь:** `/home/dudka/chaldea/services/inventory-service/`

## Назначение

Инвентарь персонажей, система экипировки, каталог предметов, быстрые слоты, использование расходников.

## Структура файлов

```
inventory-service/app/
├── main.py               # FastAPI app, 14 эндпоинтов
├── models.py             # 3 SQLAlchemy модели
├── schemas.py            # Pydantic схемы
├── crud.py               # Бизнес-логика (экипировка, модификаторы)
├── config.py             # Настройки
├── database.py           # SQLAlchemy подключение
├── rabbitmq_consumer.py  # ЗАКОММЕНТИРОВАН
└── requirements.txt
```

## API Endpoints (14 штук)

### Инвентарь
| Метод | Путь | Описание |
|-------|------|----------|
| POST | `/inventory/` | Создать инвентарь + слоты экипировки для персонажа. **FEAT-167 (задача #18): только межсервисный вызов**, требует `X-Internal-Token` (fail-closed: пустой `INTERNAL_SERVICE_TOKEN` → 503 «Internal service token не настроен», неверный/отсутствующий заголовок → 401 «Недействительный internal token»). Единственный вызывающий — character-service `crud.send_inventory_request` (стартовый набор при создании персонажа). До FEAT-167 роут не имел ни одной зависимости: анонимный запрос через gateway доходил до обработчика (422 по схеме, а не 401) и позволял создавать инвентарь и слоты экипировки для произвольного `character_id`. Nginx вторым слоем — точный блок `location = /inventory/` с `limit_except GET HEAD`; остальные роуты `/inventory/` не затронуты |
| GET | `/inventory/{id}/items` | Предметы в инвентаре. **FEAT-171 (I1): приватно** — `get_optional_user` + `require_private_access`: владелец, admin/moderator с `characters:read` и НПС (`user_id IS NULL`). Чужому/гостю → 403 «Эти данные доступны только владельцу персонажа», несуществующему персонажу → 404 «Персонаж не найден» (проверяется первой). Админский редактор персонажей проходит по ветке admin |
| POST | `/inventory/{id}/items` | Админская выдача предмета (с учётом стаков). FEAT-167: JWT + разрешение `items:update` |
| POST | `/inventory/internal/characters/{id}/items` | FEAT-167: та же выдача для межсервисных вызовов, только `X-Internal-Token` (fail-closed: пустой env → 503, неверный заголовок → 401). **FEAT-218:** необязательный `operation_key` (≤128) — выдача ровно один раз, см. «Квитанции операций». **FEAT-272:** необязательный `as_loot: true` — добыча (мобы, подземелья): снаряжение редкости «редкая» и выше приходит неопознанным |
| POST | `/inventory/internal/characters/{id}/items/take` | **FEAT-218:** забрать предметы из сумки «всё или ничего» (сдача квеста «Собрать», доставка НПС), только `X-Internal-Token`. См. «Квитанции операций» |
| DELETE | `/inventory/{id}/items/{item_id}?quantity=N[&identified_only=true]` | Убрать предмет. **FEAT-272:** `identified_only=true` (продажа торговцу/скупщику, бросок на землю из locations-service) берёт только опознанные строки; есть лишь неопознанные → 400 «Неопознанный предмет нельзя продать или выбросить — сначала опознайте его» |

### Экипировка
| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/inventory/{id}/equipment` | Слоты экипировки. FEAT-167: у каждого слота есть `effective_damage` — фактический урон оружия в этом слоте. **FEAT-171 (I2): приватно**, та же зависимость и те же коды, что у `/items`. Тело для владельца/админа прежнее, вместе с рядами `fast_slot_*`. Этим закрыт обход гейта быстрых слотов из FEAT-169 |
| GET | `/inventory/{id}/equipment/public` | **FEAT-171 (I2p): публичная витрина** — `[{slot_type, item: PublicItemCard\|null}]`, доступна всем, включая гостей. Ряды пояса (`fast_slot_*`) отсекаются **на уровне запроса** (`slot_type NOT LIKE 'fast_slot_%'` в `crud.get_public_equipment_slots`), а не пост-фильтром. Ни `effective_damage`, ни `enhancement_*`, ни `socketed_gems`, ни `current_durability`, ни `is_enabled`, ни `item_id`, ни `character_id`. Несуществующий персонаж → 404 |
| POST | `/inventory/{id}/equip` | Экипировать предмет (транзакция с модификаторами). Предмет с `item_level` выше уровня персонажа (`characters.level`) → 400 «Предмет доступен с N-го уровня (у персонажа M-й)». НПС-экипировка админом (`/admin/npc/{id}/equip`) уровень не проверяет. Уже надетое при этом не снимается |
| POST | `/inventory/{id}/unequip` | Снять предмет (обратные модификаторы) |
| POST | `/inventory/{id}/use_item` | Использовать расходник (еду — нельзя, 400 «Еду нужно съесть») |
| POST | `/inventory/{id}/eat-food` | FEAT-164: съесть еду `{inventory_item_id}` → сытость на 24 ч (JWT + владелец) |
| GET | `/inventory/characters/{id}/fast_slots` | Быстрые слоты (пояс). **FEAT-169: JWT + владение** — читать чужой пояс нельзя (401 без токена, 404 «Персонаж не найден», 403 «Вы можете управлять только своими персонажами»). Для сервисов есть internal-двойник (см. ниже) |

### Каталог предметов
| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/inventory/items?q=&item_types=&exclude_types=&resource_subcategory=&page=&page_size=` | Поиск предметов (пагинация); `resource_subcategory` — FEAT-165, неизвестное значение → 422 |
| POST | `/inventory/items` | Создать предмет (включая `gathering_tool` с `tool_category` + 3 бонуса). FEAT-168: принимает вложенные `effects` / `damage_entries` |
| GET | `/inventory/items/{id}` | Предмет по ID. **FEAT-171 (I3): отдаёт тонкую `PublicItemCard`** — `{id, name, description, image_url, rarity, type}`, остаётся анонимным. Жирный шаблон (все `*_modifier`, `price`, `effects`, `damage_entries`, `consumable_action`, `coating_*`) переехал на двойники: для сервисов — `GET /inventory/internal/items/{id}`, для админки — `GET /inventory/admin/items/{id}` |
| GET | `/inventory/admin/items/{id}` | **FEAT-171 (ревью #1):** полная `Item` по JWT с правом `items:read` — для редактора предметов (`ItemsAdminPage/ItemForm`) и экрана рецептов. Тело идентично internal-двойнику и тому, что `GET /inventory/items/{id}` отдавал до FEAT-171. Нужен отдельно от internal-двойника, потому что nginx закрывает префикс `/inventory/internal/` снаружи и браузер туда не попадёт. Форма читает предмет отсюда и потом шлёт `PUT /inventory/items/{id}`: на тонком теле PUT записал бы обратно значения по умолчанию и затёр бы данные предмета |
| PUT | `/inventory/items/{id}` | Обновить предмет (FEAT-165: настройки переработки, переставшие подходить к подкатегории предмета, удаляются в той же транзакции — и как у сырья, и как у результата); FEAT-168: `effects` / `damage_entries` заменяются целиком, но только если клиент их прислал) |
| GET / PUT | `/inventory/admin/items/{id}/conversions` | FEAT-165: настройки переработки сырья (`items:read` / `items:update`), PUT заменяет весь набор |
| GET | `/inventory/admin/items` | **FEAT-210:** весь каталог тонкими строками `ItemAdminListRow` (`id, name, image, item_type, item_rarity, item_level, armor_subclass, weapon_subclass, resource_subcategory, admin_ready, admin_ready_at, admin_ready_by`), по id, без связей; `items:read`. Объявлен **до** `GET /{character_id}/items`, иначе `admin` ловится как `character_id` (422) |
| PUT | `/inventory/admin/items/{id}/read-pages` | **FEAT-225** (заменил FEAT-223 `/read-text`): страницы для чтения у предмета («Прочитать», записка/книга задания), тело `{read_pages: [{title: str \| null, text: str}] \| null}` (≤50 страниц × ≤3000 знаков, заголовок ≤120; null / [] / только пустые страницы — убрать; лишние поля — 422), `items:update`; ответ `{item_id, read_pages, has_read_text}`; 404 «Предмет не найден». См. «Текст для чтения» |
| PUT | `/inventory/admin/items/{id}/ready` | **FEAT-210:** отметка «Готов», тело `{ready: bool}` (лишние поля — 422), `items:update`; ответ `ItemReadyResponse {id, admin_ready, admin_ready_at, admin_ready_by}`; 404 «Предмет не найден». Идемпотентно: повторное `true` не меняет кто/когда, `false` обнуляет всё |
| DELETE | `/inventory/items/{id}` | Удалить предмет |
| GET | `/inventory/{id}/items?item_type=gathering_tool&category=pickaxe` | Фильтр по типу + tool_category (FEAT-128, для модалки выбора инструмента) |
| GET | `/inventory/items/bulk?ids=1,2,3` | Массовый резолв предметов (FEAT-154). **FEAT-171:** отдаёт `PublicItemCard`; поведение и тело не изменились |

### Публичная карточка предмета (FEAT-171 §3.3)

`ItemBulkResponse` повышена до **единственного публичного документа предмета** и получила алиас
`PublicItemCard`: `{id, name, description, image_url, rarity, type}` — ни цены, ни модификаторов,
ни заточки, ни вставок, ни прочности. Строится ровно одной проекцией
`schemas.public_item_card(row)` (`services/inventory-service/app/schemas.py`); любой второй
рукописный список полей — FAIL на ревью. Сейчас проекцию использует `GET /inventory/items/bulk`
(модалка паспорта персонажа), `GET /inventory/{id}/equipment/public` и
`GET /inventory/items/{id}` (Pass B, задача #8).

### Добыча ресурсов (FEAT-128)

#### Player-facing (auth required)
| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/inventory/characters/{character_id}/gathering-skills` | Навыки добычи из БД (Горное дело/Травничество/Лесорубство/Собирательство), lazy-create rows на первом запросе. Видимо read-only на чужих профилях |
| GET | `/inventory/internal/characters/{character_id}/gathering-skills` | FEAT-276: тот же ответ для locations-service (бонусы ранга и порог ранга узла), под `X-Internal-Token` вместо JWT игрока |

#### Internal (FEAT-169: `verify_internal_token` в самом сервисе, Nginx — второй слой)
Все `/inventory/internal/*` требуют заголовок `X-Internal-Token`. Fail-closed: пустой
`INTERNAL_SERVICE_TOKEN` → 503 «Internal service token не настроен», отсутствующий/неверный
заголовок → 401 «Недействительный internal token».

| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/inventory/internal/characters/{cid}/fast_slots` | FEAT-169: пояс персонажа для межсервисных вызовов (battle-service снимает снапшот на старте боя). Ответ идентичен игровому маршруту; проверки владения нет намеренно — у мобов и НПС нет владельца |
| GET | `/inventory/internal/characters/{cid}/items` | **FEAT-171 (I1i):** инвентарь персонажа для межсервисных вызовов (dungeon-service). Тело идентично `GET /inventory/{cid}/items`, включая фильтры `item_type` / `category`. Проверки владения нет намеренно |
| GET | `/inventory/internal/characters/{cid}/equipment` | **FEAT-171 (I2i):** экипировка персонажа для межсервисных вызовов (battle-service: движок боя и расчёт прочности). Тело идентично `GET /inventory/{cid}/equipment` — вместе с `fast_slot_*` и `effective_damage`. Проверки владения нет намеренно — у мобов и НПС нет владельца |
| GET | `/inventory/internal/items/{item_id}` | **FEAT-171 (I3i):** полная карточка предмета (жирная `Item` со всеми `*_modifier`, `effects[]`, `damage_entries[]`) для battle-service и dungeon-service. Тело идентично сегодняшнему `GET /inventory/items/{item_id}` |
| POST | `/inventory/internal/equipment-modifiers` | **FEAT-195:** `{"character_ids": [..]}` (1..500 положительных int, дубли игнорируются, иначе 422) → `{"modifiers": {"<cid>": {stat: value}}}` — сумма `build_modifiers_dict` по всем надетым слотам ровно как при надевании (заточка, камни, прочность — сломанный предмет ничего не даёт, оружие без `damage`). Каждый запрошенный id в ответе (пустой словарь — ничего не надето). Только чтение. Вызывает character-attributes-service при пересчёте производных (`recalculate`, `recalculate_all`) |
| POST | `/inventory/internal/characters/{cid}/revalidate-equipment` | Пересчёт допустимости надетого после выбора/сброса подкласса. Вызывает skills-service |
| POST | `/inventory/internal/characters/{cid}/consume_item` | Списание 1 расходника в бою. Вызывает battle-service |
| POST | `/inventory/internal/update-durability` | Прочность экипировки после боя. Вызывает battle-service |
| POST | `/inventory/internal/characters/{cid}/gathering/award` | Атомарная транзакция: SELECT FOR UPDATE на character_inventory + tool + character_gathering_skills, добавление ресурса (с обработкой full-inventory), декремент durability, добавление XP, rank-up loop. Вызывается locations-service на finalize |
| POST | `/inventory/internal/characters/{cid}/free_slots_check` | Возвращает `{free_slot_count, is_full}`. Вызывается locations-service на старте добычи (preflight) |
| GET | `/inventory/internal/characters/{cid}/xp-multiplier?buff_type=` | FEAT-168: множитель опыта по активному баффу (`{character_id, buff_type, multiplier}`), с учётом зонтичного `character_xp_bonus`. Защищён `verify_internal_token` (401 без `X-Internal-Token`), 400 на неизвестный `buff_type`, 404 если персонажа нет. Вызывают character-service и locations-service перед записью опыта персонажа |
| GET | `/inventory/internal/characters/{cid}/xp-multipliers?buff_types=a,b` | FEAT-168 #6: батч-вариант, `{character_id, multipliers: {тип: множитель}}`. Та же защита; 400 на пустой список, неизвестный тип или больше 8 типов |

## Видимость приватных данных персонажа (FEAT-171, Pass A)

`app/visibility.py` — копия общего предиката из FEAT-171 §3.1 (ещё три такие же живут в
character-service, character-attributes-service и skills-service; согласованность держится
параметризованным тестом-матрицей, а не общим пакетом):

- `can_view_private(db, character_id, user)` — 404 «Персонаж не найден», если персонажа нет
  (проверяется ПЕРВОЙ, чтобы 403 против 404 нельзя было использовать как оракул существования);
  `user_id IS NULL` (НПС/моб) → `True`; владелец → `True`; admin/moderator с разрешением
  `characters:read` → `True`; иначе `False`.
- `require_private_access(db, character_id, user)` — жёсткая обёртка, 403 «Эти данные доступны
  только владельцу персонажа».

`auth_http.get_optional_user` (+ `OAUTH2_SCHEME_OPTIONAL`) возвращает `None` вместо 401 при
отсутствующем или невалидном токене. Синхронная `def` — FastAPI уводит её в threadpool.

**Pass B (задача #8) — что закрыто в inventory-service:**

| Маршрут | Было | Стало |
|---------|------|-------|
| `GET /inventory/{id}/items` | анонимно, полный инвентарь | 403 чужому, тело владельца/админа не изменилось |
| `GET /inventory/{id}/equipment` | анонимно, вместе с поясом и цифрами | 403 чужому, тело владельца/админа не изменилось |
| `GET /inventory/{id}/equipment/public` | — | новый публичный маршрут без пояса и без цифр |
| `GET /inventory/items/{id}` | жирная `Item` анонимно | тонкая `PublicItemCard`; жирная — на internal-двойнике и на `GET /inventory/admin/items/{id}` |
| `GET /inventory/admin/items/{id}` | — | новый маршрут админки: жирная `Item` по праву `items:read` (ревью #1) |
| `GET /inventory/{id}/equipment-rules` | анонимно, у несуществующего id — 200 | остаётся анонимным (справочные данные), но несуществующий персонаж → 404 |

**`GET /inventory/{id}/equipment-rules` остаётся публичным намеренно** (FEAT-171 ревью #1,
issue 6). Это справочные данные, а не данные персонажа: весь ответ выводится из класса и
подкласса (`class_id`, `subclass_key`, списки разрешённых категорий брони и оружия), а класс с
подклассом уже публичны — их отдают `GET /characters/{id}/public`, `/short_info` и
`/characters/list`. Ни одного числа персонажа и ни одной его вещи в ответе нет, поэтому гейт был
бы строже публичной анкеты и без пользы сломал бы страницу-витрину. Выровнена только дисциплина
ошибок: несуществующий `character_id` теперь отвечает 404 «Персонаж не найден», как и остальные
character-scoped маршруты фичи, а не 200 «ограничений нет».

Не тронуты: `/inventory/items/bulk`, `/inventory/{id}/item-detail/{row}` (жирная карточка
владельца), `/inventory/characters/{id}/fast_slots`, `/inventory/{id}/active-buffs`
и весь каталог `/inventory/items` (открытость каталога — осознанное решение пользователя,
FEAT-171 §3.4 D9).

## Таблицы БД

### items (каталог)
- Базовые: id, name (unique), image, item_level, description, price, max_stack_size, is_unique
- **image / full_image** (миграция 018): `full_image` — исходная картинка, `image` — квадратная иконка, вырезанная из неё photo-service. Оба поля пишет только photo-service; `full_image` отдаётся в `GET /items/{id}` и в аукционных ответах, через `PUT /items/{id}` не меняется. У старых предметов `full_image` = NULL — окна описания показывают `image`
- **item_type** enum: head, body, cloak, belt, ring, necklace, bracelet, weapon, consumable, resource, scroll, misc, recipe, gem, rune, **gathering_tool** (FEAT-128). Тип `shield` удалён миграцией 019 (щит — обычное оружие вида buckler/targe/tower_shield), тип `blueprint` — миграцией 022 (FEAT-165, одноразовых чертежей больше нет)
- **resource_subcategory** (FEAT-165, миграция 022, индекс) — только для `resource`, NULL = «Прочее»: сырьё `ore/herb/wood/ingredient/trophy`, продукты переработки `ingot/magic_dust/essence/reagent/material`, расходники профессий `whetstone/repair_kit`
- **whetstone_level** (1/2/3 → шанс 25/50/75 %) + **whetstone_group** (FEAT-165: `weapon_armor` / `cloak_belt` / `jewelry`) — только у подкатегории `whetstone` (оба обязательны); **repair_power** у ресурса — только у `repair_kit` (> 0)
- **socket_count > 0** — только weapon/head/body/cloak/ring/necklace/bracelet (у пояса гнёзд нет с FEAT-165)
- `essence_result_item_id` удалён миграцией 022 (извлечение эссенций убрано)
- **Поля для gathering_tool** (FEAT-128, NULL для других типов): `tool_category` enum(pickaxe/sickle/axe), `gather_double_chance_bonus` FLOAT, `gather_speed_bonus_pct` FLOAT, `gather_stamina_bonus_pct` FLOAT (все в диапазоне 0..50)
- **item_rarity** enum: common, rare, epic, legendary, mythical, divine, demonic
- **armor_subclass**: cloth, light_armor, medium_armor, heavy_armor — только для head/body (валидация в `ItemCreate`)
- **weapon_subclass** (вид оружия, миграция 019): 38 видов, каждый входит ровно в одну категорию — одноручное, полуторное, двуручное, древковое, стрелковое, щиты, другое, магическое. Категория не хранится, а берётся из `WEAPON_KIND_CATEGORY` (`schemas.py`, зеркало во фронте `constants/items.ts`). Только для main_weapon/additional_weapons. Под класс брони и вид/категорию оружия планируются ограничения экипировки по классу персонажа
- **res_\*/vul_\*/crit** — Float в БД и в схемах (раньше схема обрезала дробные до int)
- **blueprint_recipe_id** — связь предмета-рецепта (`item_type='recipe'`) с рецептом; принимается только для `recipe` (422), эндпоинт проверяет существование рецепта (400). Имя колонки историческое, её читает photo-service
- **primary_damage_type**: physical, catting, crushing, piercing, magic, fire, ice, watering, electricity, wind, sainting, damning
- **Модификаторы статов** (30+ полей): strength/agility/intelligence/endurance/health/energy/mana/stamina/charisma/luck/damage/dodge_modifier
- **Модификаторы сопротивлений** (13 полей): res_physical_modifier, res_fire_modifier, ...
- **Модификаторы уязвимостей** (13 полей): vul_physical_modifier, vul_fire_modifier, ...
- **Восстановление**: health/energy/mana/stamina_recovery
- **Крит**: critical_hit_chance_modifier, critical_damage_modifier
- **fast_slot_bonus** - доп. быстрые слоты от предмета
- **read_pages** (FEAT-225, миграция 040; заменил `read_text` FEAT-223): JSON NULL, страницы для чтения `[{title, text}]`; наружу — только флаг `has_read_text` (см. «Текст для чтения»)
- **is_stolen / bale_group** (FEAT-211, миграция 037): краденый товар и его группа товаров; с FEAT-229 правится в редакторе предметов (см. «Краденые тюки каравана»)
- **buff_type / buff_value / buff_duration_minutes** — книги опыта, **устаревшая одиночная форма**. FEAT-168: `buff_type` больше не свободная строка, а белый список из 8 типов (см. «Книги опыта»); всё остальное → 422. FEAT-168 #6: настоящий источник — таблица `item_xp_buffs`, эти колонки читаются только у предметов без строк в ней
- **consumable_action / coating_turns / coating_bonus_damage** (FEAT-168, миграция 024, все nullable): как расходник применяется в бою — NULL/`instant`, `weapon_coating` (яд на оружие, тогда `coating_turns` 1..50 и `coating_bonus_damage` 0..10000 обязательны), `cleanse`. VARCHAR, а не ENUM: изменение ENUM блокирует таблицу `items` (грабли FEAT-165)

### item_effects (FEAT-168, миграция 024)
- id, item_id (FK items CASCADE, индекс), target_side (`self`/`enemy`/`ally`/`all_allies`), effect_name, description, chance (0..100), duration (0..100), magnitude (−10000..10000), attribute_key
- Форма строки — зеркало `skill_perk_effects` из skills-service, чтобы battle-service отдавал её в `buffs.apply_new_effects` без перевода. Не больше 20 строк на предмет

### item_damage_entries (FEAT-168, миграция 024)
- id, item_id (FK items CASCADE, индекс), damage_type, amount (−10000..10000), description, weapon_slot (по умолчанию `no_weapon` — свитки считаются без оружия), target_side (по умолчанию `enemy`), chance (0..100), aoe_shape, aoe_falloff (0..100), aoe_max_targets (1..10)
- **aoe_shape** — только те формы, которые реально реализует `resolve_aoe_targets` в battle-service: `single` (одна цель), `splash` (оба соседа по строю), `cleave` (следующий), `all` (все враги), `random_n` (ещё `aoe_max_targets - 1` случайных). Любое другое значение → 422: форма, которую движок не знает, молча превратилась бы в удар по одной цели. Этот же список — кнопки в админке (`ItemEffectSections.tsx`)
- Форма строки — зеркало `skill_perk_damage`, идёт напрямую в `battle_engine.compute_damage_with_rolls`. Не больше 10 строк на предмет

### character_inventory
- id, character_id, item_id (FK -> items), quantity
- **Другие писатели таблицы:** locations-service (`houses._take_materials`, стройка/ремонт домов) и character-service
  (FEAT-191, чеканка руды у Монетчика, и FEAT-193, сдача товаров в «Гильдию торговцев» — общий
  `economy_mint_crud.take_plain_stacks`): списывают только обычные стопки
  (`enhancement_points_spent = 0`, `socketed_gems IS NULL`, `current_durability IS NULL`) напрямую SQL в одной
  транзакции со своей проводкой книги счетов.

### equipment_slots
- id, character_id, slot_type (enum: head/body/cloak/belt/ring/necklace/bracelet/main_weapon/additional_weapons/fast_slot_1..10), item_id (FK), is_enabled

### gathering_skills (FEAT-128, каталог)
- id, slug (UNIQUE: mining/herbalism/woodcutting/foraging), name, category (UNIQUE: ore/herb/wood/ingredient), description, icon, max_rank=5
- `foraging` «Собирательство» (категория `ingredient`) добавлен миграцией 022 (FEAT-165); ранги скопированы с `herbalism`. `GatheringAwardRequest.skill_slug` принимает все четыре слага

### item_conversions (FEAT-165, настройки переработки)
- id, source_item_id (FK items CASCADE), profession_id (FK professions CASCADE), source_quantity, result_item_id (FK items CASCADE), result_quantity (оба 1..100, CHECK), created_at, updated_at. UNIQUE(source_item_id, profession_id)

### gathering_skill_ranks (FEAT-128)
- id, skill_id (FK CASCADE), rank_number (1..5), required_experience (накопительный XP для входа в ранг: 0/25/75/150/300 с FEAT-276, миграция 043; было 0/10/25/50/100), double_chance_bonus, speed_bonus_pct, stamina_bonus_pct (значения 0/4/8/12/20). UNIQUE(skill_id, rank_number)

### character_gathering_skills (FEAT-128)
- id, character_id, skill_id (FK CASCADE), current_rank (default 1), experience (toward NEXT rank, resets on rank-up), experience_total (lifetime), created_at, updated_at. UNIQUE(character_id, skill_id). Lazy-создаётся на первом обращении/первом начислении XP.

## Система экипировки (equip)

1. Проверить предмет и его совместимость со слотом
2. Если слот занят -> снять старый предмет (обратные модификаторы)
3. Уменьшить quantity в инвентаре
4. Применить модификаторы -> HTTP POST к attributes-service `/apply_modifiers`
5. Пересчитать быстрые слоты (fast_slot_bonus от экипировки)
6. Rollback при любой ошибке

## Ограничения экипировки по классу и подклассу

Код: `app/equipment_rules.py`, таблица `equipment_rules` (миграция 020).

- **Тип `weapon`** (миграция 019) заменил `main_weapon`/`additional_weapons` как **тип предмета**; слоты `main_weapon`/`additional_weapons` не изменились. В какую руку идёт оружие, решают правила.
- **Области правил:** строка класса (`scope_key = "class:<id>"`) действует, пока подкласс не выбран; строка подкласса (`scope_key = <subclass_key>`) — после выбора, строка класса тогда игнорируется. Нет строки = без ограничений.
- **Подкласс персонажа** читается из общей БД: `character_tree_progress` + `tree_nodes` (`node_type='subclass_choice'`), класс — `characters.id_class`. NPC и мобы (`is_npc`) не ограничиваются.
- **Содержимое строки:** `armor_classes` (для head/body), `main_hand` / `off_hand` — токены `category:<категория>` или `kind:<вид>`. Предметы без вида/класса брони не ограничиваются.
- **Двуручность:** виды категорий `two_handed` и `polearm` берутся только в основную руку, при надевании снимают предмет из доп. руки, пока надеты — доп. рука заблокирована. В `off_hand` такие токены запрещены (400).
- **Надевание:** `POST /inventory/{id}/equip` принимает `slot_type` (только для оружия); без него сервер выбирает свободную разрешённую руку.
- **Автоснятие** (`_revalidate_equipment`, пропускается во время боя) запускается: после сохранения правил (все игроки класса, фоном), после правки предмета с изменением типа/вида/класса брони (носящие его, фоном), из skills-service после выбора подкласса и после полного админского сброса дерева (`POST /inventory/internal/characters/{id}/revalidate-equipment`).
- **Эндпоинты:** `GET/PUT/DELETE /inventory/admin/equipment-rules` (`items:read` / `items:update`), `GET /inventory/{id}/equipment-rules` — что может носить персонаж (для подсветки в инвентаре): анонимный маршрут, справочные данные по классу/подклассу; несуществующий персонаж → 404 (FEAT-171 ревью #1).

## Еда и сытость (FEAT-164)

- **FEAT-272: напитки.** `items.is_drink` (BOOLEAN, default 0, миграция `041_item_is_drink`) — напиток: это еда (`is_food`), которая занимает отдельный слот сытости. Без `is_food` → 422 «Напитком может быть только еда: отметьте «Еда»»; `PUT /items/{id}`, снявший `is_food`, сбрасывает и `is_drink`. `eat-food` шлёт в сервис атрибутов `kind: 'drink' | 'food'`, ответ «Вы выпили: … Напиток действует N ч»; 409 «Вы уже напились» пробрасывается. Кухня дома продлевает и напитки (`kitchen_satiety_hours`). Рюкзак (`BackpackEntry`) отдаёт `is_drink`. Существующие напитки на проде остаются едой, пока их не перепометят в редакторе.
- `items.is_food` (BOOLEAN, default 0, миграция `021_add_item_is_food`). Едой может быть только `consumable` без `buff_type` (валидатор `ItemCreate`). Еда использует обычные поля `*_modifier` (бонусы на время сытости) и `*_recovery` (мгновенное восстановление при поедании).
- `POST /inventory/{id}/eat-food`: владелец → не в бою (400 «Нельзя есть во время боя»; в подземелье и на сборе можно) → блокировка строки инвентаря → `is_food` (иначе 400 «Этот предмет нельзя съесть») → `POST character-attributes-service /attributes/internal/{id}/satiety` (модификаторы `build_modifiers_dict`, восстановление ×1, редкость предмета). Предмет списывается **только после 201**. 409 «Вы уже наелись» и 400 пробрасываются; недоступность/5xx сервиса атрибутов → 502 «Не удалось применить сытость, попробуйте позже», предмет остаётся. Ответ: `{success, message, satiety, satiety_hours, recovery_applied}`.
- **FEAT-274: вредная еда и напитки.** Отрицательное `*_recovery` у еды (`is_food`, в т. ч. `is_drink`) больше не обнуляется: `eat-food` шлёт его в сервис атрибутов как есть, тот отнимает ресурс (здоровье не ниже 1 ОЗ, остальное не ниже 0). `recovery_applied` в ответе — реальное изменение по ресурсам из ответа сервиса атрибутов (`{"health": -25}`; пусто у старых сборок). Если что-то ушло в минус, к сообщению добавляется «Вы теряете 25 здоровья[, 10 маны]» (реальная потеря после пола, а не значение предмета). `ItemCreate`: отрицательное восстановление только у еды → 422 «Отрицательное восстановление бывает только у еды и напитков». Пояс и быстрые слоты (бой) не затронуты: еду туда класть нельзя, `use_item` берёт только `> 0`.
- Еда отклоняется в `use_item`, `use-buff-item` (400 «Еду нужно съесть»), при экипировке в быстрый слот (400 «Еду нельзя положить в быстрый слот») и во внутреннем `consume_item` (400 «Еду нельзя использовать в бою»).

## Ограничение редкости (FEAT-164)

- Мифическая, божественная и демоническая редкость — только у снаряжения (`head, body, cloak, belt, ring, necklace, bracelet, weapon`; `schemas.EQUIPMENT_ITEM_TYPES` / `EQUIPMENT_ONLY_RARITIES`, это множества, без порядка редкостей). Любой другой тип — максимум легендарная (400/422 «Мифическая, божественная и демоническая редкость доступны только для снаряжения»).
- **У рецептов нет своего качества** — оно есть только у результата. `POST/PUT /inventory/admin/recipes`: поле `rarity` в запросе устарело и игнорируется; `recipes.rarity` всегда записывается из редкости результирующего предмета (при создании и при каждом обновлении — нужен для `RARITY_XP_MAP` и фильтра `?rarity=`). Ответы по-прежнему содержат `rarity` (= редкость результата).
- Лимит проверяется по результату: не-снаряжение с мифической/божественной/демонической редкостью (только старые строки) → 400 «Крафт не может создавать предметы мифической, божественной или демонической редкости». Для снаряжения в результате эти редкости разрешены.
- Автосоздаваемый предмет-рецепт (`item_type='recipe'`) не имеет качества: хранится как `common` (колонка NOT NULL). Фронтенд скрывает редкость для `item_type` `recipe`.
- Трансмутация убрана в FEAT-165. Существующий на проде «Трансмутированный ресурс (мифический)» не тронут (миграция 021 только логирует такие предметы/рецепты).

## Профессии, крафт, переработка, заточка, гнёзда (FEAT-165)

Таблицы: `professions` (slug `scholar` теперь называется «Мистик», миграция 022), `profession_ranks`, `recipes` (колонка `is_blueprint_recipe` удалена), `recipe_ingredients`, `character_professions`, `character_recipes`, `item_conversions`.

**Опыт профессии — только за создание:** крафт по рецепту и переработку. Всё начисление идёт через `crud.award_profession_xp(db, cp, base_xp)` (множитель XP-баффа, повышение ранга, выдача базовых рецептов); без коммита, коммитит вызывающий. За заточку, вставку и извлечение камней/рун опыта нет.

**Рецепты:**
- Изучение: `POST /inventory/crafting/{cid}/learn-from-item` (тратит предмет-рецепт) или автоматически — базовые рецепты (`auto_learn_rank IS NOT NULL AND auto_learn_rank <= current_rank`, активные, своей профессии) через идемпотентный `crud.sync_auto_learned_recipes`. Он вызывается при выборе/смене профессии, админском `set-rank`, в `award_profession_xp` и лениво в `GET /professions/{cid}/my` и `GET /crafting/{cid}/recipes` (гонка двойной вставки гасится откатом, GET не падает). Так рецепт, созданный админом позже, доходит до уже прокачанных игроков.
- Бесплатный `POST /crafting/{cid}/learn-recipe` удалён (404).
- `POST /crafting/{cid}/craft` body `{recipe_id}` — рецепт должен быть изучен (лишнее поле `blueprint_item_id` игнорируется). Ответ без `blueprint_consumed`. `GET /crafting/{cid}/recipes` — только изученные, `source` всегда `"learned"`.

**Переработка** (константы в `crud.py`):
- `REFINING_RULES` (slug → подкатегория сырья, подкатегория результата): кузнец руда→слитки, ювелир руда→магическая пыль, алхимик реагенты→эссенции, повар ингредиенты→реагенты, Мистик (`scholar`) трофеи→материалы. У зачарователя переработки нет.
- `REFINE_DOUBLE_CHANCE_BY_RANK = {1: 0.05, 2: 0.10, 3: 0.20, 4: 0.25}` — шанс удвоения, бросается на каждый шаг (ранги выше таблицы берут верхнее значение); `REFINE_XP_BY_RARITY = {common: 5, rare: 12, epic: 25, legendary: 50}` — опыт за шаг по редкости результата.
- `GET /crafting/refining-rules` (JWT) — правила, привязанные к активным профессиям.
- `GET /crafting/{cid}/refine-info` (JWT + владелец) — сырьё из инвентаря (опознанные стопки, суммарно) с настроенным результатом для профессии персонажа; без профессии/правила → `can_refine: false` (200).
- `POST /crafting/{cid}/refine` `{source_item_id, quantity 1..9999}` (JWT + владелец, не в бою, не на сборе): одна транзакция, `FOR UPDATE` на стопках сырья; `шаги = quantity // source_quantity`, остаток не тратится; результат `result_quantity × (шаги + удвоенные)`; всегда успешно; без проверки места в инвентаре (как крафт). Ошибки до любой записи: 400 (нет профессии/правила, не та подкатегория, нет настройки, нет результата, не хватает сырья, меньше одного шага), 404 (нет предмета), 500 «Ошибка при переработке».
- `GET/PUT /admin/items/{id}/conversions` — проверки: сырьё = ресурс сырьевой подкатегории, которую принимает профессия; результат ≠ сырью, ресурс нужной подкатегории; без повторов профессий; не больше числа правил (5); количества 1..100 (422).

**Ранги профессий (FEAT-276):** строки `profession_ranks`, у всех 6 профессий одинаковые:

| Ранг | Название | Опыт (накопительный) | Дубль переработки | Сохранение камня/руны при извлечении |
|---|---|---|---|---|
| 1 | Ученик | 0 | 5 % | 10 % |
| 2 | Подмастерье | 500 | 10 % | 40 % |
| 3 | Мастер | 2000 | 20 % | 70 % |
| 4 | Грандмастер | 6000 | 25 % | 90 % |

Ранг 4 добавлен миграцией `042_grandmaster_rank` (идемпотентно; персонажи на ранге 3 с опытом ≥ 6000 повышены сразу, базовые рецепты ранга 4 выдаются ленивой досинхронизацией). Повышение (`award_profession_xp`) ищет следующую строку ранга, поэтому ранг 4 подхватывается без кода; `required_rank` и `auto_learn_rank` рецепта сверху не ограничены. Таблицы перков: `REFINE_DOUBLE_CHANCE_BY_RANK`, `GEM_PRESERVATION_CHANCES` + `crud.gem_preservation_pct(rank)` — ранги выше таблицы берут её верхнюю строку (раньше ранг 4 у сохранения камня проваливался в 10 %).

**Админка рецептов (FEAT-276):**
- `PUT /inventory/admin/recipes/{id}`: явный `null` очищает nullable-поля (`description`, `icon`, `xp_reward`, `auto_learn_rank`; `crud.RECIPE_NULLABLE_FIELDS`), неотправленное поле не трогается, `null` в NOT NULL-полях игнорируется. Предмет-рецепт синхронизируется по итоговому состоянию: `auto_learn_rank` задан → предмет-рецепт удаляется; пуст → создаётся (если его нет) или обновляется. Так базовый рецепт снова становится «из предмета».
- `recipe_item_price` (необязательный, ≥ 0) в `POST` и `PUT /admin/recipes` — цена авто-созданного предмета «Рецепт: …» (`items.price`); для базовых рецептов игнорируется; в `PUT` `null` очищает цену. Отдаётся в ответах админки рецептов. Редкость предмета-рецепта по-прежнему `common` (FEAT-164); поменять её можно через `PUT /inventory/items/{id}`.

**Заточка:** точить может любой персонаж (без профессии тоже). Камень должен подходить к предмету: `SHARPEN_GROUP_TYPES` — `weapon_armor` (оружие, броня, шлем), `cloak_belt` (плащ, пояс), `jewelry` (кольцо, ожерелье, браслет). `sharpen-info` отдаёт `sharpen_group` и только подходящие камни (`whetstone_group` у каждого). Неподходящий камень → 400 «Этот камень не подходит для этого предмета», камень не тратится. Бюджет 15 очков, +5 на стат, шансы по `whetstone_level` — без изменений. Ответ без полей опыта.

**Гнёзда:** вставлять может любой персонаж с камнем/руной: огранки (`gem`) → кольцо/ожерелье/браслет, руны (`rune`) → оружие/броня/шлем/плащ (`RUNE_INSERT_TYPES`); пояс → 400 «Этот тип предмета не поддерживает руны». Извлекать — только ювелир (огранки из украшений) и зачарователь (руны, включая старые руны в поясах, `RUNE_EXTRACT_TYPES`). `socket-info` доступен без профессии и отдаёт `insertable_type`, `can_insert`, `can_extract`, `extract_preservation_chance`; пояс показывается, только пока в нём есть руны. Ответы insert/extract без полей опыта.

**Удалено:** извлечение эссенций (`extract-info`, `extract-essence`), трансмутация (`transmute-info`, `transmute`), переплавка украшений (`smelt-info`, `smelt`). Старые предметы (кристаллы, трансмутированные ресурсы, «Ювелирный лом», эссенции стихий) не тронуты — подкатегория «Прочее», админ удалит сам.

## Маска (FEAT-199, миграция 034)

- **Миграция `034_item_mask`** (revises `033_auction_listing_region`): `items.is_mask` BOOLEAN NOT NULL DEFAULT 0
  (по образцу `028_camp_backpack`, **без изменения ENUM `item_type`**); откат удаляет колонку.
- Модель `Items.is_mask`, поле `is_mask: bool = False` в `ItemBase` (создание / чтение / правка, рядом с
  `is_backpack`). Root-валидатор: `is_mask` только у `item_type = 'head'` (`schemas.MASK_ITEM_TYPE`), иначе 422
  «Скрывать личность может только головной убор» (FEAT-201; было «Маской может быть только предмет для головы»).
  `PUT` предмета, сменивший тип с `head`, сбрасывает флаг.
- В интерфейсе (FEAT-201) флаг подписан **«Скрывает личность»** (галочка в админке предметов, пометка в карточке
  предмета); имя колонки `is_mask` не менялось.
- Логика экипировки не меняется — маска это обычный шлем. Флаг читает **character-service** напрямую SQL-ом
  (`equipment_slots` ⨝ `items.is_mask = 1`) в момент преступления. С FEAT-201 маска — **только анонимность**: она
  больше не снижает шанс свидетелей (плоский бонус удалён), а лишь делает замеченного персонажа «неизвестным в маске»
  (слава не учитывается, дело откладывается). Скрытность предмет может давать только обычным модификатором
  `stealth_modifier` (см. ниже и `docs/services/character-service.md`, раздел «Shadow»). Без колонки (миграция ещё не
  применена) character-service пишет WARNING и считает, что маски нет.

## Модификатор скрытности (FEAT-201, миграция 035)

- **Миграция `035_item_stealth_modifier`** (revises `034_item_mask`): `items.stealth_modifier INT NULL DEFAULT 0` —
  та же форма, что у остальных `*_modifier`; ENUM `item_type` не трогается; идемпотентна; откат удаляет колонку.
- Модель `Items.stealth_modifier`; поле `stealth_modifier: Optional[int]` в `ItemBase` (создание / правка) и `ItemResponse`.
- `crud.MAIN_STAT_FIELDS` += `stealth_modifier` → скрытность **точится и вставляется камнями** как остальные основные
  статы, входит в `ALL_MODIFIER_FIELDS`; `STAT_DISPLAY_NAMES['stealth_modifier'] = 'Скрытность'`.
- `build_modifiers_dict` отдаёт ключ `"stealth"` (если модификатор ненулевой) — значит экипировка/снятие,
  `/internal/equipment-modifiers` и еда (`eat-food` → сытость) двигают `character_attributes.stealth`.
- `GATHERING_TOOL_FORBIDDEN_STAT_FIELDS` += `stealth_modifier` — инструмент сбора со скрытностью отклоняется (422).

## Отметка «Готов» в админке (FEAT-210, миграция 036)

- **Миграция `036_item_admin_ready`** (revises `035_item_stealth_modifier`): `items.admin_ready TINYINT(1) NOT NULL DEFAULT 0`,
  `admin_ready_at DATETIME NULL` (UTC), `admin_ready_by VARCHAR(255) NULL` (username). Обычные колонки, ENUM не трогается.
  Откат = downgrade до 035 (отметки теряются).
- Отметка только для админки: видна в `GET /inventory/admin/items` и в ответе `PUT /inventory/admin/items/{id}/ready`.
  Её нет в `Item`, `PublicItemCard`, internal/admin-карточке и в `ItemCreate` — обычное сохранение предмета её не трогает.

## Краденые тюки каравана (FEAT-211, миграция 037)

- **Миграция `037_stolen_bales`** (revises `036_item_admin_ready`): `items.is_stolen TINYINT(1) NOT NULL DEFAULT 0`,
  `items.bale_group VARCHAR(32) NULL` (код группы товаров экономики; VARCHAR, ENUM не трогается). Отметка — на уровне
  шаблона предмета (стопки в `character_inventory` по `item_id`), а не экземпляра.
- Засевает 12 тюков (`misc`, common, стопка 999, цена 50 — админ правит потом; уже существующее имя пропускается),
  описание «Краденый товар. Его купит только скупщик.»: food «Тюк зерна (краденое)», ore_metal «Слиток руды (краденое)»,
  wood «Связка древесины (краденое)», herbs «Тюк трав (краденое)», hides_textiles «Тюк кож и тканей (краденое)»,
  magic «Ящик магических материалов (краденое)», weapons «Ящик оружия (краденое)», armor «Тюк доспехов (краденое)»,
  jewelry «Шкатулка украшений (краденое)», potions «Ящик зелий (краденое)», tools «Ящик инструментов (краденое)»,
  household «Тюк утвари (краденое)». Выдаёт их character-service по итогам налёта (`POST /inventory/internal/characters/{id}/items`).
- Откат: downgrade до 036 удаляет 12 тюков (строки, ссылающиеся на них через FK без CASCADE/SET NULL, например
  `character_inventory`, удаляются или обнуляются — потеря данных до беты допустима) и обе колонки.
- `is_stolen` / `bale_group` отдаются в схеме `Item` (`GET /inventory/internal/items/{id}`, `GET /inventory/admin/items/{id}`,
  `PUT /inventory/items/{id}` и т.д.) и в строках `GET /inventory/admin/items`; публичный список `GET /inventory/items`
  фильтруется `?is_stolen=true|false`.
- **FEAT-229 — редактируемо («Краденое» в редакторе предметов):** в `ItemCreate` оба поля необязательны (`None`) —
  не переданный ключ (или `is_stolen: null`) в PUT ничего не меняет. Итоговое состояние проверяется в
  `_settle_stolen_marks`: не краденое → `bale_group = NULL`; краденое без группы → 422 «Краденому предмету нужна группа
  товаров — по ней его покупает скупщик»; группа вне 12 групп экономики (`schemas.STOLEN_GOODS_GROUPS`, зеркало
  `econ_core.GOODS_GROUPS` character-service) → 422 «Неизвестная группа товаров». Тесты: `tests/test_item_stolen_admin.py`.
- **Аукцион:** `POST /inventory/auction/storage/deposit` отказывает краденому → 400 «Краденое нельзя выставить на аукцион».
  Передача между игроками разрешена. `misc` не входит ни в одну группу товаров (off-market) — автоскупка торговцев,
  заказы гильдии и пожертвования фракции и так отказывают; продать можно только скупщику (locations-service, роль `fence`).

## Квитанции операций: выдача и изъятие ровно один раз (FEAT-218, миграция 038)

- **Миграция `038_item_op_receipts`** (revises `037_stolen_bales`): таблица `item_operation_receipts`
  (`operation_key VARCHAR(128)` PK, `kind VARCHAR(10)` = `grant`|`take`, `character_id INT` без FK, `payload JSON NULL`,
  `created_at`, индекс `ix_ior_character`). Модель `models.ItemOperationReceipt`. Создаётся, только если таблицы нет;
  откат — `DROP TABLE` (это лишь журнал дедупликации, больше его никто не читает).
- **Выдача с ключом** — `POST /inventory/internal/characters/{cid}/items` `{item_id, quantity, operation_key?}`:
  квитанция вставляется в той же транзакции, что и стопки (`crud.claim_operation_key` → flush → общий commit).
  Повтор с тем же ключом → 200 и `[]`, ничего не добавлено; параллельный повтор ждёт PK-блокировки первого и тоже
  становится повтором. Несуществующий предмет → 404 до записи квитанции. Ключ, занятый под другую операцию или
  другого персонажа → 409 «Ключ операции уже использован для другой операции». Без ключа — прежнее поведение.
  **Админский** `POST /inventory/{cid}/items` ключ игнорирует (всегда обычная выдача).
  Ключи вызывающих (locations-service): `quest_reward:grant:{grant_id}`, `dialogue_gift:{claim_id}`.
- **Изъятие** — `POST /inventory/internal/characters/{cid}/items/take`
  `{operation_key (1..128), items: [{item_id, quantity 1..1000000}] (1..50 строк)}` → 200 `{taken: [{item_id, quantity}], replayed}`.
  Логика в `crud.take_items_from_bag`: повторяющиеся `item_id` суммируются; квитанция вставляется первой; строки
  `character_inventory` блокируются `FOR UPDATE`; считается **только сумка** (надетое и быстрые слоты, походный рюкзак,
  кладовая дома, хранилище аукциона не считаются и не трогаются). Если чего-то не хватает — откат, ничего не забрано,
  квитанции нет (тот же ключ можно повторить позже) → 409 `{"detail": "Не хватает предметов: <название> (N из M)",
  "shortages": [{item_id, required, held}]}`. Порядок списания: сначала «чистые» стопки (опознаны, без заточки,
  без камней, полная прочность), потом остальные, внутри группы — меньшие стопки первыми; опустевшие строки удаляются.
  Повтор с тем же ключом → 200, `replayed: true`, `taken` — то, что забрали в первый раз, ничего не списывается.
  Ключ от выдачи / другого персонажа → 409. Ключи вызывающих: `quest_collect:cq:{cq_id}`, `quest_deliver:cqp:{progress_id}`.
- Событие `collect` в locations-service из `_add_item_to_inventory_core` удалено (см. «HTTP (исходящие)»).
- Ключ проверяется **до** подсчёта сумки: повтор того же ключа после того, как предмет уже ушёл, — 200 `replayed: true`, а не 409 нехватки
  (на это опирается повторная попытка возврата записки в locations-service, FEAT-223 D7; тест `tests/test_item_read_text.py`).
- Тесты: `tests/test_item_op_receipts.py`.

## Текст для чтения — страницы (FEAT-223 → FEAT-225, миграции 039/040)

- **Миграция `039_item_read_text`** (FEAT-223, revises `038_item_op_receipts`): добавляла `items.read_text TEXT NULL`.
- **Миграция `040_item_read_pages`** (FEAT-225, revises `039_item_read_text`): `items.read_pages JSON NULL` =
  `[{"title": str | null, "text": str}]`. Перенос: каждый непустой `read_text` → книга из одной страницы; текст длиннее
  3000 знаков режется на несколько страниц (по последней пустой строке / переносу / пробелу до 3000, иначе жёстко).
  Затем `read_text` **удаляется** (FEAT-223 на прод не выкатывался). Откат: вернуть `read_text TEXT`, заполнить
  склейкой страниц (`заголовок\n\nтекст`, страницы через пустую строку, обрезка до 5000), удалить `read_pages`.
  Только TEXT/JSON, ENUM не трогается; каждый шаг идемпотентен (проверка колонок). Помощники `split_read_text`,
  `text_to_pages`, `pages_to_text` — в самом файле миграции.
- Модель: `read_pages = Column(JSON(none_as_null=True))` — очищенная книга хранится как SQL NULL, а не JSON `null`.
  Свойство `has_read_text` = есть хотя бы одна страница с текстом (имя флага сохранено ради совместимости).
- **Правила (D2, `schemas.normalize_read_pages`):** заголовок и текст обрезаются по краям, пустой заголовок → null;
  страница без заголовка и текста выбрасывается; заголовок без текста → 422 «Страница N: нет текста»; лимиты
  `READ_PAGES_MAX = 50` («Не больше 50 страниц»), `READ_PAGE_TEXT_MAX = 3000` («Страница N: текст длиннее 3000 символов»),
  `READ_PAGE_TITLE_MAX = 120` («Страница N: заголовок длиннее 120 символов»); ничего не осталось → null.
  Порядок страниц сохраняется. Текст хранится как есть (HTML не экранируется) — клиент выводит его простым текстом.
- Пишется формой предмета (`ItemCreate.read_pages`; частичный PUT без ключа страницы сохраняет, явный null / [] —
  очищает) и узким маршрутом `PUT /inventory/admin/items/{id}/read-pages` (`items:update`, `ItemReadPagesUpdate`,
  `extra = forbid`) для редактора заданий. Старый ключ `read_text` в форме предмета больше не поле (игнорируется).
- **Секрет:** в публичных/внутренних телах `Item` (`GET /inventory/items`, `GET /inventory/{cid}/items`, `GET /inventory/internal/items/{id}`, …)
  только `has_read_text: bool`. Страницы — в `ItemAdminRead` (= `Item` + `read_pages`): ответы
  `GET /inventory/admin/items/{id}`, `POST /inventory/items`, `PUT /inventory/items/{id}`, и в locations-service
  (`GET /locations/quests/items/{item_id}/read` — только держателю предмета, читает `items.read_pages` SQL-ем).
- Тесты: `tests/test_item_read_text.py` (страницы, маршрут, миграции 039/040).

## Походный рюкзак (FEAT-178, миграция 028)

Плащ с `items.is_backpack = true`, надетый в слот `cloak` (`backpack.py`). Вместимость в стопках по редкости:
обычный 4, редкий 6, эпический 8, легендарный и выше 10. Упакованное лежит в `character_backpack`
(character_id, item_id, quantity) — отдельно от `character_inventory`, поэтому обмен, продажа, аукцион и крафт его
не видят. Класть можно только `consumable`.

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/inventory/{cid}/backpack` | надетый рюкзак, вместимость, содержимое, весь пояс (включая пустые слоты), `in_dungeon` |
| POST | `/inventory/{cid}/backpack/pack` `{inventory_item_id, quantity}` | из сумки в рюкзак (вне подземелья) |
| POST | `/inventory/{cid}/backpack/unpack` `{backpack_item_id, quantity}` | из рюкзака в сумку (вне подземелья) |
| POST | `/inventory/{cid}/backpack/use` `{backpack_item_id}` | вне боя: еда → сытость, книга → бафф, иначе восстановление (без него — 400 «положите на пояс») |
| POST | `/inventory/internal/characters/{cid}/backpack/add` `{item_id, quantity}` | X-Internal-Token; лидер подземелья раздаёт находки; 409 нет рюкзака/места |

В забеге (блокировка подземелья) сумка закрыта: `use_item`, `use-buff-item`/`eat-food` без `from_backpack` и
надевание на пояс из сумки — 409 «только вещи из походного рюкзака». На пояс — `equip` с `backpack_item_id`;
снятое с пояса в забеге уходит обратно в рюкзак. Рюкзак, покидающий слот плаща, высыпает содержимое в сумку; в
забеге его не снять (409).

## Кладовая дома (FEAT-180, миграция 029)

Вещи в кладовой дома игрока лежат в `house_storage` (house_id, item_id, quantity и состояние предмета:
опознан, заточка, бонусы, камни, прочность — при хранении ничего не теряется). Дом, хозяин и права жильцов —
в таблицах locations-service (`houses`, `house_plots`, `house_rooms`, `house_residents`), читаются сырым SQL
(`house_storage.py`). Вместимость — 30 стопок на каждую комнату-кладовую; простые стопки досыпаются до
`max_stack_size`, предмет с состоянием занимает свою стопку. Хозяин кладёт и берёт, жилец — как разрешил
хозяин (`can_put` / `can_take`); нужно стоять в локации дома, не быть в бою и в подземелье.

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/inventory/houses/{hid}/storage?character_id=` | права, `capacity`, `used`, `at_house`, содержимое |
| POST | `/inventory/houses/{hid}/storage/put` `{character_id, inventory_item_id, quantity}` | из сумки в кладовую (409 нет кладовой / нет места) |
| POST | `/inventory/houses/{hid}/storage/take` `{character_id, storage_item_id, quantity}` | из кладовой в сумку |

В замороженном за неуплату налога доме (`houses.status = 'frozen'`) кладовую можно только смотреть (`frozen`
в ответе, 409 на «положить/взять»), а мастерская не даёт бонуса. Изъятый дом не находится (404).
Роутер подключён раньше общего `router` (`/inventory/{character_id}/...`). Тесты: `tests/test_house_storage.py`.

### Мастерская и уровни кладовой (FEAT-180, этап 2)

`house_workshop.py` читает комнаты домов из таблиц locations-service; уровень комнаты берётся с учётом
завершившегося улучшения (`ROOM_LEVEL_SQL`). Кладовая даёт 30 / 45 / 60 стопок по уровню, комната уровня 0
(строится) — ничего. Мастерская, чья специализация совпадает с профессией персонажа, в доме, которым он
может пользоваться (хозяин или жилец, впущенный в эту комнату), в локации, где он стоит, даёт: опыт
профессии за крафт и переработку +10 / 20 / 30 %, шанс удвоения при переработке +5 / 10 / 15 п.п. по уровню.
Ответы крафта и переработки несут `workshop_level`. Тесты: `tests/test_house_workshop.py`.

### Мебель (FEAT-180, этап 3, миграция 030)

`items.item_type` получил `furniture`; новые колонки `furniture_room_type` (VARCHAR, hall/bedroom/storage/
workshop), `furniture_sleep_bonus`, `furniture_storage_stacks`, `furniture_xp_bonus_pct`,
`furniture_refine_bonus_pct`. Валидатор: комната обязательна для мебели и запрещена прочим типам; бонус
допустим только для своей комнаты (сон — спальня, стопки — кладовая, опыт и переработка — мастерская),
неотрицательный и в разумных пределах. Редкость — как у прочего не-снаряжения (до легендарной). Поставленная
мебель лежит в `house_furniture` (locations-service); `house_workshop` прибавляет её стопки к кладовой и её
проценты к мастерской.

### Дома, этап 6а (миграция 031): профильные комнаты, погреб, кухня, семена

- Мастерская теперь одна из шести профильных комнат (`house_workshop.PROFESSION_ROOM_TYPES`: forge, alchemy_lab,
  kitchen, jewelry, enchanting, study); бонус даёт комната, у которой `workshop_profession_id` совпадает с
  профессией. Бонусы уровней и мебели (группа `workshop`) прежние.
- Погреб (`cellar`) — часть кладовой дома: 50 / 75 / 100 стопок по уровню + мебель-хранилище в нём
  (`CELLAR_STACKS_BY_LEVEL`). Кладовая работает и в доме, где есть только погреб.
- Кухня: еда, съеденная, когда персонаж стоит в локации активного дома и может пользоваться построенной кухней
  (хозяин или впущенный жилец), держит сытость 30 / 36 / 48 ч вместо 24 (лучшая кухня;
  `house_workshop.kitchen_satiety_hours`). `eat-food` (и `backpack/use`, который вызывает его) передаёт
  `duration_hours` в attributes; ответ получил `satiety_hours`, сообщение — «Сытость на N ч».
- Семена: `items.seed_result_item_id`, `seed_result_quantity` (1..100), `seed_grow_hours` (1..720),
  `seed_room_type` (garden | greenhouse | apiary), `seed_herbalism_xp` (0..10000) — все заданы или все NULL,
  только у `resource` (валидатор `ItemCreate._validate_seed`). Админ-создание и правка проверяют, что
  результат существует и не равен самому семени (400). Если правка делает предмет не-ресурсом, поля семени
  обнуляются. Сажают и собирают в locations-service (`/locations/houses/rooms/{id}/plant|harvest`); урожай
  приходит через `gathering/award` (`herbalism`).

### Дома, этап 6б (миграция 032): благословения, элитные трофеи, свиток возвращения

- **Множитель опыта.** `crud.get_xp_multiplier` прибавляет (один раз за вызов, не на каждом шаге цепочки
  «тип → зонтик») `house_workshop.house_xp_bonus`: благословение библиотеки (`house_buffs`, `library` /
  `character_xp`) — к любому опыту персонажа (`character_xp_bonus` и пять частных); святилища `post_xp` — к
  `character_xp_post_bonus`, `gathering_xp` — к `gathering_xp_bonus` (`regen` — в attributes-service); трофеи —
  к `character_xp_battle_bonus`: +1 % за элитный трофей в трофейных залах активного дома, где персонаж хозяин
  или жилец (зал не больше своих мест 5/10/15, лучший дом, максимум 15 %). Истёкшие строки не считаются; нет
  таблиц (схемы тестов других фич) — 0.
- **Предметы.** `items.is_elite_trophy` — только ресурс с подкатегорией «Трофеи» (иначе 422 «Элитным может
  быть только трофей…»), `items.is_home_teleport` — только свиток (422 «Свитком возвращения домой может быть
  только свиток»). Оба в схеме предмета (создание/правка/выдача); правка, сменившая тип, сбрасывает флаг.
  Свиток возвращения крафтит мистик обычным рецептом. `use_item` его не тратит (400).
- **Свиток возвращения** (`home_teleport.py`):
  - `GET /inventory/{cid}/home-teleport/targets` (JWT, свой персонаж) → `[{house_id, name, location_id,
    location_name, circle_level, keep_chance}]` — активные дома, где персонаж хозяин или жилец, впущенный в
    построенный круг возвращения (лучший круг дома).
  - `POST /inventory/{cid}/home-teleport {inventory_item_id, house_id}` — строка сумки персонажа со свитком
    (404 / 400 «Это не свиток возвращения домой»), дом из списка целей (403), не в его локации (400 «Вы уже в
    локации этого дома»), не в блокировке (сон, чтение, подземелье…, 409), не в бою и не на добыче (400).
    Перенос — character-service `POST /characters/internal/{cid}/home-teleport {location_id}`; его 400/409
    передаются как есть, недоступность → 503/502 «Не удалось перенести персонажа — попробуйте ещё раз». Свиток
    тратится только после успешного переноса, если круг его не сохранил (`CIRCLE_KEEP_CHANCE` {1: 0, 2: 0.15,
    3: 0.30}, `home_teleport.keep_roll`). Ответ `{location_id, location_name, scroll_kept}`.
- Тесты: `tests/test_house_6b.py`.

### Дома, этап 7: присутствие в комнате

- **Кладовая**: класть и брать можно, только стоя в построенной кладовой или погребе этого дома
  (`characters.house_room_id`, ставит locations-service) — иначе 403 «Сначала перейдите в кладовую или погреб
  этого дома» (после проверок прав, заморозки, наличия кладовой и локации). В ответе кладовой — `in_storage`.
  Смотреть содержимое — как раньше (хозяин и жильцы, где угодно).
- **Мастерская**: бонус крафта и переработки даёт только профильная комната, в которой персонаж стоит
  (`_usable_rooms(..., in_room=True)`); прежние условия (активный дом в локации персонажа, хозяин или впущенный
  жилец, построена) остались.
- **Кухня** — без изменений: еда, съеденная в локации дома, где у персонажа есть доступная кухня, сытит
  30/36/48 ч по лучшей кухне (`kitchen_satiety_hours` → `duration_hours` в attributes-service), стоять в кухне не
  нужно.
- **Свиток возвращения**: у целей появился `room_id` (лучший круг дома); персонаж прибывает, стоя в нём
  (`move_home` передаёт `house_room_id` в character-service). Ответ `POST /inventory/{cid}/home-teleport` —
  `{location_id, location_name, house_id, house_room_id, scroll_kept}`.
- Тесты: `tests/test_house_storage.py`, `tests/test_house_workshop.py`, `tests/test_house_6b.py`.

## Золото: обмен и аукцион через реестр экономики (FEAT-181)

Деньги inventory-service ходят только через общий реестр (правила вызова — `docs/services/character-service.md`,
раздел «Economy ledger»). Файлы `app/econ_core.py`, `app/econ_ledger.py` (sync) и `app/tests/econ_contract_cases.py` —
**побайтовые копии** канонических файлов character-service; править их можно только там и копировать сюда (CI
`econ-contract-copies` сверяет sha256). Таблицы реестра (`econ_*`) принадлежат character-service: inventory лишь пишет в
них строки через `econ_ledger.post_operation` внутри своей транзакции. Прямых `UPDATE characters SET currency_balance`
и записи в `gold_transactions` в сервисе больше нет (`log_gold_transaction` удалён).

| Действие | op_type | Проводки | Защита от гонок |
|---|---|---|---|
| Обмен (`execute_trade`) | `trade`, ключ `trade:<id>` | инициатор → цель, цель → инициатор (одна операция) | `trade/{id}/confirm` берёт строку обмена `FOR UPDATE`; статус ставится условным `UPDATE … WHERE status IN ('pending','negotiating')` (второе выполнение → 400 «Этот обмен уже завершён или отменён»); `lock_characters` обоих; нехватка → 400 «У инициатора/второго участника недостаточно золота для обмена» |
| Ставка (`place_bid`) | `auction_bid` | ставящий → `auction_escrow`; `auction_escrow` → прежний лидер (`refund`) | лот `FOR UPDATE`; списание условное → 400 «Недостаточно …» |
| Выкуп (`execute_buyout`) | `auction_buyout`, ключ `auction_buyout:listing:<id>` | покупатель → эскроу; эскроу → прежний лидер (`refund`); эскроу → `auction_storage` 95 %; эскроу → казна региона лота (или «Казна Скитальцев») 5 % (`commission`) + налоговая нога регион → страна | лот `FOR UPDATE` |
| Истечение с победителем (`expire_stale_listings`) | `auction_settlement`, ключ `auction_settlement:listing:<id>` | эскроу → хранилище 95 %; эскроу → казна 5 % (+ налог) | истёкшие лоты `FOR UPDATE` |
| Отмена лота со ставкой | `auction_refund`, ключ `auction_refund:cancel:<id>` | эскроу → ставивший (`refund`) | лот `FOR UPDATE` |
| Получение выручки (`claim_from_storage`) | `auction_claim` | `auction_storage` → персонаж (одна операция на все выбранные записи) | записи склада `FOR UPDATE` — повторный параллельный claim ничего не находит |

- Комиссия: `AUCTION_COMMISSION_PERCENT = 5`, доля продавца `price * 95 // 100` (целочисленно, как прежний `floor`).
- `auction_listings.location_id / region_id` (миграция **033_auction_listing_region**, индекс `ix_auction_listings_region`)
  заполняются при выставлении лота по текущей локации продавца (он стоит у аукциониста) через
  `econ_ledger.resolve_location`. У старых лотов NULL → комиссия идёт в мировую казну.
- Под-инварианты: баланс счёта `auction_escrow` = Σ `current_bid` активных лотов с лидером; `auction_storage` =
  Σ `auction_storage.gold_amount`. Тесты, которые кладут строки в эти таблицы напрямую, обязаны пополнить счёт
  (`admin_emission`), как это делает genesis.
- Название валюты в уведомлениях и ошибках — из `econ_settings` (`crud.money_text` → «150 зол.»,
  `crud.not_enough_money_message` → «Недостаточно золота»), кэш 60 с.
- Тесты: `tests/test_gold_transactions.py` (проводки обмена и аукциона, инварианты после каждого сценария);
  `conftest.py` создаёт таблицы реестра и иерархии мира из `econ_contract_cases.SQLITE_DDL`.

## Быстрые слоты

- Только от экипировки: сумма `fast_slot_bonus` надетых предметов (пояс), базы нет (`BASE_FAST_SLOTS = 0`, миграция 027 привела к этому всех существующих персонажей)
- Максимум 10 слотов
- Пересчёт (`recalc_fast_slots`) при каждом equip/unequip
- При уменьшении доступных слотов: лишние предметы возвращаются в инвентарь (без проверки лимита сумки — ничего не теряется)
- В слоте лежит ровно один предмет: при надевании он списывается из сумки, в бою расходуется сам слот

`GET /inventory/internal/characters/{cid}/fast_slots` (FEAT-169; игровой близнец — `GET /inventory/characters/{cid}/fast_slots`) (FEAT-168, additive): вместе со `slot_type / item_id / quantity / name / image` слот теперь отдаёт `health/mana/energy/stamina_recovery`, `consumable_action`, `coating_turns`, `coating_bonus_damage`, `effects[]` и `damage_entries[]`. battle-service снимает с этого ответа снапшот в состояние боя на старте, поэтому у боёв, начатых до деплоя, новых ключей нет — читать только через `.get(..., default)`.

## Коммуникация

### RabbitMQ (исходящие)
- `rabbitmq_publisher` → очередь `general_notifications`: обмен (`publish_notification_sync`) и аукцион (`publish_auction_notification`) отправляют `category: "trade"` (настройки уведомлений notification-service).

### HTTP (исходящие)
- `character-attributes-service:8002` -> POST `/attributes/{id}/apply_modifiers` (при equip/unequip, заточке и вставке/извлечении у надетого предмета)
- `character-attributes-service:8002` -> POST `/attributes/{id}/recover` (при use_item)
- `character-attributes-service:8002` -> POST `/attributes/internal/{id}/satiety` (при eat-food, sync httpx, timeout 5 с; FEAT-169: с `X-Internal-Token`)
- `character-attributes-service:8002` -> POST `/attributes/cumulative_stats/increment` (накопительные характеристики для перков)
- `character-attributes-service:8002` -> POST `/attributes/internal/{id}/reconcile-perks` (после equip/unequip, sync и async варианты; FEAT-169: с `X-Internal-Token`)
- `character-service:8005` -> POST `/characters/internal/evaluate-titles` (после equip/unequip)
- ~~`locations-service:8006` -> POST `/locations/quests/internal/auto-progress` (событие `collect`)~~ — **удалено в FEAT-218**: цель «Собрать» теперь считает предметы, лежащие в сумке (locations-service читает `character_inventory` сам), выдача предмета никаких квестовых событий не шлёт
- `locations-service:8006` -> POST `/locations/quests/internal/auto-progress/batch` (**FEAT-219**, модуль `quest_events.py`): после успешного коммита `POST /crafting/{cid}/craft` и `POST /crafting/{cid}/refine` — `BackgroundTasks`, sync `httpx.Client`, таймаут 5 с, `X-Internal-Token`. Тело `{events: [{event_type: "craft_item", character_id, target_id: <предмет-результат>, increment: <кол-во результата>, meta: {profession_id, recipe_id (null у переработки), kind: "craft"|"refine"}}]}`, без `source_key` (один вызов на крафт). Неудачный крафт/переработка ничего не шлёт; не-200 и сетевые ошибки — WARNING (только статус/тип ошибки), крафт не ломается. В тестах отправка заглушена autouse-фикстурой `conftest.py`; проверки — `tests/test_quest_craft_events.py`

### ⚠️ Правило: никаких блокирующих HTTP-вызовов в `async def` (ревью #5 FEAT-168)

inventory-service запускается **одним воркером uvicorn**. Блокирующий `httpx.post` внутри `async def`
замораживает не текущий запрос, а **весь сервис** на время вызова (до таймаута).

Это не «просто медленно». character-service, обрабатывая `evaluate-titles`, **ходит обратно сюда** за
`GET /inventory/internal/characters/{cid}/xp-multiplier`. Пока event loop заморожен, этот запрос никто не
обслуживает: у character-service срабатывает пятисекундный таймаут, срабатывает fail-open (множитель 1.0)
— и игрок молча теряет книгу опыта, за которую заплатил. Ревью #5 измерило: надевание предмета, открывающее
титул с пассивным опытом, занимало **5429 мс**, опыт начислялся 1000 вместо 2000.

Поэтому «fire-and-forget» вызовы существуют в двух вариантах:

| Вызов | Для `def` обработчиков (threadpool) | Для `async def` обработчиков |
|---|---|---|
| накопительные характеристики | `_track_cumulative_stats` | `_track_cumulative_stats_async` |
| пересчёт перков | `_reconcile_perks` | `_reconcile_perks_async` |
| пересчёт титулов | — | `_evaluate_titles_async` (только async) |

`apply_modifiers_in_attributes_service` и `recover_in_attributes_service` асинхронны с самого начала.
Оставшиеся блокирующие `httpx` в `main.py` (`_add_item_to_inventory_core`, `eat_food`, синхронные варианты
из таблицы) вызываются **только** из синхронных обработчиков, которые FastAPI выполняет в threadpool —
там блокировка event loop невозможна. `auth_http.get_current_user_via_http` тоже синхронный `def`, то есть
тоже threadpool.

Правило закреплено статическими тестами (`tests/test_outgoing_internal_headers.py`,
`TestNoBlockingHttpOnTheEventLoop`): они разбирают `main.py` в AST и падают, если блокирующий клиентский
вызов или синхронный `_track_cumulative_stats` / `_reconcile_perks` окажется внутри `async def`. Юнит-тесты
мокают HTTP-границу и **саму взаимоблокировку увидеть не могут** — поэтому проверяется форма кода, которая
делает её невозможной.

### check_not_gathering integration (FEAT-128)
Защитная проверка `is_character_gathering` (raw SQL `SELECT 1 FROM gathering_sessions WHERE character_id=:cid AND status='active' AND complete_at > NOW()`) добавлена в action-эндпоинты: `equip`, `unequip`, `craft`, `refine`, `sharpen`, `insert-gem`, `extract-gem`, `identify`, `use-buff-item`, `use_item`. Возвращает 400 «Действие заблокировано во время добычи» если у персонажа активная сессия. Зеркальный паттерн `is_character_in_battle`.

FEAT-168: `use_item` был единственным «использовать предмет» роутом без `check_not_in_battle` — проверка добавлена, в бою расходники применяются только из быстрых слотов через battle-service.

## Урон оружия (FEAT-167)

Урон оружия **не входит** в общую характеристику `character_attributes.damage`. Он считается отдельно по слоту, ровно один раз.

- `crud.compute_item_damage(item, enhancement_bonuses, gem_items, current_durability, max_durability)` — **единственный источник числа**: `items.damage_modifier` + заточка по `damage_modifier` (+1 за очко) + сумма `damage_modifier` вставленных камней/рун; `0.0`, если предмет сломан (`max_durability > 0` и `current_durability <= 0`).
- `crud.build_modifiers_dict(..., slot_type=...)` берёт значение ключа `"damage"` из `compute_item_damage` (арифметика не может разойтись) и **выбрасывает** этот ключ для слотов `main_weapon` / `additional_weapons`. `slot_type` обязателен во всех местах, где модификаторы применяются к **надетому** предмету: снятие при ревалидации, экипировка (старый и новый предмет), снятие, заточка, вставка и извлечение камня, ремонт сломанного, обнуление прочности, экипировка/снятие NPC. Без `slot_type` урон оружия снова утечёт в атрибут.
- `GET /inventory/{id}/equipment` отдаёт `effective_damage` по каждому слоту (`crud.get_equipment_slots_with_damage`): 0.0 для пустого слота, неоружейного слота и сломанного оружия. Это число читают battle-service (`fetch_weapons`) и профиль на фронтенде — одна формула на все три значения урона (основной / дополнительный / без оружия).
- Заточка и камни **на самом оружии** принадлежат этому оружию; на броне и украшениях — по-прежнему идут в `damage`.
- Одноразовый пересчёт: миграция `023_weapon_damage_backfill` вычитает фактический урон надетого оружия из `character_attributes.damage` (кламп на 0, предупреждение в лог по аномалиям, downgrade прибавляет обратно). Пишет в таблицу char-attrs намеренно — только inventory-service знает заточку, камни и прочность.

## Книги опыта (FEAT-168)

Восемь типов баффа в таблице `active_buffs` (одна строка на `(character_id, buff_type)`, upsert обновляет длительность и никогда не складывается, протухание ленивое):

| `buff_type` | Что ускоряет | Кто читает |
|---|---|---|
| `xp_bonus` | опыт профессии (семантика не менялась) | `crud.award_profession_xp` |
| `gathering_xp_bonus` | опыт сбора | `crud.award_gathering` — множитель применяется после масштабирования XP по частично влезшему стаку |
| `character_xp_bonus` | **весь** опыт персонажа (зонтичный тип) | складывается со всеми пятью типами ниже |
| `character_xp_battle_bonus` | опыт персонажа за бои / PvE | character-service `crud.add_rewards_to_character` |
| `character_xp_post_bonus` | опыт персонажа за отыгрыш (посты) | locations-service `crud.award_post_xp_and_log` |
| `character_xp_quest_bonus` | опыт персонажа за задания | locations-service `crud.add_experience` |
| `character_xp_title_bonus` | опыт персонажа за титулы (только пассивный) | character-service `crud._grant_title_xp` |
| `character_xp_pass_bonus` | опыт персонажа за боевой пропуск | battle-pass-service → `add_rewards` c `xp_source` |

`crud.get_xp_multiplier(db, character_id, buff_type="xp_bonus")` — единственная точка чтения; значение по умолчанию сохраняет поведение всех вызовов, написанных до FEAT-168. **Зонтичное правило:** для точечного источника множитель = `1.0 + value(точечный) + value(character_xp_bonus)` (таблица `schemas.XP_BUFF_PARENTS`), то есть 25 % за задания вместе с 10 % на весь опыт дают ×1.35. Сложение живёт в сервисе, а не у вызывающих. `crud.get_xp_multipliers(...)` — батч-вариант. Сообщение `use-buff-item` собирается по словарю `BUFF_TYPE_LABELS` (`main.py`), а не хардкодом «XP».

### item_xp_buffs (FEAT-168 #6, миграция 025)
- id, item_id (FK items CASCADE, индекс), buff_type (белый список выше), value (>0, ≤10.0 — доля, 0.25 = +25 %), duration_minutes (1..10080); уникальность `(item_id, buff_type)`, не больше 8 строк на предмет
- Один предмет может ускорять несколько видов опыта сразу — админка редактирует список, а не одно поле. Только `consumable`/`scroll`, не еда
- Старые колонки `items.buff_type / buff_value / buff_duration_minutes` **оставлены и по-прежнему работают**: `crud.get_item_xp_buffs` отдаёт строки таблицы, а если их нет — одну строку из старых колонок. Миграция переносит существующие книги в новую таблицу; сохранение списка из админки — **в том числе пустого** — очищает старые колонки, чтобы у предмета не было двух источников правды (иначе удаление последней строки воскрешало бы старый бафф). Клиент, который поле `xp_buffs` вообще не прислал, работает как раньше: старая тройка не трогается
- `POST /inventory/{cid}/use-buff-item` применяет все строки разом (по `apply_buff` на тип, независимые сроки); ответ сохранил старые одиночные поля и получил список `buffs`
- Откат миграции = `DROP TABLE item_xp_buffs`; старые колонки не трогались, поэтому всё, что работало до фичи, переживает откат
- **Перенос старых книг (миграция 025) фильтрует данные.** До FEAT-168 `items.buff_type` был свободной строкой, поэтому на проде могут лежать значения, которых нет в белом списке. Строка с неизвестным/пустым типом или с прибавкой не в диапазоне `0 < value <= 10` **пропускается** (старые колонки при этом не трогаются, ничего не теряется), длительность вне `1..10080` минут **обрезается** в диапазон. Каждый пропуск и каждое обрезание пишутся в лог миграции с id предмета и причиной
- **Схемы ответа (`ItemXpBuffOut`, `ItemEffectOut`, `ItemDamageOut`) намеренно не наследуют валидаторы запроса.** Иначе одна кривая строка в базе превращала бы обычное чтение `GET /inventory/items/{id}` в 500. Валидация — только на записи; чтение обязано отдавать то, что лежит в базе

## Известные проблемы

1. **Race conditions** - `with_for_update()` только в unequip, не в equip
2. **Нет composite unique constraint** на (character_id, slot_type) в equipment_slots
3. **build_modifiers_dict()** пропускает нулевые значения (может быть ошибкой)
4. **Fast slots 5-10 не полностью поддержаны** в is_item_compatible_with_slot
5. **RabbitMQ закомментирован**
6. **Нет аутентификации** на части эндпоинтов (`GET /inventory/{id}/items`, `/inventory/internal/*` кроме нового роута выдачи — защищены только через Nginx)

### Цена надевания / снятия (2026-10-16)

`/equip` в обычный слот ждёт только `cumulative_stats/increment` — тот сам пересчитывает перки и
титулы; раньше после него перки и титулы вызывались ещё раз, последовательно. Быстрый слот и
`/unequip` ждут пересчёт перков (он двигает показатели профиля), а проверка титулов идёт фоном
после ответа (`_in_background`). Локально: equip ~0,45 с → ~0,25 с.

### Правка надетого предмета (2026-10-16)

`PUT /inventory/items/{id}` считает модификаторы каждого надетого экземпляра до и после правки
(с заточкой, камнями, прочностью — как equip) и фоном отправляет разницу носителям
(`_settle_wearers`, затем пересчёт перков). Раньше разница не применялась: equip прибавлял старые
числа, unequip вычитал новые, и характеристики носителя навсегда уезжали (на проде: уязвимость к
тьме у персонажа 989, исправлена вручную).


## Блокировка активности (FEAT-175)

`check_not_activity_locked` (`main.py`, через `app/activity_lock.py`): обмен (`trade/propose`,
`trade/{id}/items`, `trade/{id}/confirm` — проверяются обе стороны) и ремёсла (`crafting/{cid}/craft`,
`sharpen`, `refine`, `insert-gem`, `extract-gem`). **FEAT-198:** то же для записывающих операций аукциона —
`check_not_activity_locked(db, data.character_id)` в `crud.deposit_to_auction_storage`,
`create_auction_listing`, `place_bid`, `execute_buyout`, `claim_from_storage` (любая причина блокировки → 409,
в том числе тюрьма и встреча со стражей). Инвентарь, экипировка, чтение аукциона, изучение рецептов, опознание и
ремонт остаются доступными. Свиток возвращения домой проверяет блокировку, поэтому при ожидающей встрече со стражей
и в тюрьме он тоже недоступен.

Формулировки отказа одинаковы во всех сервисах (`activity_lock.lock_message`):
«Персонаж находится в подземелье» / «Персонаж без сознания — осталось 2 ч 10 мин» / FEAT-198 «Персонаж в
тюрьме — осталось 2 д 5 ч» / «Персонаж остановлен стражей — сначала нужно решить, как поступить» (для второго
участника — «Цель …», «Целевой персонаж …», «Другой участник обмена …»). Код ответа — **409**.

**FEAT-212 (охрана караванов):** `activity_lock.py` читает седьмую колонку `characters.escort_caravan_id` (пишет только character-service, миграция 051) → причина `caravan_escort`, приоритет jail > law_encounter > unconscious > dungeon > **caravan_escort** > asleep > reading. Текст отказа намеренно нейтральный для любого субъекта — «Персонаж: действие сейчас недоступно» (про караван ни слова: охранник скрыт). Цепочка на рассинхрон деплоя: полный SQL → без `escort_caravan_id` (051 ещё нет) → без колонок закона (039 ещё нет); колонку определяет `_is_missing_column(exc, names)` по имени, которое называет сама БД («Unknown column 'x'» / «no such column: x»), а не по подстроке во всём тексте ошибки (там эхом весь SQL). Файл battle-service и locations-service побайтно одинаков (md5), inventory-service — синхронный близнец.
Колонки `characters.dungeon_session_id` / `characters.unconscious_until` пишет только
character-service; остальные сервисы читают их из общей БД (как блокировку боя). В тестах
сервисов с таблицами-зеркалами `characters` conftest по умолчанию подменяет чтение на
«не заблокирован»; настоящий запрос проверяют тесты с маркером `real_activity_lock`.

FEAT-198: sync-копия `app/activity_lock.py` знает причины `jail` и `law_encounter` (приоритет jail >
law_encounter > unconscious > dungeon > asleep > reading); SELECT читает `jailed_until, law_encounter_id` и при
ошибке «unknown column» (миграция character-service `039_law` ещё не применена) повторяет старый запрос. Операции
`law_fine` / `law_bail` добавлены в копию `econ_core.py` (байтовая копия, сервис их не проводит).


## FEAT-237 этап 3 — обмен через гейт поста

`POST /inventory/trade/propose` после всех прежних проверок (владение, не сам с собой, одна локация, блокировки, бой,
нет активного обмена) спрашивает locations-service `GET /locations/internal/action-gate` (`X-Internal-Token`,
таймаут 5 с): есть ли у инициатора открытый гейт `trade` на цель на этой локации. Гейт **проверяется, не тратится** —
повторные предложения работают, пока персонаж на локации. Нет гейта или любая ошибка (fail-closed) → 403
«Нужен пост с действием «Обмен» с этим персонажем». Принимающая сторона гейт не требует. Хелпер `_has_action_gate`
(`main.py`); в тестах по умолчанию заглушен в `conftest.py` (`_trade_gate_default_open`), реальная проверка —
`tests/test_trade_gate.py` (маркер `real_trade_gate`).

## Запрет взаимодействия со своими персонажами (FEAT-239)

**Правило (FEAT-239).** Персонажи одного аккаунта не дают выгоды друг другу. «Один аккаунт» = оба — персонажи игроков (`is_npc = 0`) с одинаковым непустым `characters.user_id`; у НПС, мобов и отвязанных персонажей аккаунта нет — пути с ними не меняются. Админы без исключений. Проверка — модуль `app/account_links.py` (одинаковый контракт в locations / battle / inventory / character / party: `account_key`, `account_keys`, `characters_share_account`, `same_account_character_ids`, `drop_conflicting`); FEAT-240 расширит только `account_keys` (связанные аккаунты). Отказы — 403 с русским текстом (409 — страховка `create_battle` и одобрения админа). Проверки идут до списания гейта, денег и выдачи предметов. Лайки своих постов разрешены.

- Обмен: `POST /inventory/trade/propose` → 403 «Нельзя обмениваться со своим персонажем» до проверки гейта; `POST /inventory/trade/{id}/confirm` — повторная проверка (старые предложения / FEAT-240): предложение переводится в `cancelled`, ничего не передаётся.
- Аукцион: ставка (`crud.place_bid`) и выкуп (`crud.execute_buyout`) лота персонажа своего аккаунта → 403 «Нельзя покупать лот своего персонажа» (старые тексты для своего же лота — 400 — без изменений).
- Хранилище дома (`house_storage._rights`): жилец из аккаунта хозяина (старые строки / FEAT-240) не может ни класть, ни брать.

## Неопознанная добыча (FEAT-272)

- **Правило** (`crud.loot_arrives_unidentified`): снаряжение (`head, body, cloak, belt, ring, necklace, bracelet,
  weapon`) редкости `rare` и выше, выданное **как добыча** (`as_loot: true` во внутренней выдаче), приходит с
  `is_identified = false`. Обычная добыча, а также награды заданий, покупки, крафт, выдача админом, обмен —
  опознанными. Флаг ставят только battle-service (лут мобов) и dungeon-service (общий инвентарь забега, кроме
  купленного у торговца подземелья). Админский `POST /inventory/{cid}/items` флаг игнорирует.
- **Стопки** не смешивают опознанные и неопознанные строки: выдача кладёт в стопки того же состояния,
  `return_item_to_inventory` и `_add_items_to_inventory` (обмен, кладовая) — только в опознанные.
- **Что нельзя с неопознанным:** надеть (400 «Предмет не опознан»; при экипировке без `inventory_item_id`
  берётся сначала опознанный экземпляр), заточить, вставить камень, положить в рюкзак, продать торговцу/скупщику
  (их `sell-offers` / `fence/offers` считают только опознанные строки, удаление — `identified_only=true`), бросить
  на землю (иначе подобрали бы опознанным), обменять (`verify_item_ownership` / `execute_trade` /
  `_remove_items_from_inventory` видят только опознанные строки). **Можно:** выставить на аукцион (снимок
  `enhancement_data.is_identified` сохраняется и восстанавливается у покупателя), положить в кладовую дома
  (строка хранится отдельно с флагом), выбросить из инвентаря.
- **Опознание:** `POST /inventory/{cid}/identify {inventory_item_id}` — свиток с `identify_level` не ниже
  `crud.RARITY_IDENTIFY_LEVEL` (редкая — 1, эпическая/мифическая — 2, легендарная/божественная/демоническая — 3),
  тратится один свиток на строку.
- Тесты: `tests/test_feat272_drinks_and_loot.py`.

## Тип урона оружия в ответах (FEAT-273)

`primary_damage_type` (тип урона оружия, `null` у остального) отдаётся в `item` лотов аукциона и склада аукциона
(`AuctionItemInfo`, `crud._build_listing_response` и склад) и в строках кладовой дома
(`GET /inventory/houses/{id}/storage`). Инвентарь отдавал его и раньше. Тесты: `test_item_full_image.py`,
`test_house_storage.py`.

## Тираж — ограниченное число копий (FEAT-277)

Миграция `044_item_copies_pvp_bonus`: `items.max_copies` (INT NULL — NULL = без ограничения), `items.copies_alive`
(INT NOT NULL DEFAULT 0 — кэш для показа), `items.pvp_damage_bonus` (FLOAT, см. ниже) и таблица `item_copy_holds`
(id, item_id, quantity, expires_at, created_at; индекс `ix_item_copy_holds_item`).

**Что считается копией** (`copies.py`, `QUANTITY_HOLDERS`): сумка (`character_inventory.quantity`), надетое
(`equipment_slots`), походный рюкзак, хранилище дома, мебель дома (`house_furniture`, по строке), активные лоты
аукциона и его склад, земля (`location_loot`), общий лут группы в данже (`dungeon_session_inventory`),
невыгоревшие `item_copy_holds`. Камни и руны дополнительно считаются в JSON `socketed_gems` (сумка, надетое, дом) и
`enhancement_data.socketed_gems` (аукцион). Не считаются: предметы в обмене (они остаются в сумке), обещания
(`quest_reward_grants`, доставки фракций), абстрактные товары караванов.

**Как проверяется.** `copies.reserve_copies(db, item_id, qty, force=False)` внутри транзакции выдачи:
1. безлимитный предмет — выход без блокировок;
2. `SELECT … FOR UPDATE` строки `items` — параллельные выдачи одного предмета идут по очереди;
3. живой пересчёт копий (на MySQL — отдельным свежим соединением: один снимок REPEATABLE READ после блокировки,
   видит закоммиченные переносы целиком и не ставит блокировок на таблицы без индекса по `item_id`);
4. условный `UPDATE items SET copies_alive = :new WHERE id = :i AND max_copies >= :new` — 0 строк = `CopiesExhausted`.

Уменьшать счётчик не нужно: съеденная / проданная НПС / уничтоженная копия просто не найдётся при следующем пересчёте.
Крафт (`execute_craft`, переработка) вызывает ту же проверку; у результата рецепта тираж ставить нельзя (400 и при
правке предмета, и при сохранении рецепта). Сбор ресурсов (`award_gathering`) при упоре отдаёт столько, сколько
влезает (`available_copies`).

**Контракт для вызывающих.** `POST /inventory/internal/characters/{cid}/items` с `"check_copies": true` — выдача
НОВОЙ копии; без флага — перенос (подбор с земли, возвраты, раздача лута данжа) и не проверяется. При упоре —
`409 {"detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted", "item_id", "item_name", "price",
"max_copies", "copies_in_world", "requested"}`; ключ операции при этом не сгорает (транзакция откатывается).

| Путь | Сервис | При упоре |
|---|---|---|
| Награда задания (в т.ч. выбор награды, курьерские), подарок за ответ в диалоге, подарок поста-решения | locations | марки: `price × 2 × qty` (`COPIES_COMPENSATION_MULTIPLIER`), уведомление «…вместо него вы получили N марок», строка награды `compensated` |
| Покупка у НПС | locations | 409, деньги и запас возвращаются |
| Лут мобов | battle | просто не выпадает |
| Сундуки, лут комнат, события, кристалл маны | dungeon (`claim-copies`) | не выпадает |
| Торговец в данже | dungeon | 409, деньги не списываются |
| Награда боевого пропуска | battle-pass | марки `price × 2 × qty` |
| Награда звания фракции | character | марки `price × 2 × qty` (`faction_payout`, мир → персонаж) |
| Выдача админом | inventory | 409 с предупреждением; повтор с `force: true` выдаёт сверх тиража |

Новые эндпоинты:
- `POST /inventory/internal/items/{item_id}/claim-copies` (`X-Internal-Token`, тело `{quantity}`) — для данжа:
  резервирует копии и пишет `item_copy_holds` на `COPY_HOLD_TTL_SECONDS = 120`, пока данж вставляет свою строку.
  Безлимитный → `{limited: false}`, ничего не пишет.
- `GET /inventory/admin/items/{item_id}/copies` (`items:read`) — живой счёт «в мире: X / max», обновляет кэш.
- `POST /inventory/admin/items/recount-copies` (`items:update`, тело `{item_id?}`) — пересобрать `copies_alive` одного
  или всех ограниченных предметов.

## Урон по игрокам (FEAT-277)

`items.pvp_damage_bonus` (%, 0..100) — собственный модификатор предмета (не заточка и не камни). При надевании
уходит в `apply_modifiers` ключом `pvp_damage_bonus` и складывается в `character_attributes.pvp_damage_bonus`;
battle-service умножает итоговый урон на `1 + pct/100`, только если цель — персонаж игрока. Запрещён для
инструментов сбора (`GATHERING_TOOL_FORBIDDEN_STAT_FIELDS`).

## FEAT-279: меню рецептов и «Край происхождения»

- Миграция `045_item_origin_region`: `items.origin_region_id INT NULL` — край (`Regions.id` locations-service, без FK:
  таблица чужая). NULL — не региональный предмет. Поле в `ItemBase`/`ItemCreate` (частичный PUT без ключа его сохраняет,
  явный null очищает, id ≤ 0 → 422 «Край происхождения — идентификатор края…»), в админке предметов — селект
  «Край происхождения» (края по странам из `GET /locations/regions/lookup` + `/countries/lookup`).
- `GET /inventory/crafting/{character_id}/recipes`: `result_item` дополнительно несёт `crud.RECIPE_RESULT_MENU_FIELDS` —
  `item_level, is_food, is_drink, consumable_action, weapon_subclass, armor_subclass, resource_subcategory,
  health/mana/energy/stamina_recovery, origin_region_id` (у «???»-заглушки все null). По ним фронт раскладывает рецепты
  по категориям, сортирует по силе и делит блюда Повара по стране → краю.
- План заливки на прод (не применён): `chaldea_demo_quests/crafting/apply/origin_region_plan.json`.

## FEAT-278: «Сундук с выбором» (миграция 046)

- Миграция `046_choice_chest`: `items.is_choice_chest BOOL NOT NULL DEFAULT 0` + таблица `item_choice_options`
  (`chest_item_id` → `items.id`, `option_item_id` → `items.id`, оба `ON DELETE CASCADE`; `quantity`, `sort_order`;
  уникальна пара (сундук, вариант)). Без изменения ENUM `item_type`. Логика — `app/choice_chest.py`.
- Сундук — предмет типа `misc` с флагом. Неоткрытый — обычный предмет: стакается по `max_stack_size`, продаётся,
  передаётся в обмене, лежит в кладовой, бросается на землю, выставляется на аукцион, выдаётся любым путём выдачи
  (награды заданий, лут мобов и боссов, сундуки и комнаты данжей, БП) без особых правил. Неопознанным не бывает
  (`misc` не снаряжение, FEAT-272). Не используется: `use_item` → 400 «Сундук с выбором открывают через «Открыть»»,
  в быстрый слот не кладётся (`equip` → 400), в рюкзак не пакуется (только расходники).
- Редактор (`POST /inventory/items`, `PUT /inventory/items/{id}`): `is_choice_chest` + `choice_options:
  [{item_id, quantity}]` (replace-all; PUT без ключа сохраняет список). Проверки: только `misc` (422), у сундука нет
  `max_copies` (422 по телу / 400 по сохранённому состоянию), 2–20 вариантов, без повторов, количество 1–100,
  вариант существует, не сам сундук, без `max_copies` (400 с названием). Обратно: вариант какого-либо сундука не
  получает тираж (400 с названием сундука). Снятие флага или смена типа удаляет варианты. `ItemAdminRead.choice_options`
  (с названием, картинкой, редкостью, `max_copies` варианта) — только в админском теле, в internal/публичных нет.
- Игрок:
  - `GET /inventory/{character_id}/choice-chest/{inventory_item_id}` (JWT, свой персонаж) → `{inventory_item_id, chest:
    Item, options: [{item_id, quantity, fits_class, item: Item}]}`; `fits_class` — `equipment_rules` (класс/подкласс),
    только подсказка.
  - `POST /inventory/{character_id}/choice-chest/{inventory_item_id}/open` `{item_id}` → `{message, item_id, item_name,
    quantity, fits_class, …}`. Одна транзакция: строка сундука `SELECT … FOR UPDATE`, −1 сундук (строка удаляется на 0),
    вариант ложится в сумку опознанным; стопки, на которые он ложится, тоже читаются `FOR UPDATE` (без этого на MySQL
    параллельные открытия теряли начисление — поймано живьём). Любой вариант, в том числе неподходящий классу;
    уровень не ограничивает. Отказы с сохранением сундука: чужая/нет строки 404, не сундук 400, варианта нет в сундуке 400,
    вариант или сундук с тиражом (испорченные данные) 409, в бою 400, на добыче 400, в походе сумка закрыта 409.
- Тираж (FEAT-277): содержимое и сам сундук без тиража, поэтому открытие создаёт копию безлимитного предмета; строка
  сундука — обычный держатель в `character_inventory`, после открытия просто не считается.
- Генератор данжей (dungeon-service, FEAT-177) сундуки не берёт (`is_choice_chest = 0` в выборке каталога) —
  сундук кладут в комнату только руками.
- Стопки при выдаче (ревью FEAT-278): `crud.lock_open_stacks` — обычная выборка id незаполненных стопок, затем их
  чтение `FOR UPDATE` по первичному ключу с `populate_existing` (только блокировки записей, без gap-блокировок: две
  выдачи, которые обе создают новую строку, не упираются в deadlock). Используется в общем пути выдачи
  (`main._add_item_to_inventory_core` — internal и админский роуты), в `crud._add_items_to_inventory` (обмен, крафт,
  переработка, рюкзак, кладовая, магазин) и при открытии сундука. Перед чтением — `db.flush()` (autoflush выключен).

## FEAT-280: значок результата у предмета-рецепта

- `Items.recipe_result_image` / `recipe_result_name` — коррелированные скалярные подзапросы (`models._recipe_result_column`:
  `items.blueprint_recipe_id → recipes.result_item_id → items.image/name`). Едут в том же SELECT, что и предмет, —
  ни одного запроса на предмет; колонок в БД нет, миграции нет. NULL у всего, что не рецепт.
- Отдаются в `schemas.Item` (все ответы с ним: `GET /inventory/items`, `GET /inventory/{cid}/items`, карточка предмета,
  `GET /inventory/internal/items/{id}`) и в `AuctionItemInfo` (лоты и склад аукциона).
- Витрина торговца (locations-service `get_npc_shop_items_player`) берёт те же поля одним пакетным запросом
  `crud.get_recipe_results` (только если в продаже есть рецепты), превью товара —
  из шаблона `internal/items/{id}`. Тесты: `tests/test_feat280_recipe_result_badge.py`.
