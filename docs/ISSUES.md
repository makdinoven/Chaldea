# Chaldea - Known Issues & Tech Debt

Файл с известными проблемами, багами и техническим долгом. Приоритеты: CRITICAL / HIGH / MEDIUM / LOW.

---

## DONE / Learning notes

### ~~Бой: второе значение эффекта предмета терялось — «−2% уклонения» у огненного масла не работало~~ DONE (FEAT-275, 2026-12-31)
**Сервис:** battle-service
**Файл:** `services/battle-service/app/main.py` (`_normalize_item_effect_row`)
**Что было:** inventory-service отдаёт в снапшоте быстрых слотов `item_effects.secondary_magnitude`
(миграция inventory 026), движок эффектов его понимает (`buffs._normalize_effect`, снижение
уклонения у Возгорания), но нормализатор строк предмета собирал словарь из фиксированного набора
полей и `secondary_magnitude` в него не входил. Склянка огненного масла жгла, но уклонение не
снижала — ни при броске, ни через яд на оружии. Классический «тихий отказ»: ошибки нет, значение
просто пропадает.
**Исправление:** поле переносится, если задано (`None` — не переносится, как у навыков). Тесты —
`tests/test_item_effects.py::TestItemSecondaryMagnitude`.

### ~~Подземелья: десяток поломок, из-за которых данж ни разу не был пройден~~ DONE (FEAT-175 этап 1, 2026-10-22)
**Сервисы:** dungeon-service, character-service, battle-service, locations-service, inventory-service, user-service
**Что было:** телепорт-комната падала 500 (`_get_room_exits` с перепутанными аргументами); отказ при
входе оставлял персонажей в вечной `forming`-сессии; приглашения затаскивали в данж без согласия;
мобы данжа получали `respawn_at` и возрождались на поверхности; после вайпа сессия не закрывалась,
а персонажи 48 ч были «в подземелье»; брошенный забег жил вечно; итог боя приходил только опросом
при открытой странице и мог обработаться дважды; исходы событий `battle` (NameError `auth_token`),
`damage` (no-op), `heal` (ключ `heal_amount` против `heal_percent` редактора) и урон ловушек не
работали; ядро маны требовало двух бросков (шанс²), навсегда дописывало коридор в граф и было
недостижимо до завершения; частичный дележ нельзя было завершить; гонки двойных кликов (сундук,
торговец, дележ, воскрешение); выносливость списывалась при неудачном старте боя; боевую комнату
без мобов можно было пройти; переподключение WebSocket убивало новый сокет; имена «Персонаж #id»
(`profile["name"]` вместо `character_name`); админ-права проверяли роль вместо `dungeons:*`;
`room_config` не проверялся при обновлении (телепорт в −15); `/my-session` отвечал про чужих
персонажей; `mob_multiplier` ничего не делал.
**Исправление:** см. `docs/services/dungeon-service.md` и feature-файл FEAT-175 (блокировка
активности в character-service, колбэк боя, атомарный вход, свипер, вайп с оглушением на 1 ч).

### ~~Уязвимость: посты игроков пропускали `<form>`, `<input>` и `<style>` — фишинг и подмена интерфейса~~ DONE (2026-09-14)
**Сервис:** frontend
**Файлы:** `services/frontend/app-chaldea/src/utils/sanitizePostHtml.ts` (новый), `.../components/pages/LocationPage/PostCard.tsx`, `.../components/AdminModerationPage/AdminModerationPage.tsx`
**Описание:** Посты — это HTML, написанный игроками, и рендерятся через `dangerouslySetInnerHTML` после `DOMPurify.sanitize(html, { ADD_ATTR: ['data-archive-slug'] })`. Скрипты этот конфиг блокировал корректно, но **дефолты DOMPurify оставляют `<form>`, `<input>`, `<button>`, `<select>`, `<textarea>`, `<style>`**. То есть игрок мог положить в пост убедительную поддельную форму входа с `action` на свой сервер — её видели все, кто открывал локацию, — или `<style>`, чьи селекторы действуют на **всю страницу**, а не только на его пост (скрыть чужие посты, накрыть интерфейс). Конфиг к тому же был продублирован в двух файлах и неизбежно разошёлся бы.
**Исправление:** Один общий помощник `utils/sanitizePostHtml.ts`, который вызывают обе точки рендера. Политика переведена с deny-list на **allow-list**: вывод редактора TipTap — известное конечное множество, поэтому перечислены все допустимые теги и атрибуты, остальное удаляется (fail-closed). Инлайновый `style` сохранён (цвет — легальная возможность, FEAT-157), но допускается только по списку CSS-свойств, каждое привязано к тегам, на которых редактор его выпускает, и к шаблону значения; `position`, `z-index`, `transform`, `background-image: url(...)`, `width: 100vw` и т.п. вырезаются. `class` ограничен списком `archive-link` / `editor-link` — иначе игрок мог применить реальные классы из собранного CSS (`modal-overlay`).
**Проверено:** все 120 постов из БД и посты, полученные вживую из locations-service, после правки байт-в-байт совпадают со старым выводом; форма входа, `<style>`, оверлей, `url()`-маяк, `class="modal-overlay"`, `<script>`, `onerror`, `javascript:`, `<iframe>`, `id` — нейтрализованы. `npx tsc --noEmit` и `npm run build` зелёные.
**Осталось (отдельной задачей):** `utils/postText.ts` санитизирует тот же контент своим конфигом (`USE_PROFILES: { html: true }`) перед извлечением обычного текста — его стоит перевести на общий помощник. `ArchivePage/ArchiveArticlePage.tsx` и `RulesPage/RuleOverlay.tsx` рендерят контент, написанный админами (другой уровень доверия), и общую политику постов им применять нельзя без отдельного решения. Внешние ссылки в постах остаются — санитайзер не отличит фишинговую ссылку от обычной, это зона модерации.

### Prod-инцидент: взаимные HTTP-вызовы вычерпали QueuePool у character-service DONE (2026-09-04)
**Сервисы:** character-service, user-service, notification-service
**Симптом:** Прод «жутко лагает», внизу постоянно висит «Переподключение к серверу». При этом сервер здоров: load average 0.29, диск 40%, все контейнеры Up.
**Механика (цикл):**
1. `user-service` `GET /users/me` -> `_fetch_character_short()` -> ждёт `character-service /characters/{id}/short_info`.
2. `character-service` `GET /characters/{id}/profile` держал сессию из `Depends(get_db)` **и одновременно** ждал `user-service /users/{id}` до 5 секунд.
Соединение из пула удерживалось на всё время ожидания чужого HTTP. Пул (5 + 10 overflow) вычерпывался, дальше `sqlalchemy.exc.TimeoutError: QueuePool limit of size 5 overflow 10 reached`, и сервис переставал отвечать вообще — включая `/openapi.json`, который к БД не обращается.
**Как это убивало WebSocket:** деградировавший `/users/me` стабильно отвечал за 5.03–5.07 с (сработавший внутренний `timeout=5.0`, исключение проглатывалось). В `notification-service.authenticate_websocket` таймаут был ровно `5.0` — промах на десятки миллисекунд, `return None`, handshake закрывался с 403 для **всех** пользователей. Фронт (`useWebSocket.ts`) уходил в бесконечный реконнект. В логах — ни одной причины: `except Exception: return None`.
**Исправление:**
- `character-service/app/main.py::get_character_profile` — все поля материализуются до вызова, `db.close()` перед HTTP. Цикл разорван.
- `character-service/app/database.py` — пул 15 + 15 overflow, `pool_timeout=10` (fail-fast вместо 30 с).
- `notification-service/app/auth_http.py` — `AUTH_REQUEST_TIMEOUT = 15.0` (заведомо больше худшего случая `/users/me` = 2 x 5 с), логирование причины отказа, таймаут для `requests.get` (его вообще не было — поток мог зависнуть навсегда), 503 вместо зависания при недоступном user-service.
- `notification-service/app/database.py` — добавлены `pool_pre_ping` / `pool_recycle` (единственный сервис, где их не было).
**Правило на будущее:** никогда не держать сессию БД открытой через `await` на межсервисный HTTP. Таймаут вызывающего всегда должен быть строго больше суммарного худшего случая вызываемого — равные таймауты дают 100% отказов вместо деградации. `except Exception: return None` в пути аутентификации делает такой инцидент недиагностируемым.

### Баг: некорректный рендер пути между локациями при рисовании от большего id к меньшему DONE
**Сервис:** frontend (`AdminPathEditor`) + locations-service
**Файл:** `services/frontend/app-chaldea/src/components/AdminPathEditor/AdminPathEditorPage.tsx` (`handleDrawClick`)
**Описание:** При создании пути между локациями (`createNeighborWithPath`) фронтенд отправлял `locationId`/`neighbor_id` в том порядке, в котором пользователь кликал, а `path_data` — в порядке рисования. Backend (`locations-service/app/crud.py::add_neighbor`) хранит обе строки `LocationNeighbor` (forward + reverse) с одинаковым `path_data`. На чтении (`crud.py` ~428) region endpoint нормализует ребро к `(min_id, max_id)` и дедуплицирует по `seen_edges`: какая из двух строк будет оставлена — зависит от порядка итерации по БД. Если оставалась строка, где `location_id > neighbor_id`, код разворачивал `path_data`; иначе — нет. В результате, когда пользователь рисовал от локации с бóльшим id к локации с меньшим id, `path_data` мог остаться в исходном (обратном относительно `min→max`) порядке, и в `RegionMapEditor.tsx` (~строка 897) полилиния `[from, ...path_data, to]` рендерилась с «прыжками».
**Исправление:** В `handleDrawClick` перед dispatch `createNeighborWithPath` канонизируем направление: всегда отправляем `locationId = min(drawStartId, locId)`, `neighbor_id = max(...)`, и если рисование шло от большего id — реверсируем `drawWaypoints`. Благодаря этому обе строки в БД хранятся в порядке `min→max`, и существующая логика reverse при чтении работает консистентно в обоих направлениях. Аналогичный приём уже был применён в ветке «arrow → location» того же файла.
**Альтернатива (не реализована):** то же самое можно было сделать в backend `add_neighbor` (нормализовать порядок + reverse при swap), но чтобы минимизировать blast radius, правка сделана только на фронтенде.

### ~~Баг: редактор подрасы всегда открывался с расой «Человек» и переподчинял подрасу~~ DONE (2026-09-06)
**Сервис:** frontend (`AdminRaces`) + character-service (источник данных)
**Файлы:** `services/frontend/app-chaldea/src/components/Admin/AdminRaces/AdminRacesPage.tsx`, `SubraceForm.tsx`, `services/frontend/app-chaldea/src/redux/slices/racesSlice.ts`
**Описание:** В `/admin/races` при нажатии «Редактировать» у любой подрасы селект «Раса» показывал первую расу списка («Человек») вместо настоящей. Причина: список рисуется из `GET /characters/races` (`response_model=List[RaceWithSubraces]`), а вложенная схема `SubraceWithPreset` **не содержит `id_race`** (в отличие от `SubraceResponse`). Фронтенд же брал родителя из самой подрасы: `setDefaultRaceIdForSubrace(subrace.id_race)` -> `undefined`, дальше `SubraceForm` падал в фолбэк `races[0]`. При этом TypeScript ошибку не ловил: интерфейс `Subrace` объявлял `id_race: number` как обязательное поле, чего API не гарантирует.
**Тяжесть:** не косметика. `handleSaveSubrace` отправляет `id_race` из формы, поэтому обычное сохранение подрасы (например, правка описания эльфийских Сидов) молча **переподчиняло её расе «Человек»**, если админ не замечал подмену и не выбирал расу заново вручную.
**Предсуществующий:** появился вместе с самим экраном в FEAT-043 (`05b4029`); FEAT-154 (`18ba9ea`) трогала эти файлы, но только добавляла поля — к багу отношения не имеет.
**Исправление:** родительская раса берётся из строки списка, под которой отрисована подраса: `handleEditSubrace(e, subrace, race.id_race)` -> `subrace.id_race ?? raceId`. `Subrace.id_race` в слайсе помечен опциональным с комментарием, откуда он есть, а откуда нет, чтобы тип перестал врать. Фолбэк в `SubraceForm` переведён с `||` на `??`.
**Корень закрыт (2026-09-06):** в `SubraceWithPreset` добавлено поле `id_race` (аддитивно, заполняется из уже загруженной родительской расы в `GET /characters/races`), так что публичный ответ больше не умалчивает о родителе. Фронтенд-фикс оставлен как есть — он самодостаточен.
**Правило на будущее:** публичная (урезанная) схема ответа и админская схема одной и той же сущности не должны расходиться по ключам, которые потребители считают гарантированными; расхождение TypeScript не ловит.

### Alembic revision IDs должны быть ≤32 символов DONE (FEAT-123 hotfix)
**Сервис:** все сервисы с Alembic
**Описание:** Дефолтная ширина колонки `version_num` в таблицах `alembic_version_*` — VARCHAR(32). Если revision id длиннее, `alembic upgrade head` падает на финальном UPDATE: `(1406, "Data too long for column 'version_num' at row 1")`, контейнер не стартует (fail-fast).
**Случай:** В FEAT-123 миграция character-service имела id `015_add_teleport_links_and_cooldown` (35 символов) → переименована в `015_teleport_cooldown` (21).
**Правило:** Все новые revision id — ≤32 символов. Желательно ≤24, чтобы оставить запас. Формат: `NNN_short_slug`.

### ~~Баг: Мастер Телепорта (FEAT-123) был полностью нерабочим — SELECT по несуществующей колонке~~ DONE (2026-09-14, FEAT-162 task #6)
**Сервис:** character-service
**Файлы:** `services/character-service/app/crud.py` (`execute_teleport`), `services/character-service/app/main.py` (`get_teleport_options`)
**Описание:** Оба места читали активного персонажа запросом `SELECT current_character_id FROM users WHERE id = :uid`, тогда как колонка в таблице `users` называется `current_character` (имя `current_character_id` существует только в ответе `GET /users/me` user-service, где оно формируется на лету). Любой вызов `POST /characters/npcs/{id}/teleport` падал с 500: `(1054, "Unknown column 'current_character_id' in 'field list'")`. То есть вся фича «Мастер Телепорта» не работала с момента выпуска.
**Обнаружено:** FEAT-162 task #6 — при живой проверке гашения намерений после телепорта (баг блокировал проверку, поэтому исправлен в рамках задачи).
**Исправление:** имя колонки в обоих запросах приведено к фактическому (`current_character`), с поясняющим комментарием. Проверено вживую: телепорт 523 → 1173 вернул 200.
**Правило на будущее:** имя поля в схеме ответа сервиса-владельца не обязано совпадать с именем колонки в общей БД; сырой SQL по чужой таблице сверять со `SHOW COLUMNS`, а не с API-схемой.

### ~~Баг: персонаж с титулом не удалялся, а веерная очистка успевала его «выпотрошить»~~ DONE (2026-09-14)
**Сервис:** character-service
**Файлы:** `services/character-service/app/models.py` (`Character.titles`, `CharacterTitle.character_id`), `services/character-service/app/main.py` (`DELETE /characters/{character_id}`), миграция `022_character_titles_cascade`
**Описание:** `character_titles.character_id` входит в составной первичный ключ таблицы, а связь
`Character.titles` была объявлена без каскада. При `db.delete(character)` ORM пытался занулить
дочерний FK — колонку первичного ключа — и падал на коммите с
`AssertionError: Dependency rule on column 'characters.id' tried to blank-out primary key column
'character_titles.character_id'`. Хендлер ловил только `SQLAlchemyError`, поэтому `AssertionError`
уходил наружу **пустым 500 без `detail`** и без `db.rollback()`. На dev-БД так не удалялись 11
персонажей; остальные удалялись нормально. `character_titles` была единственной внешней ссылкой на
`characters` с правилом `NO ACTION` (у `teleport_links` обе — `CASCADE`).
**Почему это было хуже отказа:** веерная очистка соседних сервисов (inventory, skills, attributes,
user_characters, черновики постов) шла **до** удаления строки и успевала отработать. Неудачное
удаление оставляло персонажа «выпотрошенным, но живым»: инвентарь, навыки, атрибуты и связь с
пользователем стёрты, персонаж остался в публичном списке, а админу показано
«Не удалось удалить персонажа».
**Исправление:**
1. `Character.titles` получил `cascade="all, delete-orphan"`; миграция `022_char_titles_cascade`
   переводит FK `character_titles.character_id` на `ON DELETE CASCADE` (страховка для удалений
   в обход ORM). ORM-каскад работает и без миграции — они независимы.
2. Порядок в хендлере перевёрнут: сначала удаление строки + коммит, и только после успеха —
   best-effort очистка соседей. Полной атомарности тут не существует (очистка идёт по HTTP и не
   входит в транзакцию БД), поэтому выбран безопасный режим отказа.
3. `except SQLAlchemyError` заменён на `except Exception` с `rollback()`, `exc_info=True` и русским
   `detail` вместо пустого тела.
**Остаточный риск (осознанный):** при падении очистки *после* успешного удаления в соседних сервисах
остаются осиротевшие строки (инвентарь/навыки/атрибуты несуществующего персонажа). Игроку они не
видны — все публичные выборки идут INNER JOIN по `characters`, — и чинятся повторным вызовом
admin-эндпоинтов соседей. Это строго лучше «выпотрошенного» персонажа в списке ролей.
**Проверено вживую (2026-09-14):** до правки `DELETE /characters/999806` → 500 с пустым телом,
`AssertionError` в логах, у персонажа обнулились инвентарь/навыки/атрибуты/связь, сам он остался.
После — `200 OK`, строки `characters`, `character_titles`, `character_inventory`, `character_skills`,
`character_attributes`, `users_character` = 0; персонаж исчез из `/characters/list`,
`/characters/by_location`, `/characters/{id}/public` (404), `/characters/{id}/short_info` (404),
`/characters/{id}/full_profile` (404) и `/characters/home-leaderboards`. Принудительный сбой
удаления (временный FK `ON DELETE RESTRICT`) дал 500 **с русским detail**, и всё содержимое
персонажа осталось на месте — «выпотрошить» персонажа больше нельзя.
**Тесты:** теста на удаление персонажа с титулом нет — это прямой аналог фикстуры, которая
скрывала опечатку в колонке. QA: нужен тест `DELETE /characters/{id}` для персонажа с
`character_titles` и тест на порядок (при сбое удаления очистка соседей не вызывается).
**Правило на будущее:** связь на таблицу, где FK входит в первичный ключ, обязана иметь
`cascade="all, delete-orphan"`; необратимую очистку нельзя запускать раньше операции, ради которой
она делается.

---

## CRITICAL

### ~~27. JWT-секрет — публично известный fallback `your-secret-key`~~ DONE (2026-09-19, ротация на проде)
**Сервис:** user-service (docker/env)
**Файлы:** `docker-compose.yml:227` (`JWT_SECRET_KEY: ${JWT_SECRET_KEY:-your-secret-key}`), `.env` (ключ отсутствует), prod `.env` на VPS (fallofgods.top)
**Обнаружено:** FEAT-150 (Codebase Analyst, 2026-07-17). По решению пользователя — исправляется отдельной задачей, не в рамках FEAT-150.
**Описание:** `auth.py` берёт секрет из `JWT_SECRET_KEY`, но ни локальный, ни (по всем признакам) prod `.env` его не задают — используется дефолт `your-secret-key`, прописанный прямо в публичном репозитории. HS256-подпись с известным секретом означает, что **любой может изготовить валидный JWT с ролью admin** и пройти авторизацию во всех 12 сервисах (они валидируют токены через `GET /users/me` user-service). Это полная компрометация аутентификации.
**Решение:**
1. Сгенерировать криптостойкий секрет (например, `openssl rand -hex 32`) и прописать `JWT_SECRET_KEY` в prod `.env` на VPS.
2. Добавить `JWT_SECRET_KEY` в `.env.example` с маскированным значением-заглушкой.
3. Рассмотреть удаление fallback-значения из `docker-compose.yml` (fail-fast без секрета) — как минимум для prod-конфигурации.
**Цена:** смена секрета инвалидирует все выданные токены → однократный принудительный re-logout всех пользователей (после FEAT-150 достаточно одного повторного входа; refresh-токены со старой подписью тоже перестанут работать). Скоординировать с деплоем.
**Сделано (2026-09-19):** на проде в `.env` прописан случайный секрет (64 hex), user-service пересоздан (`up -d --force-recreate`). Проверено: в контейнере секрет не дефолтный, а токен, подделанный старым `your-secret-key` с ролью admin, получает 401; вход и админка работают. Осталось (мелочь, отдельно): заглушка `JWT_SECRET_KEY` в `.env.example` и удаление публичного fallback из `docker-compose.yml`, чтобы сервис падал без секрета, а не поднимался с известным.
**Уточнено (Codebase Analyst, FEAT-169, 2026-09-19):** пункт 2 («заглушка в `.env.example`») **уже выполнен** — `.env.example:21` содержит `JWT_SECRET_KEY=change-me-jwt-secret-at-least-32-chars`. Остаётся только пункт 3. Заодно: сервис уже фейлится сам — `user-service/auth.py:13` читает `os.environ["JWT_SECRET_KEY"]` на импорте (KeyError), так что удаления fallback из `docker-compose.yml:248` достаточно; в `docker-compose.prod.yml` переменной нет вовсе, prod наследует ту же строку из базового файла. Локальный `.env` **не содержит** ни `JWT_SECRET_KEY`, ни `INTERNAL_SERVICE_TOKEN` — снятие fallback'ов сломает локальную разработку, пока оба ключа не добавят в `.env`.
**Закрыто полностью (FEAT-169, задачи #1/#9):** пункт 3 выполнен — в `docker-compose.yml` осталось `JWT_SECRET_KEY: ${JWT_SECRET_KEY}` без значения по умолчанию, литерал `your-secret-key` больше не встречается в репозитории ни разу (prod-файл user-service не переопределяет и наследует ту же строку). Заодно закрыта дыра, которой не было в исходной записи: `os.environ["JWT_SECRET_KEY"]` падал с голым `KeyError`, но **пустую строку пропускал** — теперь `user-service/auth.py` явно проверяет на непустоту и падает с `RuntimeError`, потому что compose без ключа в `.env` подставляет именно пустую строку, а не отсутствие переменной. Локальный `.env` (в gitignore) оба ключа получил; требование записано в `.env.example` и `docs/ARCHITECTURE.md`.

---

## HIGH

### ~~Баг: перезарядка навыков тикает на ходах всех участников боя~~ DONE (2026-12-16)
- **Сервис:** battle-service. Исправлено: `decrement_cooldowns(state, pid)` тикает только ходящего, после `_ensure_not_on_cooldown` и до `set_cooldown`; то же в `handle_expired_turn`. КД N = ровно N своих ходов блок, доступен на N+1-м. Тесты: `test_battle_fixes.py` (`TestOwnTurnCooldown*`), `test_turn_timeout.py`. Эффективные КД выросли (в 1×1 примерно вдвое) — возможен ребаланс значений.

### ~~Баг: любой игрок может выключить автобой моба (и любого участника, включённого изнутри) — бесплатная победа в PvE~~ DONE (FEAT-212, 2026-11-12)
- **Сервис:** autobattle-service
- **Файлы:** `services/autobattle-service/app/main.py:210-222` (`POST /unregister`), `:188-207` (`/internal/register` не заполняет `OWNER`), `:225-235` (`/speed` — то же)
- **Описание:** `/autobattle/unregister` открыт через gateway (`nginx.conf` блокирует только `/autobattle/internal/`) и проверяет владельца так: `if registered_owner is not None and registered_owner != user.id: 403`. Участники, зарегистрированные battle-service через `/internal/register` (все мобы и NPC в PvE-боях), в `OWNER` не попадают — значит, **любой авторизованный пользователь** может снять их с автобоя по `participant_id` (виден в состоянии боя). Моб перестаёт ходить, через 24 ч свипер выбивает его по таймауту (`battle-service/app/main.py:6932+`, hp=0), и бой засчитывается игроку как победа с наградами. FEAT-212 (охрана караванов) собирается регистрировать так же оффлайн-игроков — налётчик сможет выключить автобой охранника.
- **Возможное решение:** у участников без `OWNER` (внутренняя регистрация) публичный `/unregister` и `/speed` должны отвечать 403/404; владельцем внутренне зарегистрированного игрока считать владельца его персонажа (`get_character_owner`), как в публичном `/register`.
- **Обнаружено:** FEAT-212, анализ (2026-11-12).
**Исправлено (FEAT-212):** новый `_resolve_owner(pid)` — `OWNER`, иначе бой из `PID_BATTLE` → участник → `character_id` → `get_character_owner` (у мобов/NPC и при ошибке — `None`). `/unregister`: неизвестный pid (нет ни в `ALLOWED`, ни в `OWNER`) — тихий no-op `{"ok": true}`; иначе владелец ≠ пользователь (в том числе `None`) → 403 «Вы не можете отменить автобой чужого персонажа». `/speed`: то же правило (404 для незарегистрированного осталось). Заодно охранникам каравана в налёте автобой запрещён (`autobattle_forbidden` в состоянии боя → 403 в `/register`). Тесты, закреплявшие старое поведение (`test_unregister_unowned_pid_*`, `test_no_owner_entry_*`), перевёрнуты на 403.

### ~~Баг: окна «Выдать перк/титул» и выбор персонажа в профессиях роняют админку (`chars.filter is not a function`)~~ DONE (FEAT-210, 2026-11-10)
~~- **Сервис:** frontend~~
~~- **Файлы:** `components/Admin/PerksPage/GrantPerkModal.tsx:48,65`, `components/Admin/TitlesPage/GrantTitleModal.tsx:48,65`, `components/Admin/ProfessionsAdminPage/ProfessionsAdminPage.tsx:113,118`, `api/characters.js` (`fetchCharacters`)~~
~~- **Описание:** `GET /characters/list` стал постраничным (`{items, total, page, page_size}`, 20 по умолчанию), а `fetchCharacters()` отдаёт ответ как есть и вызывающие кладут объект в state массива → при открытии окна React падает целиком (белый экран). То же было в «Выдать предмет» — там исправлено в FEAT-210 (переход на `fetchCharactersList` с серверным поиском `q`, `page_size=100`). Остальным трём местам нужно то же самое.~~
~~- **Найдено:** FEAT-210, 2026-11-10~~
**Исправлено:** все три места переведены на `fetchCharactersList` с серверным поиском `q` и `page_size=100`, как «Выдать предмет».

### ~~Уязвимость: посты на стене профиля рендерятся вообще без санитайзера~~ DONE (2026-09-20)
~~**Сервис:** frontend~~
~~**Файлы:** `UserProfilePage/WallSection.tsx:173`, `ProfilePage/PostHistoryTab/PostHistoryTab.tsx:79`~~
~~**Обнаружено:** Codebase Analyst, FEAT-174 (2026-09-20), при сверке путей рендера HTML.~~
~~**Описание:** обе точки делали `dangerouslySetInnerHTML={{ __html: post.content }}` напрямую, без `DOMPurify` вообще — хранимый XSS в контенте, который пишет любой игрок, а читают все посетители профиля. Эти два экрана не попали в зачистку 2026-09-14.~~
**Исправлено 2026-09-20** (отдельным коммитом, не в составе FEAT-174): оба места прогнаны через общий `sanitizePostHtml` — уровень доверия тот же, что у `PostCard`. Проверено, что других точек вывода без очистки не осталось: `ArchiveArticlePage` использует `sanitizeContent`, `PostCard` — `sanitizePostHtml`, `RuleOverlay` — `DOMPurify.sanitize` (админский контент, политика сознательно свободнее). `tsc --noEmit` и `npm run build` зелёные.

### ~~Утечка ПДн: `GET /users/{id}` анонимно отдавал e-mail живого человека~~ DONE (FEAT-171, задача #25)
~~**Сервис:** user-service~~
~~**Файлы:** `services/user-service/main.py:2254` (`get_user_by_id`, ни одной зависимости), `:748` (`GET /users/admins`), `schemas.py:50` (`UserRead` с полем `email`)~~
~~**Обнаружено:** FEAT-171 (Reviewer, review #1, 2026-09-19). Проверено вживую: `GET /users/7` без токена возвращал настоящий адрес.~~
**Исправлено (FEAT-171, задача #25):** публичной схемой стала `schemas.UserPublicRead` (`id`, `username`, `role`, `avatar`, `registered_at`), а `UserRead` теперь **наследуется от неё** и лишь добавляет `email` — направление наследования выбрано так, что новое приватное поле не может просочиться в публичный ответ. `GET /users/{id}` получил `get_optional_user` и отдаёт `UserRead` только владельцу учётки и админу/модератору с правом `users:read`; всем остальным ключа `email` в JSON **нет вовсе**. `GET /users/admins` (одним анонимным запросом отдавал адреса **всех** администраторов) переведён на ту же публичную схему — его единственный потребитель, consumer notification-service, читает только `id`. Внутренний двойник не понадобился: оба межсервисных вызывающих (`character-service/app/main.py:2252,2369,2476`, `locations-service/app/crud.py:6892`) берут отсюда только `username`.

### ~~Уязвимость: `POST /attributes/cumulative_stats/increment` открыт через gateway без авторизации~~ DONE (FEAT-167, задача #17)
~~Найдено Reviewer'ом в FEAT-167: эндпоинт был помечен как internal, но лежал не под `/attributes/internal/`, поэтому анонимный `POST` через gateway отвечал `200 {"detail":"Stats updated"}` и позволял накручивать `pve_kills` / `pvp_wins` / `total_damage_dealt` любому персонажу, а заодно **открывать перки** (обработчик возвращает `newly_unlocked_perks`).~~
**Исправлено в том же пуше:** на эндпоинт повешен `Depends(verify_internal_token)`; все четыре вызывающих (`battle-service/app/main.py`, `inventory-service/app/main.py`, `locations-service/app/main.py`, `skills-service/app/main.py`) шлют `X-Internal-Token`. Проверено вживую Reviewer'ом: анонимно → 401, все четыре вызывающих → 200/400 (т.е. авторизацию проходят).

### ~~Уязвимость: создание атрибутов и инвентаря доступно анонимно через gateway~~ DONE (FEAT-167, задачи #17/#18)
~~Найдено Reviewer'ом в FEAT-167: `POST /attributes/` и `POST /inventory/` не имели ни одной зависимости, и nginx их не резал — снаружи можно было создавать строки атрибутов и инвентаря для произвольных `character_id`.~~
**Исправлено в том же пуше:** оба под `Depends(verify_internal_token)`; единственный вызывающий, character-service, шлёт заголовок из всех трёх мест (`crud.send_attributes_request`, `crud.send_inventory_request`, `crud._sync_send_attributes_request` — спавн моба). Проверено вживую: анонимно оба → 401, все три клиентские функции в живом контейнере → 200 с созданием строк. **Остаётся открытым** более широкий долг ниже — «большинство внутренних эндпоинтов защищены только nginx».

### ~~Уязвимость: `GET /inventory/characters/{id}/fast_slots` отдаётся без авторизации~~ DONE (FEAT-169, задачи #3/#14)
**Сервис:** inventory-service
**Файл:** `services/inventory-service/app/main.py:1252-1259` (`get_fast_slots` — единственная зависимость `Depends(get_db)`; в записи ниже был устаревший диапазон 1186-1193, поправлено Analyst'ом в FEAT-169)
**Обнаружено:** FEAT-168 (QA, 2026-09-19) — предсуществующий долг, фичей не внесён.
**Приоритет:** HIGH
**Описание:** маршрут лежит под публичным префиксом `/inventory/` (nginx его не режет) и не проверяет ни JWT, ни владение персонажем: любой анонимный запрос отдаёт содержимое пояса произвольного `character_id`. После FEAT-168 ответ стал заметно богаче — к составу пояса добавились боевая настройка предмета (`consumable_action`, `coating_turns`, `coating_bonus_damage`) и полные строки `item_effects` / `item_damage_entries`, то есть разведка снаряжения противника перед боем стала точнее. Записи в БД маршрут не меняет, поэтому это утечка, а не порча данных. Архитектурная секция фичи (§3.3.3) утверждает «Auth unchanged (`get_current_user_via_http` + ownership check)» — в коде этой проверки нет ни до, ни после FEAT-168.
**Тест:** `services/inventory-service/app/tests/test_fast_slots_payload.py::TestFastSlotsAuth::test_fast_slots_requires_auth` — помечен `xfail` (non-strict), станет зелёным сам, когда проверку добавят.
**Возможное решение:** повесить `Depends(get_current_user_via_http)` + `verify_character_ownership`; учесть, что battle-service ходит сюда сервер-сервер (`battle-service/app/inventory_client.py:118`) — ему понадобится либо `X-Internal-Token`, либо отдельный internal-маршрут.
**Исправлено (FEAT-169):** маршрут разложен на два по образцу FEAT-167. Игровой путь остался прежним и получил `Depends(get_current_user_via_http)` + существующий `verify_character_ownership` (анонимно → 401, чужой персонаж → 403, свой → 200). Для battle-service добавлен близнец `GET /inventory/internal/characters/{id}/fast_slots` под `verify_internal_token` — проверки владения на нём нет намеренно, у мобов и NPC `user_id IS NULL`. Тело общее (`_get_fast_slots_core`), ответ байт в байт прежний. `battle-service/app/inventory_client.py:118` переведён на internal-путь и шлёт заголовок. `xfail` с `TestFastSlotsAuth::test_fast_slots_requires_auth` снят — тест зелёный сам по себе; анонимные вызовы в `test_equip_locking.py`, `test_npc_equipment.py`, `test_item_out_schemas_serve_stored_rows.py` переведены на internal-маршрут.

### ~~Долг: оставшиеся `/internal/*` маршруты char-attrs и inventory защищены только nginx~~ DONE (FEAT-169, задачи #3/#4)
**Сервисы:** character-attributes-service, inventory-service
**Файлы:** `character-attributes-service/app/main.py` (`POST /attributes/internal/settle-regen`, `/internal/{id}/satiety`, `/internal/{id}/reconcile-perks`), `inventory-service/app/main.py` (`POST /inventory/internal/characters/{id}/revalidate-equipment`, `/internal/characters/{id}/consume_item`, `/internal/characters/{id}/free_slots_check`, `/internal/characters/{id}/gathering/award`, `/internal/update-durability`)
**Обнаружено:** FEAT-167 (Architect §3.8.2 / Reviewer, 2026-09-18) — перечень сверен по таблице роутов после задач #17/#18.
**Приоритет:** HIGH
**Описание:** восемь маршрутов принимают запрос без единой проверки в самом сервисе; единственный слой — `location /…/internal/ { return 403; }` в nginx. Любая ошибка в ingress или доступ внутрь compose-сети открывает выдачу ресурсов сбора, списание предметов, снятие прочности и досчёт восстановления. Оба сервиса **уже имеют** `verify_internal_token` в `app/auth_http.py` (добавлен FEAT-167), так что правка построчная — но требует синхронно обновить вызывающих (в частности `party-service` → `/attributes/internal/settle-regen`, у которого токен появился только в FEAT-167).
**Возможное решение:** повесить `Depends(verify_internal_token)` на все восемь и добавить заголовок вызывающим; отдельной задачей, вместе с общей записью «большинство внутренних эндпоинтов защищены только nginx» ниже.
**Уточнено (Codebase Analyst, FEAT-169, 2026-09-19):** перечень сверен — ровно восемь, ни один не вызывается с фронтенда, так что internal-двойники (как в FEAT-167 для выдачи предметов) не нужны. Два более новых internal-маршрута inventory-service (`GET /internal/characters/{id}/xp-multiplier` `main.py:1773` и `…/xp-multipliers` `:1807`, оба FEAT-168) **уже** под `verify_internal_token`. Вызывающие и их готовность: satiety ← `inventory/main.py:3443` (хелпер есть), reconcile-perks ← `inventory/main.py:844-870` + `character-service/main.py:1963` (хелперы есть), revalidate-equipment ← `skills/main.py:734` (есть), free_slots_check ← `locations/crud.py:7374` (есть), gathering/award ← `locations/crud.py:6381` (есть), settle-regen ← `party/crud.py:22` (хелпер лежит в `party/main.py:53` — из `crud.py` не импортируется, циклический импорт), consume_item ← `battle/inventory_client.py:23` и update-durability ← `:83` (**в этом модуле хелпера нет вообще**). Шесть из восьми вызывающих проглатывают ошибку с WARNING — забытый заголовок даст тихую деградацию, а не отказ.
**Исправлено (FEAT-169):** на все восемь повешен `Depends(verify_internal_token)` (пусто → 503, чужой/отсутствующий заголовок → 401, русский `detail`). Все вызывающие обновлены синхронно: satiety и reconcile-perks — `inventory/main.py`, reconcile-perks — `character-service/main.py`, revalidate-equipment — `skills/main.py`, free_slots_check и gathering/award — `locations/crud.py`, settle-regen — `party/crud.py` через новый leaf-модуль `party-service/app/internal_auth.py` (хелпер лежал в `main.py`, из `crud.py` его было не импортировать — цикл), consume_item и update-durability — `battle-service/app/inventory_client.py`, куда добавлен локальный `_internal_token_headers()` (импорт из `main` дал бы цикл). Ровно из-за тихой деградации QA проверяет **сам заголовок на реальной клиентской функции** (`call.kwargs["headers"]["X-Internal-Token"]`), а не «ничего не упало»; закрыты и два пробела в покрытии — у `update-durability` и `reconcile-perks` не было ни одного HTTP-теста.

### ~~Долг: `INTERNAL_SERVICE_TOKEN` имеет публично известный fallback `dev-internal-token-change-me`~~ DONE (FEAT-169, задача #1)
**Сервисы:** character-service, character-attributes-service, locations-service, battle-service, inventory-service, skills-service, dungeon-service, party-service, battle-pass-service, celery-worker (все, кому токен задан в compose — после FEAT-167 это 10 сервисов)
**Файлы:** `docker-compose.yml`, `docker-compose.prod.yml` (объявление `${INTERNAL_SERVICE_TOKEN:-dev-internal-token-change-me}` у каждого из 10 сервисов), `.env.example:28`
**Обнаружено:** FEAT-162 (Reviewer, 2026-09-14). Долг **пред­существующий** — дефолт был прописан ещё до FEAT-162 для четырёх сервисов; фича лишь распространила ту же строку на ещё два и сделала её несущей.
**Описание:** во всех compose-файлах токен объявлен как `${INTERNAL_SERVICE_TOKEN:-dev-internal-token-change-me}`. Если переменная не задана в prod `.env` на VPS, все сервисы поднимутся с дефолтом, прописанным прямо в публичном репозитории. После FEAT-162 на этом токене держится второй (и для шести эндпоинтов — фактически единственный прикладной) слой защиты internal-маршрутов: `verify_internal_token` сравнивает заголовок именно с ним. Тот же класс проблемы, что и запись 27 про `JWT_SECRET_KEY`.
**Почему не CRITICAL:** первый слой (nginx `return 403` на всех `/internal/`-префиксах) остаётся, и порты сервисов в prod наружу не открыты — эксплуатация требует доступа внутрь compose-сети либо ошибки в ingress.
**Возможное решение:** сгенерировать криптостойкое значение (`openssl rand -hex 32`), прописать `INTERNAL_SERVICE_TOKEN` в prod `.env`, добавить в `.env.example` маскированную заглушку и рассмотреть удаление fallback-значения из `docker-compose.prod.yml` (fail-closed: без токена сервис отдаёт 503 — механизм уже реализован).
**Дополнено (Codebase Analyst, FEAT-167):** токен вообще не проброшен **party-service** и **battle-pass-service** — ни в `docker-compose.yml`, ни в `docker-compose.prod.yml`. Оба вызывают эндпоинты, которые FEAT-167 закрывает (party → `active_experience`/`passive_experience`, battle-pass → `POST /inventory/{id}/items`), и оба проглатывают ошибку с warning'ом. Без правки compose тихо пропадут опыт отряда и предметные награды боевого пропуска. FEAT-167 добавил переменную обоим (проверено на смёрженном prod-конфиге); после этого каждый новый сервис-вызывающий обязан получать её сразу.
**Дополнено (Reviewer, FEAT-167, 2026-09-18):** после FEAT-167 токен стал единственным прикладным слоем ещё для ~12 маршрутов (шесть изменяющих `/attributes/{id}/…`, новый `POST /inventory/internal/characters/{id}/items` и остальные `/internal/`-пути). **Настоящее значение обязательно задать в prod `.env` в том же пуше, что и FEAT-167** — иначе прод поедет с публично известной строкой.
**Исправлено (FEAT-169, задача #1):** в `docker-compose.prod.yml` у **каждого** потребителя стоит строгая форма `${INTERNAL_SERVICE_TOKEN:?INTERNAL_SERVICE_TOKEN is required in production}` — 7 строк переписаны с fallback'а и 6 добавлены. Шесть добавленных важнее семи переписанных: char-attrs, inventory и locations получали переменную **только** из базового файла, то есть при правке одних лишь объявленных в prod сервисов они уехали бы в прод на публичном `dev-internal-token-change-me`; ещё три (user-service, notification-service, autobattle-service) стали потребителями впервые и добавлены в **оба** файла. В `docker-compose.yml` (dev) fallback сохранён осознанно — свежий клон должен подниматься из коробки; потребителей в dev стало 13.
**Приёмка была эмпирической, а не «по рассуждению»:** посервисный diff окружения до/после на смёрженном конфиге (`docker compose -f docker-compose.yml -f docker-compose.prod.yml config`) дал ровно три добавленных ключа и ни одной потери — то есть блок `environment:` в prod-файле действительно **мержится** с базовым, а не заменяет его (проверено, потому что рядом в том же файле используется `!reset []` именно из-за merge-семантики). С секретами в `.env` — ноль вхождений `dev-internal-token-change-me`; без них prod-конфиг падает с `required variable INTERNAL_SERVICE_TOKEN is missing a value`, а dev поднимается с fallback'ом.
**Побочный эффект, который надо знать деплоящему:** строгая форма `:?` роняет `config`/`ps`/`down`/`up` для **всего** стека, а не один контейнер. См. `docs/ARCHITECTURE.md`, раздел «Секреты и fail-fast».
**Комментарий в `.env.example` тоже исправлен:** он описывал только сценарий FEAT-125 (battle-service → skills-service `GET /skills/{id}/resolved`), хотя потребителей уже 13.

### ~~Уязвимость: `POST /skills/assign_multiple` и `POST /skills/` открыты через gateway без авторизации~~ DONE (FEAT-169, задачи #2/#7)
**Сервис:** skills-service
**Файлы:** `services/skills-service/app/main.py:567` (`assign_multiple_skills`), `services/skills-service/app/main.py:75` (`legacy_create_skills_for_new_character`)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19), систематический прогон таблиц роутов против обоих nginx-конфигов. Предсуществующий долг.
**Приоритет:** HIGH
**Описание:** у обоих обработчиков единственная зависимость — `Depends(get_db)`, `character_id` берётся **из тела запроса**, а nginx проксирует `/skills/` целиком (`nginx.conf:264`, `nginx.prod.conf` — тот же блок) без каких-либо правил. Анонимный запрос может назначить любому персонажу любой набор навыков по их id (`assign_multiple`) или создать/привязать базовый навык (`POST /skills/`). Ровно тот же класс, что закрытая в FEAT-167 дыра с выдачей предметов, только про навыки.
**Возможное решение:** развести как в FEAT-167 — internal-маршрут под `Depends(verify_internal_token)` для вызова из character-service при создании персонажа, и/или `get_current_user_via_http` + проверка владения; вторым слоем добавить правило в оба nginx-конфига.
**Исправлено (FEAT-169):** решение принято по вызывающим каждого маршрута, а не одним правилом на оба. У `assign_multiple` вызывающих двое — character-service при одобрении заявки и **админский** редактор НПС (`NpcStatsEditor.tsx:249`), который назначает навыки чужому персонажу, поэтому проверка владения его бы сломала: маршрут разложен на internal-близнец `POST /skills/internal/assign_multiple` (`verify_internal_token`, на него переведён `character-service/app/crud.py:1547`) и публичный путь под `require_permission("skills:create")` — разрешение уже существует у соседнего `POST /skills/admin/character_skills/`, новой строки в `permissions` и миграции не понадобилось. Legacy `POST /skills/` в проде не вызывается ни разу (только тесты), закрыт `verify_internal_token`. В `skills-service/app/auth_http.py` добавлен **стандартный** `verify_internal_token`; существующий `allow_jwt_or_service_token` намеренно не расширяли — он сверяет токен как Bearer, и смешение сделало бы один секрет валидным в двух позициях заголовка.
**Вторым слоем (задача #2):** `/skills/` был единственным семейством вообще без правила deny. В оба nginx-конфига добавлены `location /skills/internal/ { return 403; }` и `location = /skills/ { limit_except GET HEAD { deny all; } }` (точное совпадение — подпути не задеты). Проверено вживую на обоих конфигах: `nginx -t` зелёный; `POST /skills/` → 403, `GET`/`HEAD /skills/` → 200, `/skills/internal/...` → 403, при этом `/skills/1`, `/skills/1/resolved`, `/skills/assign_multiple`, `/skills/admin/...` и `DELETE /skills/character_skills/...` проходят как раньше.

### ~~Уязвимость: `POST /users/{user_id}/activity/increment` открыт через gateway без авторизации~~ DONE (FEAT-169, задачи #9/#11)
**Сервис:** user-service
**Файл:** `services/user-service/main.py:1656` (`increment_activity_points`)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19).
**Приоритет:** MEDIUM
**Описание:** в докстроке написано «Internal service-to-service call, no auth required», но маршрут лежит **не** под `/users/internal/`, поэтому правило `location /users/internal/ { return 403; }` (`nginx.conf:118`, `nginx.prod.conf:141`) его не ловит. Любой анонимный POST накручивает `activity_points` произвольному пользователю на произвольную величину. Один в один сценарий `POST /attributes/cumulative_stats/increment`, закрытый в FEAT-167.
**Возможное решение:** перенести под `/users/internal/` и повесить `verify_internal_token` (в user-service его ещё нет — добавить по образцу `character-service/app/auth_http.py:78-95`), синхронно обновить вызывающих.
**Исправлено (FEAT-169):** маршрут перенесён на `POST /users/internal/{user_id}/activity/increment` под `verify_internal_token` (механизм добавлен в `user-service/auth.py` — в сервисе его не было вовсе); старый путь удалён, а не оставлен алиасом, и теперь отдаёт 404. Новый путь попадает под существующее правило nginx `location /users/internal/ { return 403; }` — проверено вживую на обоих конфигах. Единственный вызывающий, `notification-service/app/chat_routes.py:138`, переведён на новый путь и шлёт заголовок; заодно `except: pass` заменён на `logger.warning`, иначе будущая поломка была бы полностью немой. Пока маршрут трогали, добавлена валидация `points: int = Field(1, ge=1, le=100)` — раньше принимались и отрицательные значения. user-service и notification-service получили `INTERNAL_SERVICE_TOKEN` в обоих compose-файлах.

### ~~Уязвимость: открытые изменяющие маршруты locations-service (прогресс квестов и выбор в диалоге)~~ DONE (FEAT-169, задача #8)
**Сервис:** locations-service
**Файлы:** `services/locations-service/app/main.py:3133` (`update_quest_progress`), `services/locations-service/app/main.py:2488` (`choose_dialogue_option`)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19).
**Приоритет:** MEDIUM
**Описание:** обе ручки берут `character_id` из тела и не проверяют ничего. `/quests/progress/update` двигает объектив квеста произвольного персонажа на произвольный инкремент (завершение квеста платит награду); выбор узла диалога у NPC может выдавать квесты. nginx режет только `/locations/internal/` и `/locations/quests/internal/`, эти два пути — нет.
**Возможное решение:** `update_quest_progress` — очевидный internal-маршрут (перенести под `/locations/quests/internal/` + `verify_internal_token`, механизм в сервисе уже есть — `main.py:3750`); диалог — игровой маршрут, ему нужен JWT + проверка владения персонажем.
**Исправлено (FEAT-169):** `update_quest_progress` перенесён на `POST /locations/quests/internal/progress/update` под `verify_internal_token`; старый путь удалён (вызывающих у него не было вообще — ни сервиса, ни фронтенда, ни теста), новый попадает под существующее правило nginx `location /locations/quests/internal/ { return 403; }` — проверено вживую. Нюанс реализации: объявлять маршрут пришлось **ниже** определения `verify_internal_token`, декоратор выполняется на импорте и иначе даёт `NameError`.
**Диалог закрыт только JWT, проверки владения намеренно нет** — вопреки строке «Возможное решение» выше. В теле запроса (`DialogueChooseRequest = {option_id}`) `character_id` отсутствует как поле, а обработчик только ходит по дереву диалога и ничего не выдаёт (квест берётся отдельной ручкой `POST /locations/quests/{id}/accept`). Добавлять `character_id` ради проверки — ломать контракт и править фронтенд без выигрыша в защите; аутентификация и так убирает анонимный доступ.

### Долг: неаутентифицированные чтения чужих данных (инвентарь, атрибуты, профиль, чат)
**Сервисы:** inventory-service, character-attributes-service, character-service, user-service, notification-service
**Файлы:** `inventory/app/main.py:361` (`GET /inventory/{id}/items`), `:766` (`GET /inventory/{id}/equipment`), `character-attributes-service/app/main.py:357` (`GET /attributes/{id}`), `:332` (`GET /attributes/{id}/perks`), `character-service/app/main.py:1911` (`GET /characters/{id}/full_profile`), `user-service/main.py:702` (`GET /users/all`), `notification-service/app/chat_routes.py:153` (`GET /notifications/chat/messages`)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19) — тот же класс, что дыра с `fast_slots`.
**Приоритет:** LOW–MEDIUM
**Описание:** всё это отдаётся анонимно через gateway. Инвентарь и экипировка чужого персонажа — прямая разведка перед боем; `GET /notifications/chat/messages` отдаёт историю любого канала без токена (при том что `DELETE` на том же роутере — `require_permission("chat:delete")`); Данные эти чтения не портят, поэтому не HIGH. `GET /attributes/{id}/perks` из списка **выделен в отдельную запись ниже** — он не просто читает, а пишет в БД, и это баг независимо от продуктового решения о публичности чтений.
**Статус:** остаётся открытым после FEAT-169 — сознательно. Нужно **продуктовое** решение, что должно остаться публичным: часть страниц открыта гостям, и «закрыть всё» здесь сломает гостевой фронтенд.
**Возможное решение:** одним заходом повесить `get_current_user_via_http` на чтения, которые не нужны публично, и разобраться, какие из них реально используются гостевым фронтендом (часть страниц открыта без входа — проверить перед правкой).
**Продуктовое решение получено (FEAT-171, 2026-09-19):** правила сформулированы пользователем — персонаж публичен (анкета, уровень, титулы, посты, надетая экипировка с названием и описанием предмета), а цифры приватны (характеристики, инвентарь, пояс, опыт, деньги, перки, навыки). Полная карта чтений по всем сервисам — в `features/FEAT-171-public-profile-and-private-data.md` §2.2, матрица полей — §2.3. Запись закрывается вместе с FEAT-171.
**Уточнено (Codebase Analyst, FEAT-171):** список в строке «Файлы» неполон. Ещё анонимно отдаются: `character-attributes-service/app/main.py:1340` (`GET /attributes/{id}/cumulative_stats` — в т.ч. `total_gold_earned`/`total_gold_spent`), `skills-service/app/main.py:373` (`GET /skills/characters/{id}/skills` — уровни навыков и выбранные перки), `character-service/app/main.py:2211` (`short_info`), `:3813` (`/logs`), `:3841` (`/post-history` с `xp_earned`), `inventory-service/app/main.py:273` и `:244` (полный шаблон предмета). Актуальная строка равнения экипировки — `inventory/app/main.py:773`, а не `:766`.

### ~~Уязвимость: `GET /inventory/{id}/equipment` анонимно отдаёт быстрые слоты — обход гейта FEAT-169~~ DONE (FEAT-171, задача #8)
**Сервис:** inventory-service
**Файлы:** `services/inventory-service/app/main.py:773` (`get_equipment_slots`), `app/crud.py:429-430` (`get_equipment_slots` фильтрует только по `character_id`), `app/crud.py:482-486` (`fast_slot_1..4` — такие же `slot_type` в той же таблице `equipment_slots`)
**Обнаружено:** FEAT-171 (Codebase Analyst, 2026-09-19)
**Приоритет:** MEDIUM
**Описание:** FEAT-169 закрыл `GET /inventory/characters/{id}/fast_slots` (JWT + проверка владения), но быстрые слоты физически лежат в той же таблице, что и обычная экипировка, и соседний маршрут `GET /inventory/{id}/equipment` отдаёт **все** строки персонажа без какой-либо авторизации — включая `fast_slot_1..4` с полным шаблоном предмета (`consumable_action`, `coating_*`, `effects[]`, `damage_entries[]`), заточкой, вставленными камнями, прочностью и вычисленным `effective_damage`. То есть гейт пояса обходится одним анонимным запросом к другому URL, и разведка перед боем работает ровно как до FEAT-169.
**Исправлено (FEAT-171, задача #8):** дыра закрыта с двух сторон. `GET /inventory/{id}/equipment` получил `get_optional_user` + `visibility.require_private_access` — чужому и гостю 403, владельцу/админу/НПС прежнее тело вместе с рядами `fast_slot_*`. Для витрины добавлен отдельный маршрут `GET /inventory/{id}/equipment/public` (`crud.get_public_equipment_slots`), где пояс отсекается **в самом запросе** (`slot_type NOT LIKE 'fast_slot_%'`), а не пост-фильтром, и слот несёт ровно `{slot_type, item: PublicItemCard|null}` — без `effective_damage`, заточки, вставок, прочности и любых `*_modifier`. Межсервисные вызывающие ходят на двойник `GET /inventory/internal/characters/{id}/equipment` (Pass A, задача #5).

### ~~Утечка: золото персонажа отдаётся анонимно через профиль пользователя~~ DONE (FEAT-171, задачи #6 и #9)
**Сервисы:** user-service, character-service
**Файлы:** `services/user-service/schemas.py:66` (`CharacterShort.currency_balance`), `services/user-service/main.py:1554` (`GET /users/{user_id}/profile` — `get_optional_user`, то есть работает и без токена), `main.py:116` (`_fetch_character_short`), `services/character-service/app/main.py:2241` (`short_info` отдаёт `currency_balance`), `:2023` (`full_profile` отдаёт `currency_balance`)
**Обнаружено:** FEAT-171 (Codebase Analyst, 2026-09-19)
**Приоритет:** MEDIUM
**Описание:** `GET /characters/{id}/short_info` кладёт `currency_balance` в ответ, а user-service переносит его в `CharacterShort` и отдаёт в `GET /users/{user_id}/profile` — маршрут с *опциональной* авторизацией, то есть баланс золота любого игрока виден анонимно на странице чужого профиля. Третий путь утечки — `GET /characters/{id}/full_profile` (тоже без авторизации). Алмазы (`users.diamonds`) не текут: они есть только в `GET /users/me` (JWT) и во внутреннем маршруте.
**Возможное решение:** закрывается в рамках FEAT-171. Единственный легитимный потребитель `currency_balance` — собственный `/users/me`; на ветке «не владелец» поле убрать, из `short_info` убрать вовсе или перенести во внутренний близнец.
**Исправлено (FEAT-171, задачи #6 и #9):** закрыты все три пути. `GET /characters/{id}/short_info` больше не отдаёт `currency_balance` вообще — баланс живёт только во внутреннем двойнике `GET /characters/internal/{id}/short_info`, откуда его берут `/users/me` и `/users/{id}/profile`. `GET /characters/{id}/full_profile` стал optional-auth: чужому уходит `PublicProfileResponse` (id, name, level, титул, аватар), без денег, `stat_points`, `level_progress` и `attributes`. `GET /users/{id}/profile` отдаёт `character` без ключа `currency_balance`, если смотрит не владелец профиля и не админ/модератор (`schemas.CharacterShortPublic` / `UserProfileStrangerResponse`). Приватные поля именно ОТСУТСТВУЮТ в JSON, а не равны null.

### Баг: `GET /attributes/{id}/perks` пишет в БД на чтение и транзитивно дёргает два сервиса — анонимно
**Сервис:** character-attributes-service
**Файлы:** `services/character-attributes-service/app/main.py:332` (обработчик), `:339-345` (самолечение — синхронный вызов `reconcile_perks` прямо внутри GET)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19); выделено в отдельную запись Reviewer'ом FEAT-169 по §3.10.2 — раньше было пунктом внутри записи про анонимные чтения выше.
**Приоритет:** MEDIUM
**Описание:** обработчик объявлен как чтение, но на каждый вызов запускает `reconcile_perks` «на всякий случай» — то есть **GET пишет в БД**. Это плохо само по себе (нарушение семантики метода: любой прокси, префетч браузера или краулер меняет данные), но здесь хуже: оценка перков тянет весь `/full_profile` (см. отдельную запись выше) и транзитивно ходит в character-service и inventory-service. Маршрут при этом **не требует авторизации** и проксируется gateway'ем, так что один анонимный GET в цикле превращается в усилитель нагрузки на три сервиса и поток записей в БД.
**Почему это отдельная запись, а не часть долга про анонимные чтения:** там открыт **продуктовый** вопрос (какие чтения должны остаться публичными для гостей), и пока он не решён, вся запись стоит. Здесь вопроса нет: запись на GET — баг при любом ответе на продуктовый вопрос. Чинится независимо и раньше.
**Возможное решение:** убрать самолечение из GET — перенести `reconcile_perks` на события, которые реально меняют перки (уровень, смена подкласса, изменение снаряжения; все три уже дёргают `/attributes/internal/{id}/reconcile-perks`, закрытый в FEAT-169), а чтение оставить чтением. Если самолечение всё же нужно как страховка — делать его фоновой задачей с дедупликацией, а не синхронно на каждый запрос.

### ~~Долг: autobattle-service ходит в `/battles/internal/*` без токена и не имеет `INTERNAL_SERVICE_TOKEN`~~ DONE (FEAT-169, задачи #1/#13)
**Сервисы:** autobattle-service, battle-service
**Файлы:** `services/autobattle-service/app/clients.py:15` (`GET /battles/internal/{id}/state`), `:23` (`POST /battles/internal/{id}/action`); `docker-compose.yml` / `docker-compose.prod.yml` (переменной у autobattle нет ни там, ни там)
**Обнаружено:** FEAT-169 (Codebase Analyst, 2026-09-19).
**Приоритет:** MEDIUM (блокер для будущей работы, не дыра сама по себе)
**Описание:** оба маршрута battle-service (`app/main.py:1373`, `:1428`) держатся только на nginx `return 403`. Когда до них дойдёт общий сweep по internal-маршрутам, autobattle-service **молча перестанет ходить**: у него нет ни хелпера заголовка, ни переменной окружения. Это тот же блокер, что в FEAT-162 находили у inventory-service и dungeon-service.
**Возможное решение:** добавить `INTERNAL_SERVICE_TOKEN` autobattle-service в оба compose-файла и хелпер в `clients.py` **до** того, как на `/battles/internal/*` повесят проверку.
**Исправлено (FEAT-169), на упреждение:** `INTERNAL_SERVICE_TOKEN` добавлен autobattle-service в **оба** compose-файла (в prod — строгая форма `:?`), в `app/clients.py` появился `internal_token_headers()`, и оба вызова (`get_battle_state`, `post_battle_action`) его шлют. Сегодня заголовок инертен — `/battles/internal/*` ещё не проверяет ничего, — но когда до этих маршрутов дойдёт общий свип, автобой не умрёт молча. Это самый дешёвый способ снять блокер: слать заголовок в ручку, которая его пока не смотрит, безвредно.
**⚠️ Но блокер снят НЕ полностью:** у `GET /battles/internal/{id}/state` есть второй вызывающий без заголовка — **dungeon-service** (`app/http_clients.py:377`), он опрашивает состояние боя в подземелье. Autobattle застрахован, dungeon — нет. Перед тем как гейтить `/battles/internal/*`, надо обновить и его; подробности — в записи про оставшиеся internal-префиксы ниже.

### ~~Баг: ZSET `battle:deadlines` никто не читает — таймаут хода не срабатывает сам по себе~~ DONE (FEAT-163)
~~**Сервис:** battle-service~~
~~**Обнаружено:** FEAT-161 (Reviewer, 2026-09-14). Предсуществующее, фичей не внесено.~~
**Исправлено в FEAT-163:** у множества появился читатель — фоновый свипер в battle-service (`main.py:5379` `_deadline_sweeper_loop`, стартует из `@app.on_event("startup")` на `main.py:5400`). За тик он делает `ZRANGEBYSCORE battle:deadlines -inf <now> LIMIT 0 50` (`_sweep_due_deadlines`, `main.py:5225`) и засчитывает просрочившему выбывание, поддерживает TTL состояния замороженных боёв (`main.py:5285`) и раз в час сверяется с MySQL по брошенным боям (`main.py:5310`). Течь множества тоже закрыта: при передаче хода запись предыдущего актора теперь снимается (`main.py:2940`), а принудительное завершение боя с истекшим Redis-состоянием перечисляет участников из MySQL и чистит все записи (`_force_finish_battle`, `main.py:3965`). `TURN_TIMEOUT_HOURS` и `BATTLE_STATE_TTL_HOURS` вынесены в оба compose-файла. Подробности — `docs/services/battle-service.md`, раздел «FEAT-163».

### Баг: `settings.EQUIPMENT_SERVICE_URL` не существует, падение маскируется тестом
**Сервис:** character-service
**Файлы:** `app/crud.py:224` (`send_equipment_slots_request`), `app/config.py:9-13`, `app/tests/test_http_helpers.py:32-35`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** `crud.py:224` обращается к `settings.EQUIPMENT_SERVICE_URL`, но `config.py` эту настройку не объявляет. Pydantic v1 `BaseSettings` запрещает лишние атрибуты, поэтому вызов падает с `AttributeError`, если переменную не подставит недокументированный env. Тест `test_http_helpers.py` навешивает атрибут через `object.__setattr__` на импорте — набор тестов зелёный, а прод-путь сломан. Вызов лежит **на пути одобрения заявки** на персонажа.
**Исправление:** объявить настройку в `config.py` и в `docker-compose.yml`, убрать подмену из теста.

### Баг: таймер кулдауна перемещения никогда не отображается — `/users/me` не отдаёт `travel_cooldown_until`
**Сервис:** user-service (+ frontend consumer)
**Файлы:**
- `services/user-service/schemas.py` (класс `CharacterShort`, ~строка 66) — поле `travel_cooldown_until` отсутствует в схеме
- `services/user-service/main.py:154` — значение собирается в dict, но затем срезается response_model
- `services/frontend/app-chaldea/src/components/pages/LocationPage/LocationPage.tsx:59-90` — UI-таймер читает `character.travel_cooldown_until`, который никогда не приходит
**Описание:** `MeResponse.character` типизирован как `CharacterShort`, в котором нет поля `travel_cooldown_until`. Pydantic отфильтровывает поле из ответа `/users/me`, хотя main.py его подставляет (и frontend-тип `userSlice.ts` его ожидает). В результате блок «Перемещение будет доступно через N мин M сек» на странице локации никогда не показывается, кулдаун виден только как ошибка при попытке перемещения. Баг существовал до FEAT-152 (обнаружен Reviewer при live-проверке FEAT-152, 2026-07-17). Фикс: добавить `travel_cooldown_until: Optional[datetime/str] = None` в `CharacterShort`.
**Приоритет:** HIGH (нерабочая пользовательская функция)
### Долг: инкремент очков активности блокирует горячий путь отправки сообщения в чат
**Сервис:** notification-service
**Файл:** `services/notification-service/app/chat_routes.py` (`send_message`, шаг 9)
**Описание:** пользовательский запрос на отправку сообщения синхронно ждёт до 3 секунд (`timeout=3`) на не-критичном fire-and-forget вызове `POST {AUTH_SERVICE_URL}/users/internal/{id}/activity/increment`. Вызов best-effort (ошибка логируется как WARNING и не ломает отправку), но он всё равно стоит в горячем пути.
**Что сделать:** вынести инкремент активности в `BackgroundTasks`.
**Приоритет:** MEDIUM

**~~Хрупкость теста: rate limiting зависел от скорости отказа внешнего вызова~~ — DONE (FEAT-169 #17, 2026-09-20).** `TestRateLimiting` падал (`assert 201 == 429`) там, где хост `user-service` резолвился медленно: незамоканный `requests.post` занимал ~4 с на отправку и выносил тест за 2-секундное окно лимита. Исправлено autouse-фикстурой `mock_activity_increment` в `services/notification-service/app/tests/conftest.py` — теперь ни один чат-тест не ходит в сеть. Проверено: без обходного `AUTH_SERVICE_URL=http://127.0.0.1:1` полный `test_chat.py` проходит за 1.14 с (раньше — секунды на каждую отправку), два подряд прогона всей сюиты зелёные.

### Долг: list_characters держит сессию БД через N последовательных HTTP-вызовов
**Сервис:** character-service
**Файл:** `services/character-service/app/main.py` (`list_characters`, ~строка 1646)
**Описание:** Эндпоинт делает по одному синхронному `httpx.get` к user-service на каждого уникального `user_id` в выдаче (до 5 с каждый), не закрывая сессию БД, и продолжает пользоваться `db` после. Это тот же паттерн, что вызвал prod-инцидент 2026-09-04 в `get_character_profile`, но здесь эндпоинт объявлен обычным `def` (то есть исполняется в threadpool и не блокирует event loop) и доступен только админам, поэтому риск ниже.
**Что сделать:** батчить запрос имён одним вызовом к user-service либо закрывать сессию до HTTP-фазы. Отдельной задачей — в рамках инцидента не трогалось, чтобы не раздувать дифф.

### Долг: claim_reward держит сессию БД через все HTTP-вызовы выдачи награды
**Сервис:** battle-pass-service
**Файл:** `services/battle-pass-service/app/crud.py` (`claim_reward`, вызов `deliver_reward`)
**Описание:** К моменту выдачи награды в сессии уже прошли несколько SELECT (сезон, уровень, прогресс, награда), то есть транзакция открыта. `deliver_reward` из неё делает от одного до трёх HTTP-вызовов в character-service / inventory-service / user-service (таймаут 10 с каждый), и только потом пишется строка `bp_user_rewards`. Тот же паттерн, что вызвал прод-инцидент 2026-09-04 у character-service; здесь пул отдельный и нагрузка ниже, поэтому приоритет не критичный. Найдено в FEAT-168 (обнаружено при правке #6, существовало до неё).
**Что сделать:** вынести выдачу за пределы транзакции, материализовав нужные поля награды до сетевой фазы. **Нельзя чинить откатом сессии** (`rollback` ради возврата соединения в пул): в async-сессии он протухает загруженные ORM-объекты, и следующее же обращение к их полям падает с `MissingGreenlet` — ровно так сломался первый заход в review #2 FEAT-168.
**Приоритет:** MEDIUM

### Долг: ~93 эндпоинта character-service объявлены `async def`, но ходят в БД синхронно
**Сервис:** character-service
**Файл:** `services/character-service/app/main.py`
**Описание:** Сервис использует синхронный SQLAlchemy, но большинство эндпоинтов — `async def` с `db: Session = Depends(get_db)`. Такие обработчики выполняются прямо в event loop, и каждый синхронный запрос к БД блокирует весь цикл вместо того, чтобы уйти в threadpool. Именно поэтому во время инцидента 2026-09-04 перестал отвечать даже `/openapi.json`, не обращающийся к БД.
**Что сделать:** привести обработчики без `await` к обычному `def` (FastAPI сам уведёт их в threadpool). Менять пачками с прогоном тестов; правка механическая, но затрагивает почти весь файл.

### ~~Баг: locations-service миграция 004 падает на свежей БД (отсутствует таблица `permissions`)~~ DONE (2026-04-08)
~~**Сервис:** locations-service~~
~~**Файлы:** `services/locations-service/app/alembic/versions/004_game_time_config.py`~~
**Исправлено:** В `upgrade()` добавлен defensive guard — блок `INSERT INTO permissions / role_permissions` выполняется только если `inspector.get_table_names()` содержит `permissions`, `roles` и `role_permissions`. Схема (`game_time_config`) создаётся безусловно. `INSERT` заменён на `INSERT IGNORE` для идемпотентности. На prod no-op (таблицы существуют), фикс улучшает только dev/CI/disaster-recovery bootstrap. Проверено: `docker compose up -d locations-service` — миграции проходят 003 -> 028, uvicorn стартует, `curl http://localhost/characters/races` = 200 `[]`.

### Баг: маркеры на карте мира съезжают при нестандартной ширине окна DONE
**Сервис:** frontend
**Файлы:**
- `services/frontend/app-chaldea/src/components/WorldPage/InteractiveMap/InteractiveMap.tsx`
- `services/frontend/app-chaldea/src/components/AdminLocationsPage/FloatingRouteEditor.tsx`
**Описание:** Контейнер карты мира имел `min-h-[300px] md:min-h-[500px]` и `w-full`, то есть его соотношение сторон зависело от ширины окна. Внутри лежал `<img class="w-full h-full object-cover">`, который кропает картинку под контейнер. Все маркеры (clickable zones, локации, плавающие структуры, стрелки) позиционируются в `% left/top` относительно контейнера — поэтому при изменении aspect ratio контейнера они «уезжали» относительно фич карты. Стало особенно заметно при тестировании плавающих структур (FEAT-123).
**Исправление:** Контейнер теперь блокирует aspect ratio под натуральные размеры загруженной картинки (`onLoad` -> `setAspectRatio(`${naturalWidth} / ${naturalHeight}`)`), `min-h-*` убран. `object-cover` остаётся, но теперь идентичен `object-contain`, потому что контейнер совпадает с картинкой по пропорциям. Все существующие маркеры с `% left/top` автоматически выравниваются на любых ширинах окна (от 360px до 1920px+). Аналогичная правка применена к редактору маршрутов, чтобы клики `getBoundingClientRect` тоже маппились в правильные координаты картинки.



### ~~3. Баг: бой не завершается при HP <= 0~~ DONE (FEAT-059, Phase 1)
~~**Сервис:** battle-service~~
~~**Исправлено в FEAT-059:** Добавлена проверка HP<=0 после применения урона. При обнаружении — battle.status='finished' в MySQL, Redis state expire 5 мин, winner_team в ActionResponse. Повторные action на finished battle возвращают 400.~~

### ~~4. Баг: кулдаун навыков не обновляется в dict~~ DONE (FEAT-059, Phase 1)
~~**Сервис:** battle-service~~
~~**Исправлено в FEAT-059:** `remaining -= 1` заменено на `new_val = remaining - 1` с записью `cd_map[rank_id] = new_val`.~~

### ~~5. Баг: дублирование enemy_effects в бою~~ DONE (FEAT-059, Phase 1)
~~**Сервис:** battle-service~~
~~**Исправлено в FEAT-059:** Удалён дублирующий блок apply_new_effects для enemy в секции ATTACK.~~

### ~~6. Memory leak в autobattle-service~~ Частично исправлен (FEAT-071)
~~**Сервис:** autobattle-service~~
~~**Описание:** `LAST_STATS` dict растёт бесконечно — записи никогда не удаляются после завершения боя.~~
**Частично исправлено:** `_cleanup_battle()` добавлена, но cleanup LAST_STATS не работает корректно из-за бага #22 (несовпадение ключей).

### ~~Баг: DoT-эффекты и контроли не работают в боёвке~~ DONE (FEAT-143)
**Проверено Codebase Analyst 2026-09-18 (FEAT-168) по коду на f50284f — запись устарела, исправлено в FEAT-143:**
- периодический урон: `buffs.py:132 tick_periodic_effects()` (+ `_is_periodic_damage` :86), вызывается в `main.py:2906` ДО `decrement_durations` (`main.py:2920`), тикает по владельцу эффекта;
- сложные эффекты-модификаторы раскрываются в движковые каналы: `buffs.py:216 _expand_complex_effect()` (ArmorBreak/Freeze/Electrify/Daze/Wet/Holy/Curse), агрегация — `buffs.py:238`;
- контроли: `buffs.py:94 evaluate_control()` (Stun, Poison:paralysis, Knockdown/Windburn по типу навыка), вызывается в `main.py:2297`, обнуляет навыки и пишет события `control_skip` / `control_block`;
- фронтенд знает тот же словарь: `BattlePage/battleEffects.ts:27-29`, предупреждение игроку — `BattlePage.tsx:751-766`.
Оставлено ниже как исторический контекст.

~~**Сервис:** battle-service~~
~~**Файлы:**~~
- ~~`services/battle-service/app/buffs.py` (строки 5-35 `_normalize_effect`, 38-61 `apply_new_effects`, 64-75 `decrement_durations`)~~
- ~~`services/battle-service/app/main.py:1068`~~
**Описание (устарело):** Все 14 сложных эффектов из `COMPLEX_EFFECTS` (Bleeding, Burn, Poison, ArmorBreak, Stun, Knockdown, Daze, MagicImpact, Freeze, Wet, Electrify, Windburn, Holy, Curse) молча игнорируются боевым движком. `_normalize_effect` распознаёт только префиксы `Buff:` / `Resist:` и StatModifier — всё остальное проваливается в else-ветку и превращается в произвольный атрибут (`bleeding`, `burn`, ...). Эти атрибуты не входят в `inst_attrs = {hp,mana,energy,stamina}`, поэтому `apply_new_effects` не применяет мгновенный урон. На последующих ходах единственный per-turn вызов — `decrement_durations()` — только уменьшает `duration`, но никогда не читает `magnitude` и не вычитает HP. DoT-эффекты сохраняются в state, тикают по длительности, но не наносят урона. Аналогично сломан контроль: `next_actor` в `main.py` не консультируется с `active_effects` для пропуска хода оглушённых целей.
**Impact:** DoT-навыки (кровотечение, ожог, яд) бесполезны в бою. Контролей фактически нет. Замечено пользователем во время тестирования FEAT-125, но баг существовал и до FEAT-125 — это не регресс, а латентный баг боевого движка.
**Решение:** Добавить функцию `tick_dot_effects(state)` в `buffs.py`, вызвать её перед `decrement_durations()` в `main.py:1068`. Контроли — отдельная задача (модификация `next_actor` с чтением `active_effects` для пропуска хода при Stun/Freeze/Knockdown).

### 22. Баг: несовпадение ключей LAST_STATS и HISTORY в autobattle-service
**Сервис:** autobattle-service
**Файл:** `services/autobattle-service/app/main.py`
**Описание:** `build_features()` (строка 189, 227) использует ключ `(turn_number, pid)` для LAST_STATS и HISTORY, но `handle_turn()` (строка 300) записывает в HISTORY с ключом `(bid, pid)`. `_cleanup_battle()` (строки 254-257) ищет записи по `k[0] == bid`, но LAST_STATS хранит `(turn_number, pid)` — очистка не сработает если turn_number != bid. HISTORY имеет смешанные ключи.
**Решение:** Привести все ключи к единому формату `(bid, pid)` в build_features и handle_turn.

### ~~7. Баг: shield нельзя экипировать через API~~ DONE (FEAT-041)
~~**Сервис:** inventory-service~~
~~**Исправлено в FEAT-041:** добавлен `'shield'` во все ENUM-определения (models, schemas, crud) + Alembic-миграция + data backfill для существующих персонажей.~~

### ~~20. GIF-анимация теряется при загрузке аватарки/фона профиля~~ DONE (FEAT-044)
~~**Сервис:** photo-service~~
~~**Исправлено в FEAT-044:** `convert_to_webp` теперь определяет анимированные GIF (`image.format == 'GIF'` + `is_animated`) и сохраняет их как GIF с `save_all=True`, сохраняя все кадры и анимацию. Статические изображения по-прежнему конвертируются в WebP. S3 получает корректный `ContentType` (`image/gif` или `image/webp`).~~

## MEDIUM

### Обмен между игроками теряет заточку, камни и прочность предмета
- **Приоритет:** MEDIUM · **Сервис:** inventory-service · **Файл:** `services/inventory-service/app/crud.py` (`execute_trade`, `_remove_items_from_inventory`, `_add_items_to_inventory`) · **Найдено:** FEAT-272 (2026-12-31)
- Обмен переносит предметы по `item_id`: у отправителя удаляются строки, у получателя создаются новые «чистые». Заточка (`enhancement_*`), вставленные камни и износ (`current_durability`) пропадают; предмет получателю приходит как новый (износ — даже лучше, чем был).
- FEAT-272 закрыл только часть с опознанием: неопознанное снаряжение в обмене не участвует (иначе приходило бы опознанным).
- **Что сделать:** передавать конкретные строки (`inventory_item_id`, как аукцион — со снимком улучшений), а не `item_id`.

### Два одновременных поста одного персонажа: проигравший получает 500 (взаимная блокировка счётчика постов)
- **Приоритет:** LOW · **Сервис:** locations-service · **Файл:** `services/locations-service/app/post_skills.py` (`bump_post_counter`, `lock_post_counter`) · **Найдено:** QA FEAT-257 (2026-12-21), было и раньше
- Обе транзакции делают `INSERT IGNORE INTO character_post_counters` (общая блокировка существующей строки), затем `UPDATE` / `FOR UPDATE` той же строки → MySQL 1213, запрос падает с 500. На локальном MySQL воспроизводится в 20 из 20 искусственно совмещённых пар обычных постов; с решением квеста — вместо 409 «Выбор уже сделан».
- Данные не портятся: пост, решение, письмо и мана проигравшего откатываются целиком.
- **Что сделать:** сначала брать строку на запись (`UPDATE` / `SELECT … FOR UPDATE`), а `INSERT IGNORE` — только если строки нет; либо превращать 1213 в 409 «Попробуйте ещё раз».

### Задание жителя можно взять без разговора и не находясь рядом
- **Приоритет:** MEDIUM · **Сервис:** locations-service · **Файл:** `services/locations-service/app/main.py` (`accept_quest`, `_require_source_take`) · **Найдено:** анализ FEAT-257 (2026-12-21)
- `POST /locations/quests/{id}/accept` для задания с источником `npc` не проверяет ни открытый гейт «Диалог с НПС», ни то, что персонаж стоит на локации жителя: прямым запросом задание берётся из любого места. У досок такая проверка есть (`_require_board_gate`).
- FEAT-257 закроет это лишь частично: у жителя с ИИ можно будет взять только предложенное в ответе задание, но местонахождение по-прежнему не проверяется; у жителей без ИИ всё остаётся как есть.
- **Что сделать:** в ветке `npc` проверять гейт и локацию жителя (по образцу `_require_npc_gate`), не сломав взятие заданий заключёнными внутри тюрьмы (FEAT-248) и предложения ГМ.

### Баг: `/autobattle/register` с `battle_id = 0` пропускает проверку владельца — можно включить автобой чужому участнику
- **Сервис:** autobattle-service
- **Файлы:** `services/autobattle-service/app/main.py` (`POST /register`), `RegisterPayload.battle_id = 0`
- **Описание:** при `battle_id = 0` и pid, которого ещё нет в `PID_BATTLE` (у участника не было `your_turn` — например, он ходит не первым), проверки владельца и запрета нет: pid попадает в `ALLOWED`, и автобой сыграет за чужого персонажа, когда наступит его ход. Ответы `/register` / `/unregister` к тому же отдают весь список `ALLOWED` (pid всех участников на автобое). Для охранников каравана (FEAT-212) ход автобоя теперь отсекается в `handle_turn` по флагу `autobattle_forbidden` (найдено и закрыто на ревью FEAT-212, проверено вживую), но для обычных игроков дыра остаётся. Фронтенд всегда шлёт `battle_id`.
- **Возможное решение:** требовать `battle_id > 0` (или известный `PID_BATTLE`) в публичном `/register` → иначе 400; в `handle_turn` перепроверять владельца, если `OWNER[pid]` задан; не отдавать `allowed` чужим.
- **Обнаружено:** ревью FEAT-212 (2026-11-12).

### ~~Тесты: `test_econ_dungeon*.py` в dungeon-service падают на подготовке со второго теста — таблица `factions` не удаляется~~ DONE (FEAT-207, 2026-11-06)
**Сервис:** dungeon-service (только тесты)
**Исправлено:** `factions` добавлена в `_ECON_TABLES` фикстуры `econ` в `app/tests/test_econ_dungeon.py` (её же импортирует `test_econ_dungeon_flows.py`) — teardown теперь удаляет таблицу, весь набор dungeon-service зелёный.

### ~~Баг: подтипы яда «Снижение характеристик» и «Снижение защит» в бою ничего не делают~~ DONE (2026-11-05)
**Сервисы:** battle-service, autobattle-service, frontend (редактор навыков)
**Было:** яд с этими подтипами накладывался, но `aggregate_modifiers` клал силу в ключи `stat_reduction` / `defense_reduction`, которые формулы не читают.
**Исправлено:** `buffs._expand_poison_subtype` — «Снижение характеристик» работает как «Проклятие» (−сила, ловкость, интеллект, живучесть на величину яда, с производными), «Снижение защит» — как «Обледенение» (−все сопротивления на величину яда, %). Знак силы не важен. Оба подтипа снимаются очищением «ослабление характеристик» (stat_down); зеркало в `autobattle-service/app/strategy.py`. Тесты: `test_dodge_and_freshness.py::TestComplexModifiers`, `test_strategy_items.py`.

### ~~Баг: прокачка статов принимает отрицательные значения — очки можно перекладывать между статами~~ DONE (FEAT-201, 2026-11-04: `Field(0, ge=0)` на всех полях, тест `test_upgrade_negative_points.py`)
**Сервис:** character-attributes-service
**Файлы:** `services/character-attributes-service/app/schemas.py` (`StatsUpgradeRequest`), `app/main.py` (`upgrade_attributes`)
**Описание (было):** у полей `StatsUpgradeRequest` (strength … luck) не было `ge=0`, а эндпоинт проверяет только `total_needed == 0` и `available < total_needed`. Тело `{"strength": -20, "agility": 21}` списывало 1 очко и переносило 20 очков из силы в ловкость (бесплатный респек; можно было уйти и в отрицательные значения стата). Найдено в FEAT-201.
**Исправлено (FEAT-201):** теперь у ВСЕХ одиннадцати полей запроса (strength, agility, intelligence, endurance, health, energy, mana, stamina, charisma, luck, stealth) стоит `Field(0, ge=0)` — отрицательное значение любого поля даёт 422. Тест: `app/tests/test_upgrade_negative_points.py`.



### ~~Баг: «Нападение» на воскрешённого NPC с нулевым здоровьем создаёт бой, который нельзя закончить~~ — DONE (FEAT-200)
**Исправлено:** воскрешение (internal `npc-status` → `alive` и админское `npc_status: dead → alive`) поднимает
здоровье/ресурсы до максимума; battle-service отказывает (409) в бою с NPC, у которого `current_health <= 0`.
**Сервис:** character-service (`update_npc_status`, `status='alive'`) + battle-service (`create_battle_endpoint`)
Админ (или internal `npc-status`) возвращает убитому NPC статус `alive`, но `character_attributes.current_health`
остаётся 0. «Нападение» на такого NPC создаёт бой, где цель уже повержена: любое действие игрока отвечает
400 «Цель уже повержена» / «Нет живых целей», а 3D-экран сразу показывает «Вы выиграли» — бой висит до
таймаута хода или принудительного завершения. Найдено на ревью FEAT-198 (торговец «Петя», #33, локально).
Стражей это не касается: FEAT-198 лечит их при выходе из нокаута и перед боем.
**Решение:** при `status='alive'` восстанавливать здоровье (current = max), и/или отказывать в бою с NPC при
`current_health <= 0`.

### ~~Баг: карточка персонажа в админке по прямой ссылке — «Персонаж не найден»~~ DONE (FEAT-200, 2026-11-04)
**Сервис:** frontend (`Admin/CharactersPage/AdminCharacterDetailPage.tsx`, ~L52)
Страница ищет персонажа в первой странице списка (`fetchAdminCharacters()`, page 1, 20 шт.), а не по id —
открыть `/admin/characters/763` напрямую (или обновить вкладку) нельзя, только из поиска в списке.
**Решение:** загрузить персонажа по id отдельным запросом. Найдено на ревью FEAT-198 (LOW по влиянию).
Исправлено: `fetchAdminCharacterById` (`api/adminCharacters.ts`) — имя через `GET /characters/{id}/short_info`, затем точный id в `GET /characters/admin/list?q=имя` (с перебором страниц). Ошибка загрузки показывается на странице.

### ~~Баг: NPC без роли (`npc_role IS NULL`) невозможно убить через «Нападение»~~ DONE (FEAT-197, 2026-11-03)
~~`update_npc_status` фильтровал `npc_role != 'mob'` (NULL отсекался) → 404.~~ Исправлено: `or_(npc_role IS NULL, npc_role != 'mob')`; тест `test_reputation_npc_kill.py::test_null_role_npc_can_be_killed_through_the_endpoint`.
Админ-список NPC (`GET /characters/admin/npcs`) исправлен так же (поиск НПС в редакторе квестов).
~~**Остаток (LOW):** тот же фильтр `npc_role != 'mob'` в `/npcs/by_location` — NPC с пустой ролью не видны в локации.~~ DONE (FEAT-198, 2026-11-04): `GET /characters/npcs/by_location` фильтрует `npc_role IS NULL OR npc_role != 'mob'` (и заодно скрывает оглушённых NPC).

### ~~Продажа НПС: предмет снимается до зачисления золота (FEAT-181, остаточный риск)~~ DONE (FEAT-183 B4, 2026-10-29)
**Сервис:** locations-service (`app/main.py`, `sell_to_npc`)
**Исправлено:** у живого торговца касса проверяется **до** снятия предмета (409 «У меня сейчас нет на это денег»,
inventory не вызывается); любой сбой зачисления после снятия (в т.ч. `InsufficientFunds` от одновременной траты
кассы) откатывает транзакцию и возвращает предмет внутренней выдачей. Остаток риска — в LOW «Лавка НПС: остаточные
риски игровых потоков (FEAT-183 B4)». Попутно закрыта гонка остатка (перепродажа последней штуки, анализ FEAT-183
2.9 п.1): остаток снимается условно в транзакции оплаты до неё.

### ~~Долг: хвосты ревью «Данжей 2.0» — бэкенд~~ DONE (FEAT-176, 2026-10-25)
**Сервис:** dungeon-service (`gameplay.py`)
**Исправлено:** состояние боя забега (`battle_mob_ids`, `pending_target_room_id`, `pending_corridor_id`) хранится
в `dungeon_sessions` (миграция 009), Redis восстанавливается из БД; передача лидерства пишется в транзакцию действия,
Redis и `leader_changed` — только после коммита (`after_commit`); урон ловушки в коридоре возвращается, если бой
в комнате не стартовал; проигранный бой — вайп, даже если кто-то отсиделся живым; остаток лута снимается со склада
до выдачи (при ошибке выдачи возвращается); у неизведанного выхода размер комнаты скрыт (кроме статичных данжей).
Тесты: `tests/test_review_tails.py`.

### Долг: хвосты ревью «Данжей 2.0» — фронтенд (почти закрыт, FEAT-176, 2026-10-25)
**Сервис:** frontend (`DungeonPage/*`, `DungeonBoard3D/*`), dungeon-service (`main.py` WS)
**Обнаружено:** FEAT-175, финальное ревью (2026-10-24).
**Закрыто в FEAT-176:** устаревший `fetchSessionState` больше не перетирает ход (requestId + время хода, после хода
состояние перечитывается); WS закрывается с 4001/4003 после `accept()` (проверено через nginx), кнопка
«Переподключиться»; курсор-рука снимается крышкой комнаты; панели монтируются на одной вёрстке (один запрос
торговца); плашка «Перейти к бою» уходит, когда бой закончился или прерван; ошибки фонового обновления — всплывашка;
`ActivityLockBanner` скрыт на странице боя; 2D-карта не даёт кликнуть неизведанный выход в `battle_pending`.
**Осталось:** 360×640 с открытой шторкой — плашки и кнопки масштаба могли перекрываться; после переноса кнопок
по высоте шторки (FEAT-176) не перепроверено на телефоне.

### Долг: мини-игры подземелий — мелочи после ревью FEAT-176 (LOW)
**Сервис:** dungeon-service (`gameplay.py`, `challenges.py`)
**Обнаружено:** финальное ревью FEAT-176 (2026-10-25).
**Описание:**
- Строка лога «Отряд идёт из … в …» и события ловушки рассылаются до коммита хода: если бой в комнате не стартовал
  и ход откатился, в логе забега остаётся строка о несостоявшемся переходе (урон и стамина при этом возвращаются).
- Игры, которые клиент симулирует сам (замок, щит, решётка, тени, созвездие), знают все параметры: бот может их
  пройти идеально. Сервер проверяет правдоподобие и реальное время, но не человеческость. Осознанный компромисс.
**Что сделать:** буферизовать строки лога до коммита; для ботов — только если станет проблемой.

### Долг: персонажи-мобы подземелий копятся в `characters`
**Сервисы:** character-service, dungeon-service
**Обнаружено:** FEAT-175 (2026-10-22).
**Описание:** каждый бой в подземелье создаёт новые строки `characters` (`is_npc=1, npc_role='mob'`) +
атрибуты + навыки. FEAT-175 удаляет после боя только `active_mobs` (моб исчезает с карты и не
возрождается), строки персонажей остаются — на них ссылаются история и логи боёв. Скрыты везде
(`npc_role != 'mob'`), но растут без ограничения.
**Что сделать:** периодическая чистка персонажей-мобов без `active_mobs`, старше N дней, с каскадом
в атрибуты/навыки/инвентарь — или переиспользовать мобов подземелья вместо спавна новых.

### Контент: в «Пещере Грехов» (dev) сломаны три комнаты
**Сервис:** dungeon-service (данные), подземелье id=1
**Обнаружено:** FEAT-175 (2026-10-22), `POST /dungeons/admin/dungeons/1/validate`.
**Описание:** телепорт (комната 5) ведёт в комнату −15; боевая комната 14 без мобов; событие 13 без
вариантов; у трёх тупиков есть исходящие коридоры. Игра теперь не падает (телепорт работает как
пустая комната, вход в боевую комнату без мобов даёт понятную ошибку), но подземелье в таком
виде не пройти через комнату 14. Контент — решение автора, данные не трогались.

### Долг: почта — подтверждение и восстановление пароля (нет почтового стека)

**Сервис:** user-service (`main.py`: `PUT /users/me/email`, нет «забыли пароль»). **Приоритет:** MEDIUM.
Отправки писем в проекте нет вообще. Поэтому смена почты (`PUT /users/me/email`) применяется
сразу, по паролю, без подтверждения нового адреса и без уведомления на старый; восстановить
забытый пароль игрок не может никак — только через администратора. Нужно: SMTP/провайдер +
секреты в env, подтверждение нового адреса токеном, письмо-уведомление на старый адрес,
сброс пароля по одноразовой ссылке (с rate limit и завершением всех сессий).

### Баг: сбой посреди создания боя оставляет «висящий» бой, участники считаются занятыми
**Сервис:** battle-service
**Файл:** `services/battle-service/app/main.py` — `create_battle_endpoint` (~831) и `build_participant_info` (~311)
**Обнаружено:** групповой бой в 3D (2026-10-16), локально
**Приоритет:** MEDIUM
**Описание:** запись боя и участники пишутся в БД до того, как собраны данные всех участников. Если для кого-то из них `build_participant_info` падает (например, у персонажа нет строки атрибутов → 500 «Не удалось получить атрибуты персонажа N»), клиент получает ошибку, но бой со статусом `in_progress` и уже вставленными участниками остаётся. Все они дальше получают «Персонаж уже в бою», пока бой не завершат вручную (`/battles/admin/{id}/force-finish`). Воспроизведено: бой 250 из 4 участников после ошибки на шестом.
**Возможное решение:** собирать `build_participant_info` для всех участников до записи боя в БД (или в одной транзакции с откатом при любой ошибке, плюс не сохранять Redis-состояние).


~~### Баг: прямой заход по адресу `/rules` даёт 404 — nginx уводит SPA-путь в locations-service~~
~~**Сервис:** api-gateway (nginx) + frontend~~
~~**Обнаружено:** FEAT-173 (Reviewer, live-проверка, 2026-09-20)~~
~~**Описание:** для проксируемого блока `location /rules/` nginx сам отвечал `301` на запрос без завершающего слеша: `GET /rules` → `301 /rules/` → locations-service → `404`. SPA-маршрут `/rules` был недостижим по закладке и работал только при навигации внутри приложения.~~
~~**Исправлено в FEAT-173:** в оба конфига (`nginx.conf`, `nginx.prod.conf`) добавлены точные совпадения `location = /rules` и `location = /rules/` с `return 301 /guide` **до** префиксного блока `/rules/`. Точное совпадение имеет приоритет над префиксом, поэтому закладка на любую форму старого адреса попадает на редирект, а API-пути (`/rules/list`, `/rules/create`, …) не затронуты. Проверено live после пересборки шлюза: `/rules` и `/rules/` → `301 /guide`, `/rules/list` → 200 с четырьмя правилами.~~
~~**Остаётся общий риск:** любой будущий SPA-маршрут, совпадающий с префиксом сервиса, наступит на те же грабли — см. запись ниже про `/characters/list`.~~

### Баг: `PUT /skills/admin/skill_perks/{id}` возвращает в ответе старые эффекты и урон перка
**Сервис:** skills-service
**Файл:** `services/skills-service/app/crud.py` (`update_perk` → `_load_perk`)
**Обнаружено:** при добавлении `secondary_magnitude` (Возгорание: снижение уклонения), 2026-10-15
**Приоритет:** MEDIUM
**Описание:** `update_perk` удаляет старые строки `effects`/`damage_entries`, добавляет новые и делает `commit`, а затем перечитывает перк через `_load_perk`. Сессия создана с `expire_on_commit=False`, поэтому перк остаётся в identity map со старыми, уже загруженными коллекциями, и `selectinload` их не перезаписывает. В БД всё сохраняется верно, но тело ответа PUT содержит эффекты/урон **до** правки. Redux-экшен `skills/updatePerk` (`skillsAdminActions.ts`) кладёт `res.data` в стор — админка может показать устаревшие строки до перезагрузки.
**Возможное решение:** в `_load_perk` добавить `.execution_options(populate_existing=True)` (или `db.expire(perk)` перед перечитыванием). Тест `tests/test_effect_secondary_magnitude.py::test_perk_effect_create_and_update` пока проверяет результат через повторный GET.

### Утечка: снапшот наблюдателя отдаёт характеристики, навыки и пояс любому игроку из той же локации
**Сервис:** battle-service
**Файлы:** `services/battle-service/app/main.py:1555` (`GET /battles/{battle_id}/spectate`), `:305` (`build_participant_info`), `:5288` (WS-push того же снапшота)
**Обнаружено:** FEAT-171 (Reviewer, review #1, 2026-09-19); подтверждено Backend Dev'ом при фиксе логов боя (задача #24, 2026-09-20)
**Приоритет:** MEDIUM
**Описание:** авторизация на `/spectate` есть, но проверяется не участие, а «у меня есть персонаж в этой локации». `build_participant_info` кладёт в снапшот `attributes`, `skills` с уровнями, `fast_slots` и `equipment_durability` **каждого** участника, поэтому любой игрок может дойти до локации и прочитать полную сборку чужого персонажа — ровно те цифры, которые FEAT-171 закрыла на профиле. То же тело уходит в WebSocket-push.
**Почему не исправлено в FEAT-171:** это **отдельный путь кода** от логов боя — свой обработчик, своя сборка тела; гейт логов (задача #24) его не затрагивает. Сузить его — продуктовое решение: надо решить, что наблюдателю вообще положено видеть (скорее всего hp/mana/stamina/energy и имена, как в `/preview`), иначе сломается режим наблюдения. Расширять этим объём фикса по ревью было бы подменой решения пользователя.
**Возможное решение:** оставить наблюдателю только рантайм-часть (hp/mana/энергия/выносливость + имя и аватар из снапшота), а `attributes`/`skills`/`fast_slots`/`equipment_durability` отдавать лишь участникам боя. Гейт логов боя (`battle_visibility.can_view_battle_logs`) сознательно повторяет правило `/spectate`, поэтому сужать их надо **вместе** — иначе панель логов у наблюдателя перестанет работать, а более богатый снапшот всё равно останется открытым.

### Долг: регистрации автобоя живут в памяти процесса и теряются на каждом деплое
**Сервис:** autobattle-service
**Файл:** `services/autobattle-service/app/main.py:119-126` (`ALLOWED`, `PID_BATTLE`, `SPEED`, `OWNER`)
**Обнаружено:** FEAT-170 (Architect §3.14, зафиксировано Backend Dev в задаче #4, 2026-09-19). Предсуществующее, фичей не внесено.
**Приоритет:** MEDIUM
**Описание:** список участников под управлением ИИ хранится в обычных словарях процесса, а не в Redis. Любой рестарт контейнера (а CI-деплой делает `down` + `up --build` по всему стеку) стирает их: моб или автоведомый персонаж в уже идущем бою просто перестаёт ходить, пока его не зарегистрируют заново. Ошибки при этом нет — бой «зависает» на чужом ходу до таймаута. Побочный эффект для проверок: «ходит ли моб после деплоя» — слабый сигнал, живую проверку автобоя надо делать на **свежесозданном** бою.
**Возможное решение:** перенести регистрации в Redis (там уже лежит состояние боя), либо восстанавливать их при старте по активным боям с участниками-НПС.

### Долг: аукцион шлёт уведомления до коммита
**Сервис:** inventory-service
**Файл:** `services/inventory-service/app/crud.py` (`place_bid`, `execute_buyout`, `cancel_listing`, `expire_stale_listings`)
**Обнаружено:** FEAT-181 B4 (Backend Dev, 2026-10-29). Предсуществующее.
**Приоритет:** LOW
**Описание:** уведомления «вас перебили / лот отменён / продан» публикуются в RabbitMQ до `db.commit()`. После FEAT-181 проводка в реестре идёт раньше уведомления, поэтому нехватка денег уже не шлёт ложное «вас перебили», но если коммит всё же упадёт (БД, дедлок), игрок получит уведомление о несостоявшемся действии.
**Возможное решение:** копить уведомления в списке и отправлять после успешного коммита.

### Долг: оценка перков тянет весь `/full_profile` ради одного поля и транзитивно дёргает inventory-service
**Сервис:** character-attributes-service
**Файл:** `services/character-attributes-service/app/perk_evaluator.py:63` (`_fetch_gold_balance`)
**Обнаружено:** FEAT-168 (Backend Dev + Reviewer, 2026-09-19). Предсуществующее, фичей не внесено.
**Приоритет:** MEDIUM
**Описание:** чтобы узнать баланс золота, вызывается блокирующий `httpx.get` на character-service `/full_profile` с таймаутом 5 с. Вызов идёт из синхронного обработчика (значит, в threadpool, цикл событий не блокируется) и fail-open, поэтому это не авария. Но ради одного поля выкачивается весь профиль, а после FEAT-168 `/full_profile` стал тяжелее: при повышении уровня он может запустить выдачу титулов и запрос множителя опыта в inventory-service, то есть оценка перков транзитивно доходит до инвентаря. В нагруженные моменты уже наблюдался `Failed to fetch gold balance … timed out`.
**Возможное решение:** лёгкий внутренний эндпоинт «только баланс золота» (или передавать баланс в вызов оценки перков), плюс таймаут поменьше.

### ~~Баг: событие `item_broken` не переводится в журнале боя~~ — DONE (FEAT-168)
**Исправлено в FEAT-168:** у `formatBattleEvent` появилась ветка `item_broken` со словарём слотов по-русски (`EQUIPMENT_SLOT_LABELS`), а общий fallback больше никогда не печатает английское имя события — он берёт название из локальной таблицы `EXTRA_EVENT_LABELS`, а в крайнем случае пишет нейтральное «совершает действие». Заодно добавлены ветки для всех новых событий FEAT-168 (`item_rejected`, `weapon_coating_applied`, `weapon_coating_expired`, `effects_removed`) и выносливость в `item_use`.

**Сервисы:** battle-service, frontend
**Файлы:** `services/battle-service/app/main.py:2849, 2860`; `services/frontend/app-chaldea/src/components/pages/BattlePage/BattlePageBar/BattlePageBar.tsx:462-656`; `services/frontend/app-chaldea/src/helpers/commonConstants.js:29-34`
**Обнаружено:** FEAT-168 (Codebase Analyst, 2026-09-18), по коду.
**Описание:** движок шлёт `{"event": "item_broken", "who": …, "slot": …}` при обнулении прочности, но у `formatBattleEvent` нет ветки для этого типа, а в `BATTLE_EVENTS_TRANSLATE` всего четыре ключа (`apply_effects`, `damage`, `resource_spend`, `item_use`). Срабатывает общий fallback (`BattlePageBar.tsx:644-655`) и игрок видит в журнале английскую строку `item_broken` вместо «Сломалось: нагрудник». Так же поведут себя любые новые типы событий.
**Возможное решение:** ветка в `formatBattleEvent` со словарём слотов по-русски; заодно завести правило «новый тип события = новая ветка в том же PR».

### Баг: синхронизация опыта при смене уровня тихо падает — character-service дёргает RBAC-роут без токена
**Сервисы:** character-service, character-attributes-service
**Файлы:** `services/character-service/app/main.py:747-772`
**Обнаружено:** FEAT-167 (Codebase Analyst, 2026-09-18), по коду; вживую не проверялось.
**Описание:** при смене уровня персонажа (админкой) character-service читает `GET /attributes/{id}/passive_experience`, а затем, если опыта не хватает, PUT-ит `/attributes/admin/{id}` — а этот роут защищён `require_permission("characters:update")` (`character-attributes-service/app/main.py:1083-1088`). Никакого `Authorization` character-service не отправляет, поэтому получает 403, пишет warning (`main.py:766-772`) и продолжает как будто всё хорошо. Итог: уровень меняется, `passive_experience` под него не подтягивается. Классический тихий отказ.
**Возможное решение:** либо отдельный internal-роут в char-attrs под `verify_internal_token` для этой синхронизации, либо честно пробросить админский токен вызывающего. Заодно перестать проглатывать 4xx на этом вызове.
**⚠️ Уточнение (Reviewer, FEAT-167, 2026-09-18) — описание выше неверно.** Токен как раз отправляется: `admin_update_character` получает его через `Depends(OAUTH2_SCHEME)` и передаёт `headers = {"Authorization": f"Bearer {token}"}` **и** в `GET .../passive_experience`, **и** в `PUT /attributes/admin/{id}` (`services/character-service/app/main.py:742-760`). Значит для админа с правом `characters:update` синхронизация должна работать, и описанный механизм «403 из-за отсутствия заголовка» не подтверждается. Запись нужно перепроверить вживую (сменить уровень персонажа админкой и посмотреть `passive_experience`) и либо переписать под настоящую причину, либо удалить. Проглатывание 4xx на этом вызове — реальная часть, она остаётся. §2.3 и §3.7 FEAT-167 повторяют то же неверное утверждение.

### Баг: страница боя на 360px вылезает за экран, карточки бойцов перекрывают слоты навыков
**Сервис:** frontend (страница боя, `components/pages/BattlePage/`)
**Обнаружено:** FEAT-166 (Frontend Dev T2, 2026-09-18), вживую в headless-браузере; скриншот `dbg-battle-load-360.png` в scratchpad сессии. Предсуществующее, фичей не внесено.
**Описание:** на ширине 360px страница боя прокручивается по горизонтали, а карточки бойцов перекрывают слоты навыков — обычным касанием до слотов не достать. Проявляется ещё до открытия выбора навыка.
**Возможное решение:** адаптивная раскладка страницы боя (стопка на мобильных, `min-w-0`, без фиксированных ширин), проверка на 360px.

### Баг: рецепт нельзя сделать базовым, пока у кого-то есть его предмет-рецепт (500)
**Сервис:** inventory-service (`app/crud.py`, `update_recipe`)
**Обнаружено:** FEAT-276 (Backend Dev, 2026-12-31), по коду и схеме FK на локальной БД; вживую не воспроизводилось.
**Описание:** когда рецепт «из предмета» становится базовым (`PUT /inventory/admin/recipes/{id}` с `auto_learn_rank`), `update_recipe` удаляет предмет «Рецепт: …» простым `db.delete`. FK `character_inventory.item_id`, `equipment_slots`, `auction_listings`, `auction_storage`, `trade_offer_items` на `items` — `NO ACTION`, поэтому если предмет лежит хоть у одного персонажа (или на аукционе / в обмене), коммит падает IntegrityError → 500. `delete_recipe` сначала чистит `character_inventory`, `update_recipe` — нет. Обратное направление (базовый → «из предмета») исправлено в FEAT-276.
**Возможное решение:** решить с владельцем, что делать с уже выданными предметами-рецептами: (а) отказ 409 «Предмет-рецепт уже есть у игроков», (б) удалить его отовсюду, как `delete_recipe`, (в) оставить предмет, отвязав `blueprint_recipe_id`. Сейчас для массовой заливки безопасно, пока предметы-рецепты никому не розданы.

### Долг: админские эндпоинты боёв не отдают `is_paused` / `pause_reason`
**Сервис:** battle-service (потребитель — фронтенд, `components/Admin/BattlesPage/AdminBattlesPage.tsx`)
**Обнаружено:** FEAT-163 (Frontend Dev, задача #14, 2026-09-14). Сверено с живым `/openapi.json` — совпадает с кодом.
**Описание:** `AdminBattleListItem` (`schemas.py:221`) и словарь `battle` в `GET /battles/admin/{id}/state` (`main.py:3904-3909`) не содержат ни `is_paused`, ни `pause_reason`, хотя колонки в таблице `battles` есть и `LocationBattleItem` своё `is_paused` отдаёт. Из-за этого админский контрол заморозки/разморозки (FEAT-163) не может показать текущее состояние боя до первого вызова freeze/unfreeze и вынужден показывать обе кнопки сразу, полагаясь на честный 400 «Бой не приостановлен» от бэкенда.
**Возможное решение:** добавить `is_paused: bool` и `pause_reason: Optional[str]` в `AdminBattleListItem` и в `battle_dict` админского state-эндпоинта — аддитивно, обратная совместимость не ломается. Фронтенд уже типизировал оба поля как необязательные и подхватит их без правок.

### Долг (Stage 2): бэкенд отдаёт все временные метки без часового пояса
**Сервисы:** все 10 backend-сервисов
**Обнаружено:** FEAT-161 (Architect, разделы 2.2/3.1; подтверждено Reviewer 2026-09-14). Сознательно вынесено за пределы FEAT-161.
**Описание:** `created_at`/`updated_at` и прочие `DateTime`-колонки — наивный UTC (`server_default=func.now()` или `datetime.utcnow()`), `json_encoders` нет нигде, поэтому FastAPI/Pydantic v1 сериализует их без смещения: `"2026-03-23T10:23:58"` (проверено вживую на `GET /locations/game-time` и `GET /locations/posts/latest`). Клиент обязан угадывать, что это UTC. FEAT-161 закрыл симптом на фронтенде общим терпимым к смещению парсером `src/utils/serverDate.ts`, но корень остался: любой новый потребитель (мобильный клиент, внешняя интеграция, скрипт) получит ту же ловушку.
**Почему это не одна правка:** (1) ~160 блоков `class Config:` в 10 сервисах, которым нужен общий базовый класс с `json_encoders`; (2) **22 места с ручным `.isoformat()` в обход Pydantic**, которые `json_encoders` не покроет вообще: `notification-service/app/messenger_routes.py:652,796`, `notification-service/app/messenger_ws_handler.py:221,325,327,342`, `inventory-service/app/crud.py:2089,2090,2448,2984`, `inventory-service/app/main.py:1120,1333,3437`, `character-service/app/main.py:424,1975,3674`, `battle-service/app/main.py:1665,2817,3795`, `battle-service/app/redis_state.py:133`, `dungeon-service/app/gameplay.py:3627`, `skills-service/app/crud.py:557`; (3) выкатывается не атомарно — во время раскатки часть эндпоинтов отдаёт смещение, часть нет, поэтому клиент обязан быть терпимым к смещению **до** правки бэкенда (это и сделала FEAT-161, так что Stage 1 — предпосылка для Stage 2, а не замена ему).
**Побочные эффекты, которые надо учесть:** `skills-service/app/tests/test_character_skill_reset.py:128` вычитает наивное время из разобранного ответа — при появлении смещения упадёт с `TypeError`. `locations-service/app/main.py:1194,1457` уже терпимы к обеим формам, ломать межсервисные вызовы Stage 2 не должен.
**Возможное решение:** общий Pydantic-базовый класс с `json_encoders={datetime: lambda v: v.replace(tzinfo=timezone.utc).isoformat()}` + отдельный проход по 22 ручным местам; выкатывать сервис за сервисом.

### ~~Долг: оставшиеся internal-префиксы (battles, dungeons, battle-pass, locations, users/diamonds) защищены только nginx~~ DONE (FEAT-170, 2026-09-19)
**Сервисы:** battle-service, dungeon-service, battle-pass-service, locations-service, user-service, autobattle-service
**Обнаружено:** FEAT-162 (DevSecOps, аудит internal-префиксов 2026-09-14). **Сужено после FEAT-169** — большая часть исходного перечня закрыта, актуальный остаток см. в конце записи.
**Описание:** после FEAT-162 все internal-префиксы закрыты в обоих nginx-конфигах (`return 403`), но второй слой — проверка `X-Internal-Token` через `Depends(verify_internal_token)` — стоял на момент обнаружения лишь на 6 эндпоинтах из ~33 (к 2026-09-14 — на 16: все 14 под `/characters/internal/` и 2 под `/locations/internal/`): `character-service` (`/characters/internal/{id}/update_location`, `/characters/internal/{id}/set_travel_cooldown`, `/characters/internal/{id}/deduct_points`, `POST /characters/internal/{id}/logs`) и `locations-service` (`/locations/internal/cancel-gathering`, `/locations/internal/character-left-location`). Остальные (`/attributes/internal/{id}/reconcile-perks`, `/locations/internal/gathering-status`, `/locations/internal/action-gate*`, `/locations/quests/internal/*`, `/users/internal/*`, `/inventory/internal/*`, `/battles/internal/*`, `/dungeons/internal/*`, `/party/internal/*`, `/battle-pass/internal/track-event`, `/autobattle/internal/register`) не проверяют ничего: любой контейнер в compose-сети (или скомпрометированный сервис) может их дёргать. Проверено вживую: до правки nginx `POST /attributes/internal/1/reconcile-perks` через gateway без каких-либо заголовков возвращал `200`.
**Почему не критично:** снаружи всё закрыто gateway'ем (`403`), порты сервисов в prod наружу не открыты — эксплуатация требует доступа внутрь compose-сети.
**Возможное решение:** добавить `Depends(verify_internal_token)` на оставшиеся internal-эндпоинты, вынеся хелпер в общий модуль; выкатывать сервис за сервисом, синхронно с `INTERNAL_SERVICE_TOKEN` у вызывающих.
**Дополнено (Backend Dev, 2026-09-14, аудит `/characters/internal/`):** перечислены **все 14** роутов под этим префиксом. Было защищено 4, стало 6 — добавлен `Depends(verify_internal_token)` на `POST /characters/internal/unlink` (отвязывает любого персонажа от аккаунта по id — самый весомый из незакрытых) и на `POST /characters/internal/evaluate-titles`; вызывающие обновлены синхронно (`battle-service/app/main.py` — unlink; `character-attributes-service/app/main.py` x2 и `inventory-service/app/main.py` x2 — evaluate-titles). Заодно закрыт блокер: у `inventory-service` вообще не был проброшен `INTERNAL_SERVICE_TOKEN` в `docker-compose.yml` — добавлен (prod наследует `environment` из базового файла).

**Дополнено (Backend Dev, 2026-09-14, закрытие остатка):** оставшиеся **8** роутов
`/characters/internal/` («мобо-подземельный» кластер) закрыты — под префиксом теперь
защищены **все 14 из 14**. Вызывающие обновлены синхронно, каждый проверен вживую:

| Роут | Вызывающий (проверен) |
|---|---|
| `POST /internal/try-spawn` | `locations-service/app/main.py:88` (`_try_spawn_mob`) |
| `GET /internal/mob-pack/{active_pack_id}` | `battle-service/app/main.py:961` (`_get_pack_roster`) |
| `GET /internal/mob-reward-data/{character_id}` | `battle-service/app/main.py:270` (`_distribute_pve_rewards`) |
| `PUT /internal/active-mob-status/{character_id}` | `battle-service/app/main.py:309` (то же) |
| `PUT /internal/npc-status/{character_id}` | `battle-service/app/main.py:2015` (`_finalize_battle`) |
| `POST /internal/record-mob-kill` | `battle-service/app/main.py:372` (`_distribute_pve_rewards`) |
| `POST /internal/spawn-dungeon-mobs` | `dungeon-service/app/http_clients.py:131` |
| `POST /internal/deduct-gold` | `dungeon-service/app/http_clients.py:428` |

Заодно закрыт блокер: у `dungeon-service` не был проброшен `INTERNAL_SERVICE_TOKEN` —
добавлен в `docker-compose.yml` **и** в `docker-compose.prod.yml` (prod переопределяет
весь блок `environment` этого сервиса, поэтому наследования из базового файла не было).
`battle-service` и `dungeon-service` получили хелпер `_internal_token_headers()` по образцу
`character-attributes-service` / `inventory-service`.

24 теста в 5 файлах `character-service` дёргали эти роуты без заголовка — исправлено
механически (пин `auth_http.INTERNAL_SERVICE_TOKEN` + `headers=`), ни одно утверждение
не изменено: `test_add_rewards.py`, `test_bestiary.py`, `test_mob_packs.py`,
`test_mob_spawning.py`, `test_npc_status.py`.

**Остаётся пробел в покрытии:** у `POST /internal/spawn-dungeon-mobs` в `character-service`
нет ни одного теста — ни до правки, ни после (задача для QA). `POST /internal/deduct-gold`
покрыт в FEAT-181 B2 (`tests/test_gold_transactions.py::TestDeductGoldLedger`).

**Сопутствующий пробел в тестах:** `battle-service/app/tests/test_pvp_death_duel.py::test_loser_character_unlinked` не вызывает `_finalize_battle`, а переписывает httpx-вызов у себя в теле — поэтому он **не поймал бы** отсутствие заголовка у настоящего вызывающего. Тест стоит переписать на реальный прогон функции (задача для QA).

**Дополнено (FEAT-162, задача 14, 2026-09-14):** полный аудит всех 99 роутов `character-service/app/main.py` (см. §3.4) не нашёл больше ни одного *публично маршрутизируемого* незащищённого write-эндпоинта. Отдельно стоит `POST /characters/{character_id}/add_rewards` — он **не** под префиксом `/internal/`, его закрывает точечное правило nginx (`location ~ ^/characters/\d+/add_rewards$ { return 403; }` в обоих конфигах), но `verify_internal_token` на нём нет, то есть он держится ровно на одном слое и относится к этому же долгу.

**Актуализировано (FEAT-169, 2026-09-19).** Исходная формулировка «большинство internal-эндпоинтов» устарела — большинство как раз закрыто. Закрыты и из этой записи вычеркнуты: все 14 под `/characters/internal/` (FEAT-162), весь `/attributes/internal/`, весь `/inventory/internal/`, весь `/party/internal/` (включая `active-members`), `/skills/internal/`, `POST /users/internal/{uid}/activity/increment`, `POST /locations/quests/internal/progress/update`, а также `POST /characters/{id}/add_rewards` (тот самый «не под префиксом, держится на точечном правиле nginx» из абзаца выше — теперь под `verify_internal_token`).

**Оставалось открытым ровно это (закрыто FEAT-170, см. итог в конце записи):**

| Маршрут | Файл | Вызывающие (и шлют ли заголовок) |
|---|---|---|
| `GET /battles/internal/{id}/state` | `battle-service/app/main.py:1373` | autobattle `clients.py:15` — **шлёт** (FEAT-169, на упреждение); dungeon `http_clients.py:377` — **не шлёт** |
| `POST /battles/internal/{id}/action` | `battle-service/app/main.py:1428` | autobattle `clients.py:23` — **шлёт** |
| `POST /battles/internal/party/leave-on-move` | `battle-service/app/main.py:6363` | locations-service |
| `GET /dungeons/internal/character-session/{cid}`, `POST /dungeons/internal/battle-callback` | `dungeon-service/app/main.py:730`, `:746` | battle-service |
| `POST /battle-pass/internal/track-event` | `battle-pass-service/app/main.py:295` | battle, locations, inventory |
| `GET /locations/internal/gathering-status`, `GET/POST /locations/internal/action-gate`, `/action-gate/consume` | `locations-service/app/main.py:3677`, `:3688`, `:3701` | inventory, character-service |
| `GET /locations/quests/internal/check-completed`, `/completed-count`, `POST /auto-progress` | `locations-service/app/main.py:3153`, `:3175`, `:3198` | battle-service, inventory-service (`auto-progress` — живой, активно используется) |
| `GET/POST /users/internal/{uid}/diamonds`, `/diamonds/add`, `/diamonds/spend`, `/cosmetics/unlock` | `user-service/main.py:1687`, `:1699`, `:1720`, `:2144` | battle-pass, dungeon |
| `POST /autobattle/internal/register` | autobattle-service | battle-service |

**Что тут самое весомое:** четыре маршрута `/users/internal/*diamonds*|cosmetics` — это **мутация валюты**; их стоит брать первыми. Механизм для этого уже готов: FEAT-169 добавил `verify_internal_token` в `user-service/auth.py` и `INTERNAL_SERVICE_TOKEN` во все compose-файлы, так что остаётся только навесить зависимость и обновить вызывающих.

**⚠️ Ловушка, на которую напорется следующий заход:** `GET /battles/internal/{id}/state` опрашивают **двое**, и застрахован только один. autobattle-service заголовок уже шлёт, а **dungeon-service (`app/http_clients.py:377`) — нет**: если гейтить `/battles/internal/*`, не тронув его, опрос боя в подземелье отвалится, и, судя по остальным его вызовам, молча. Первым шагом любой такой задачи должен быть заголовок в dungeon-service, а не зависимость в battle-service.

**Уточнено (Codebase Analyst, FEAT-170, 2026-09-19):** перечень выше пересобран заново AST-обходом
всех декораторов маршрутов и оказался неточным — правильная версия в
`features/FEAT-170-close-remaining-internal-prefixes.md` §2.1–2.2. Коротко: **маршрутов 17, а не 16**
(в таблице отсутствуют `GET /locations/quests/internal/completed-count` и read-only
`GET /locations/internal/action-gate`), **номера строк сдвинуты на 3–9** после FEAT-168/169, и
**вызывающие указаны неверно почти в каждой строке**: `track-event` зовут не «battle, locations,
inventory», а только locations (`main.py:1355`, `:1619`); `action-gate/consume` — не «inventory,
character-service», а battle (`main.py:902`, `:1239`) и dungeon (`http_clients.py:81`);
`gathering-status` — battle ×3 (`:1025`, `:1192`, `:3731`); `diamonds/add` и `cosmetics/unlock` — только
battle-pass (`crud.py:580`, `:594`), dungeon туда не ходит; у обоих `/dungeons/internal/*` вызывающих
**нет вообще** (как и у `diamonds/spend`, `GET diamonds`, `GET action-gate`, `completed-count`).
Всего точек вызова 18 в 6 сервисах, 15 из 18 проглатывают ошибку. Вторая ловушка помимо описанной
выше: в `locations-service/app/main.py` `verify_internal_token` объявлен на `:3743`, **ниже** шести
закрываемых маршрутов (`:3150`–`:3698`) — декоратор выполняется на импорте, так что гейт «на месте»
уронит сервис с `NameError` на старте.

**Исправлено (FEAT-170, 2026-09-19).** Долг закрыт полностью. На **все 17** оставшихся маршрутов
навешен `Depends(verify_internal_token)` (контракт FEAT-162/167: пустой токен → 503
`Internal service token не настроен`, отсутствующий или чужой → 401 `Недействительный internal token`),
и **все 18** точек вызова шлют `X-Internal-Token`. Порядок работ был обратный интуитивному и
обязательный: **сначала заголовки у вызывающих, потом гейты на маршрутах** — иначе описанная выше
ловушка с `dungeon-service/app/http_clients.py:377` уронила бы опрос боя в подземельях. Обе ловушки
из этой записи сняты: в `locations-service/app/main.py` блок `INTERNAL_SERVICE_TOKEN` +
`_internal_token_headers` + `verify_internal_token` **поднят в начало модуля** (с «хлебной крошкой» на
старом месте, чтобы не вернули обратно), имена остались атрибутами `main.*` ради существующих
тестов; в `character-attributes-service/app/perk_evaluator.py` заголовок собирается локально из
`config.settings`, а не импортом из `main` (это цикл). `verify_internal_token` появился в
`auth_http.py` четырёх сервисов: battle, dungeon, battle-pass, autobattle.

Проверено на закрытии независимыми свипами по всему `services/`: **маршрутов с сегментом `internal`
в пути — 57, закрыты 57, открытых 0**; **исходящих вызовов на internal-маршруты — 93, с
`headers=` — 93**. Живьём изнутри compose-сети: без заголовка и с чужим — 401, с верным — штатное
поведение маршрута.

Маршруты без вызывающих (`diamonds/spend`, `GET diamonds`, оба `/dungeons/internal/*`,
`GET /locations/internal/action-gate`, `completed-count`) **закрыты, но не удалены** — удаление не даёт
выигрыша в безопасности поверх токена, а `battle-callback` сам документирован как резерв к опросу.

Отдельно: старые свипы «вызов обязан слать заголовок» были построены на **списках-исключениях** и
поэтому зеленели не по делу — исключённая цель молча выпадала из проверки ровно в тот момент, когда
её закрывали. Они **инвертированы**: теперь под правило попадает любой URL с сегментом `internal`,
без исключений, плюс порог «проверено не меньше N вызовов», чтобы рефактор URL не опустошил свип
незаметно. Аллоу-лист `_KNOWN_UNGATED_TARGETS` в inventory-service удалён вместе с веткой пропуска,
и добавлены тесты, которые падают при попытке вернуть любой такой список.

**Не закрыто этой задачей и живёт отдельными записями:** анонимное чтение чужих данных (инвентарь,
экипировка, характеристики, история чата) — нужно продуктовое решение о публичности;
`GET /attributes/{id}/perks`, который пишет в БД на чтение; регистрации автобоя в памяти процесса.

### ~~Баг: отвязка персонажа не очищает `users.current_character` — UPDATE по несуществующей колонке~~ DONE (2026-09-14)
**Сервис:** character-service
**Файл:** `services/character-service/app/main.py:1053-1062` (`POST /characters/internal/unlink`)
**Описание:** после удаления связи в `user_characters` код выполняет
`UPDATE users SET current_character_id = NULL WHERE id = :uid AND current_character_id = :cid`.
Колонки `current_character_id` в таблице `users` **не существует** — реальное имя `current_character`
(то же самое расхождение «имя поля в API user-service ≠ имя колонки в общей БД», из-за которого
FEAT-123 Мастер Телепорта возвращал 500, см. запись в DONE выше). Запрос всегда падает с
`(1054, "Unknown column 'current_character_id' in 'where clause'")`, но исключение проглочено
`except Exception` c `logger.warning`, поэтому отвязка формально «успешна»: `characters.user_id`
обнуляется, а `users.current_character` продолжает указывать на отвязанного персонажа.
**Проверено вживую (2026-09-14):** тот же UPDATE, выполненный напрямую через движок character-service
на dev-БД, падает с `Unknown column 'current_character_id' in 'where clause'`;
`inspect(engine).get_columns('users')` подтверждает единственную колонку `current_character`.
**Почему тесты это не поймали:** `tests/test_internal_unlink.py` не создаёт зеркальную таблицу `users`
вовсе, так что в SQLite запрос падает ровно так же и точно так же проглатывается — тест зелёный
при полностью неработающем шаге.
**Обнаружено:** FEAT-162, задачи QA #9-#11 (при проверке, что фикстура `users` в `test_teleport.py`
теперь отражает реальную схему).
**Приоритет:** MEDIUM (тихая рассинхронизация данных, а не отказ).
**Исправлено (Backend Dev, 2026-09-14):** в `POST /characters/internal/unlink` колонка приведена к
фактическому имени `current_character` в обоих условиях UPDATE. Попутно найдена **вторая** опечатка
в той же функции: `DELETE FROM user_characters` — такой таблицы нет, реальная называется
`users_character`, и эта ошибка глоталась ровно так же (лог: `(1146, "Table
'fogdatabase.user_characters' doesn't exist")`), то есть связь пользователь↔персонаж при смертельной
дуэли не удалялась вовсе. Оба `except Exception` + `logger.warning` сняты: три записи (DELETE связи,
UPDATE `users`, обнуление `characters.user_id`) объединены в одну транзакцию с единым
`except Exception` → `rollback` + `HTTPException(500)`. Вызывающий (battle-service, `main.py:2603`)
уже логирует `resp.status_code != 200` как ошибку, поэтому 500 не теряется.
**Проверено вживую (2026-09-14):** до правки — `200 OK`, при этом `users_character` = 1 строка,
`users.current_character` = 999807, в логах два проглоченных WARNING. После — `200 OK` и все три
записи применились: `users_character` → 0, `users.current_character` → NULL, `characters.user_id` → NULL.
**Фикстура:** `tests/test_internal_unlink.py` теперь создаёт зеркальные таблицы `users`
(`id`, `current_character`) и `users_character` сырым DDL — без них сырой SQL в SQLite не выполнялся
и тест оставался зелёным при неработающем шаге. **QA:** ассертов на содержимое этих таблиц пока нет —
тест проверяет только `characters.user_id`; их стоит добавить.

### Баг: `POST /skills/assign_multiple` обрывает весь батч на первом ненайденном навыке
**Сервис:** skills-service (потребитель — character-service)
**Файлы:** `services/skills-service/app/main.py:562-566`, вызов из `services/character-service/app/main.py:465-482`
**Обнаружено:** FEAT-154 (Backend Dev, 2026-09-06)
**Описание:** Эндпоинт идёт по списку навыков и на первом отсутствующем делает `raise HTTPException(404, "Навык N не найден")`, то есть **прерывает выдачу целиком**, а не пропускает одну позицию. Навыки, обработанные до сбойного, к этому моменту уже закоммичены — получается частичная выдача без отката и без внятного сигнала вызывающему, какие именно позиции применились.
**Как проявилось:** до FEAT-154 в базе отсутствовал навык id 7 (универсальный подрасовый), который character-service добавлял в конец списка при одобрении заявки. В результате навыки класса выдавались, затем прилетал 404, character-service писал `logger.error` и возвращал `None`. Следы в данных: у персонажей id 754-762 от 0 до 3 навыков вместо полного набора.
**Текущее состояние:** триггер устранён — миграция skills-service `009_subrace_skill` создаёт навык id 7. Но хрупкость осталась: любой некорректный id в списке по-прежнему обрывает выдачу.
**Возможное решение:** пропускать неизвестные id и возвращать в ответе список применённых и список пропущенных, либо делать батч атомарным с откатом. Молча терять часть выдачи нельзя в любом случае.

### ~~Баг: отклонить можно уже одобренную заявку на персонажа~~ DONE (FEAT-154, задача #7)
~~**Сервис:** character-service~~
~~**Файл:** `app/main.py` (эндпоинт reject)~~
~~**Описание:** Эндпоинт отклонения не проверял текущий статус заявки. Заявку со статусом `approved` можно было отклонить: статус сменялся на `rejected`, но созданный персонаж оставался — со статами, стартовым набором, навыками и регистрацией у user-service.~~
~~**Исправлено в FEAT-154 (правило 30a):** перед отклонением проверяется `status == 'pending'`, иначе 409 «Отклонить можно только заявку, ожидающую рассмотрения.». Заодно (правило 30b) слишком длинная причина отказа даёт 400 с русским сообщением вместо 422 от Pydantic.~~

### Долг: осиротевшие аватары в S3 после брошенного создания персонажа
**Сервис:** photo-service, character-service
**Обнаружено:** FEAT-154 (Architect, 2026-09-06). По решению пользователя вынесено в отдельную задачу, не в рамках FEAT-154.
**Описание:** В FEAT-154 аватар загружается в S3 **до** создания персонажа (заявка ещё на модерации). Если игрок бросил мастер на полпути или заявку отклонили, файл остаётся в публичном S3 навсегда. Временного бакета нет, TTL нет, уборщика нет. Правило жизненного цикла S3 применить нельзя: одобренный аватар сохраняет тот же URL, то есть по возрасту объекта отличить брошенный от рабочего невозможно.
**Возможное решение:** периодическая задача, сверяющая объекты в префиксе аватаров заявок со ссылками в `character_requests` и `characters`, с удалением несослаемых старше N дней. Либо загрузка во временный префикс с переносом при одобрении.

### Баг: риск двойной выдачи при одобрении заявки на персонажа (HTTP + RabbitMQ)
**Сервис:** character-service
**Файлы:** `app/main.py:299,317,329` (HTTP-вызовы), `app/main.py:375,382,388` (публикации в RabbitMQ)
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** Одобрение заявки отправляет одни и те же данные по инвентарю, навыкам и атрибутам дважды — синхронно по HTTP и повторно сообщением в очередь. **Уточнено (Architect, FEAT-154):** консьюмеры реально работают (`inventory-service/app/main.py:44` поднимает поток при старте) и содержат проверку идемпотентности (`rabbitmq_consumer.py:35-38` — «если инвентарь уже есть, пропускаем»). Поэтому систематической двойной выдачи нет, остаётся узкая гонка: если консьюмер успеет отработать раньше, чем HTTP-вызов закоммитит инвентарь, проверка идемпотентности не сработает и предметы выдадутся дважды. При частичном сбое одобрение неатомарно и может оставить смешанное состояние.
**Исправление:** убрать дублирующие публикации либо сделать консьюмеров идемпотентными.

### Баг: `CharacterRequest.name` — String(20), а `Character.name` — String(255)
**Сервис:** character-service
**Файлы:** `app/models.py` (`CharacterRequest.name`, `Character.name`), `app/main.py:132`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** Рассинхрон длины поля имени между заявкой и персонажем. При заявке на присвоение (claim) NPC с длинным именем значение обрезается или MySQL отдаёт ошибку 1406 на `main.py:132`.
**Исправление:** привести `CharacterRequest.name` к String(255) миграцией.

### 41. `add_neighbor` затирает `path_data`, если он не передан вместе со стоимостью
**Сервис:** locations-service
**Файл:** `services/locations-service/app/crud.py::add_neighbor` (ветка `if existing_forward` / `if existing_reverse`)
**Описание:** `POST /locations/{id}/neighbors/` работает как upsert, но при обновлении существующей связи присваивает `path_data = path_data_json` **безусловно**. Если вызвать эндпоинт только ради смены `energy_cost` (не переслав текущие waypoints), нарисованный в `RegionMapEditor` / `AdminPathEditor` путь молча превращается в `NULL`. Ловушка неочевидна, т.к. `GET /locations/{id}/neighbors/` вообще не возвращает `path_data` — получить его для пересылки можно только через `GET /locations/regions/{id}/details`.
**Обходной путь (реализован):** добавлен `PATCH /locations/neighbors/{from}/{to}/cost` (`crud.update_neighbor_cost`), который меняет только стоимость в обе стороны и не трогает `path_data`. Карта мира (`/map`) использует именно его.
**Решение:** Сделать `path_data` в `add_neighbor` необязательным к перезаписи (обновлять только если аргумент явно передан, например через sentinel-значение вместо `None`).

### 42. Граф мира сильно фрагментирован: 131 несвязная компонента
**Сервис:** locations-service (данные, не код)
**Описание:** По текущим данным: 2004 видимых локации, 2000 рёбер, **131 несвязная компонента**, крупнейшая покрывает лишь ~24% локаций (484 шт.), 63 локации полностью изолированы (ни одного соседа). Между регионами существует всего **8 рёбер** на 22 региона. Практическое следствие: для большинства пар локаций маршрут физически не существует, и навигатор на `/map` честно отвечает «маршрут не найден».
**Как посмотреть:** страница `/map`, режим раскраски «Связность» — каждая компонента подсвечена своим цветом, изолированные показаны серым пунктиром; счётчики в панели статистики.
**Решение:** Гейм-дизайнерская задача — дорисовать межрегиональные переходы и подключить изолированные локации. Редактор переходов доступен там же на `/map` (нужно право `locations:update`).

### 43. `POST /locations/{id}/neighbors/update` молча глотает ошибки
**Сервис:** locations-service
**Файл:** `services/locations-service/app/main.py` (обработчик `update_location_neighbors`, блок `try/except`)
**Описание:** Любое исключение перехватывается и превращается в `HTTP 200` с телом `[]`. Клиент не может отличить «соседей нет» от «сохранение упало». Дополнительно `crud.update_location_neighbors` неатомарен (удаление коммитится отдельно от вставки) и **теряет `path_data`**, т.к. пересоздаёт связи без него.
**Решение:** Пробрасывать ошибку (HTTP 500) и выполнять удаление+вставку в одной транзакции; сохранять `path_data` при пересоздании.

### 44. `RegionMapEditor` читает несуществующее поле `icon_url` в ответе photo-service
**Сервис:** frontend
**Файл:** `services/frontend/app-chaldea/src/components/AdminLocationsPage/RegionMapEditor/RegionMapEditor.tsx` (~строка 619)
**Описание:** `iconResp.data?.icon_url ?? iconResp.data?.map_icon_url` — `POST /photo/change_location_icon` возвращает только `map_icon_url`, ключа `icon_url` не существует. Первая ветка всегда `undefined`, работает лишь фолбэк. Безвредно сейчас, но вводит в заблуждение.
**Решение:** Убрать несуществующий ключ, оставить `map_icon_url`.


### 11. Celery подавляет ошибки при записи логов боёв
**Сервис:** battle-service
**Файл:** `services/battle-service/app/tasks.py:29`
**Описание:** `contextlib.suppress(Exception)` маскирует любые ошибки записи в MongoDB/Redis. Логи боёв могут теряться без каких-либо следов.
**Решение:** Заменить на try/except с логированием ошибки.

### 30. N+1 HTTP-запросов в BattlesSection при каждом polling-цикле
**Сервис:** frontend (+ нагрузка на battle-service)
**Файл:** `services/frontend/app-chaldea/src/components/pages/LocationPage/BattlesSection.tsx:49-69, 71-97`
**Описание:** После каждой загрузки списка боёв `checkExistingRequests()` последовательно вызывает `fetchJoinRequests(battle.id)` для КАЖДОГО боя в локации. При polling каждые 10 секунд это даёт N дополнительных запросов к battle-service каждые 10 с на каждого зрителя страницы локации. При 10 активных боях и 20 игроках на странице — 200 запросов / 10 с. Запросы выполняются последовательно (`for ... await`), что дополнительно растягивает цикл.
**Решение:** Отдавать признак «моя заявка подана» batch-эндпоинтом battle-service (например, поле `has_my_request` прямо в `/battles/by-location/{id}`), либо запрашивать заявки только для развёрнутой секции и параллельно (`Promise.all`).

### 13. Опечатки в названиях полей БД
**Сервис:** character-attributes-service
**Файл:** `services/character-attributes-service/app/models.py`
**Описание:** `res_catting` (вероятно `res_cutting`), `res_watering` (вероятно `res_water`), `res_sainting` (вероятно `res_holy`). Эти же названия продублированы в inventory-service (модификаторы предметов) и battle-service (расчёт урона).
**Решение:** Миграция БД для переименования полей + обновление кода во всех сервисах.

### 14. Синтаксическая ошибка в redis_state.py
**Сервис:** battle-service
**Файл:** `services/battle-service/app/redis_state.py:91-92`
**Описание:** Пропущена закрывающая скобка в dict comprehension при инициализации state.
**Решение:** Исправить синтаксис.

### ~~15. Polling вместо WebSocket на BattlePage~~ DONE (FEAT-074)
~~**Сервис:** frontend~~
~~**Исправлено в FEAT-074:** Polling заменён на WebSocket (`/battles/ws/{battle_id}`). Оба игрока получают обновления мгновенно. Авто-переподключение с exponential backoff, fallback на polling при неудаче. Автобой тоже через WebSocket + управление скоростью (быстрый/медленный режим).~~

~~### 23. Баг: GET /attributes/admin/perks недоступен из-за конфликта роутов~~
~~**Сервис:** character-attributes-service~~
~~**Файл:** `services/character-attributes-service/app/main.py`~~
~~**Исправлено в FEAT-078:** Perks-роуты (GET /{character_id}/perks, GET/POST/PUT/DELETE /admin/perks/*) перенесены выше catch-all роута GET /{character_id}. FastAPI теперь матчит специфичные пути первыми.~~

---

### Долг: `posts.content` — `TEXT` (64 КБ), длинный ролевой пост может молча обрезаться
**Сервис:** locations-service
**Файл:** `services/locations-service/app/models.py:165`
**Обнаружено:** FEAT-156 (Architect, 2026-09-13). Предсуществующее, вне области фичи.
**Описание:** Колонка объявлена как `Column(Text, ...)`, то есть потолок 64 **КБ**. Кириллица в `utf8mb4` стоит 2 байта на символ, а TipTap кладёт в то же поле HTML-разметку — длинный ролевой пост с форматированием реально способен подойти к границе. MySQL в нестрогом режиме обрежет текст **молча**, то есть игрок потеряет часть уже отправленного поста и не узнает об этом.
**Почему не починено в FEAT-156:** новая таблица `post_drafts` сделана с `MEDIUMTEXT` именно из-за этого риска, но саму таблицу `posts` фича не трогала — это отдельная миграция с `ALTER TABLE` на живых данных.
**Возможное решение:** миграция `posts.content` → `MEDIUMTEXT` плюс серверная проверка длины с русским 400, по образцу `MAX_DRAFT_LENGTH` в `locations-service/app/crud.py:34`.

### Долг: `delete_character` не чистит `posts` / `post_likes` / `action_gates` — строки осиротевают
**Сервис:** character-service (владельцы таблиц — locations-service)
**Файлы:** `services/character-service/app/main.py:1121` (`delete_character`), `services/locations-service/app/models.py` (`Post`, `PostLike`, `ActionGate`)
**Обнаружено:** FEAT-156 (Architect, 2026-09-13)
**Описание:** Удаление персонажа — жёсткое (`db.delete(character)`), и перед ним идёт веерная graceful-очистка в inventory-, skills-, character-attributes- и user-service, а с FEAT-156 ещё и в locations-service (шаг 4.5, эндпоинт D7). Но D7 удаляет **только** `post_drafts`. Ни у одной таблицы locations-service нет внешнего ключа на `characters`, поэтому `posts`, `post_likes` и `action_gates` удалённого персонажа остаются в базе со ссылкой на несуществующий `character_id` — так происходит уже сейчас, до FEAT-156.
**Почему не расширено в FEAT-156:** это продуктовое решение, а не технический недосмотр. Удаление `posts` вырвало бы куски из общего отыгрыша локации, который читают посты других игроков — необратимая правка чужого контента. Обоснование целиком: раздел 3.12 «Why drafts only» в `features/FEAT-156-rp-post-drafts.md`.
**Требуется решение пользователя:** удалять посты удалённого персонажа, обезличивать их или оставлять как есть. До этого решения расширять D7 нельзя.

### Долг: `move_and_post` коммитит пост до перемещения персонажа и списания стамины
**Сервис:** locations-service
**Файл:** `services/locations-service/app/main.py:1213` (`crud.create_post`) против `:1241` (500 «Не удалось обновить локацию персонажа») и `:1256` (500 «Не удалось списать выносливость за переход»)
**Обнаружено:** FEAT-156 (QA, задача T4, 2026-09-13). Предсуществующее, фичей не внесено.
**Описание:** `crud.create_post` (`app/crud.py:957`) делает `session.commit()` сразу. Обновление локации в character-service и списание стамины в character-attributes-service идут **после** и каждое имеет свою ветку `raise HTTPException(500)`. Если сработает любая из них, пост уже записан и виден в локации, а персонаж остался в старой локации с несписанной выносливостью — то есть отыгрыш и состояние мира разъехались. Откатить commit на этом месте нечем: соседние сервисы правятся по HTTP, общей транзакции нет.
**Тот же порядок** повторяется в `quick_move` (`:1470` / `:1477`).
**Почему заведено, а не починено:** это вопрос проектирования (сага/компенсация либо перенос вставки поста в самый конец), а не очевидный дефект, и он старше FEAT-156.
**Возможное решение:** создавать пост последним шагом, либо добавить компенсацию — удалять только что созданный пост при провале шагов 6/7 и отдавать вменяемую русскую ошибку.

### Долг: `strip_html_tags` вырезает теги без разделителя и не декодирует энтити — влияет на `char_count`, опыт и гейты
**Сервис:** locations-service (+ зеркало на фронте)
**Файлы:** `services/locations-service/app/crud.py:140-142` (`strip_html_tags`), `services/locations-service/app/tests/test_post_xp.py:35,38`, зеркало на фронте — `services/frontend/app-chaldea/src/components/pages/LocationPage/gateConstants.ts:90` (`stripHtmlTags`; во FEAT-159 переехало из `PostCreateForm.tsx`)
**Обнаружено:** FEAT-157 (Architect, 2026-09-13). Осознанно вынесено из фичи.
**Описание:** Теги удаляются без подстановки разделителя, поэтому `<p>Один</p><p>Два</p>` превращается в `"ОдинДва"` — два слова склеиваются на границе абзацев. HTML-энтити (`&nbsp;`, `&amp;`) не декодируются и считаются как литералы. Тест `test_post_xp.py:35,38` **закрепляет** неправильное поведение, ожидая `"line oneline two"`.
**Почему не исправлено в FEAT-157:** функция считает `char_count` поста, а от него зависят опыт за пост и пороги гейтов. Любая правка меняет длину **всех** постов, то есть это **изменение баланса**, а не тихий багфикс — решение за пользователем. Фронтовый `stripHtmlTags` обязан байт-в-байт зеркалить бэкенд, иначе счётчик символов будет обещать гейт, который сервер откажется засчитать; поэтому во FEAT-157 он тоже оставлен как есть (для спеллчекера сделана отдельная корректная модель смещений).
**Возможное решение:** вставлять `\n` на границах блочных тегов и декодировать энтити, одновременно правя `test_post_xp.py` и согласовав с пользователем пересчёт порогов опыта/гейтов.

### ~~Бэкенд отдаёт `length` поста как длину сырого HTML, а не текста~~ DONE (исправлено в источнике)
**Сервис:** locations-service (+ потребитель на фронте)
**Файлы:** `services/locations-service/app/crud.py:1587`, `services/locations-service/app/crud.py:2324` — `"length": len(post.content)`; схемы `PostResponse.length` (`schemas.py:569`) и `PostEditResponse.length` (`schemas.py:371`)
**Обнаружено:** 2026-09-14 (Frontend Dev, багрепорт «счётчик под постом считает разметку»).
**Описание:** Поле `length` в ответе API считается как `len(post.content)`, то есть по сырому HTML вместе с тегами и инлайновыми стилями. Все остальные длины в сервисе (опыт за пост, порог гейтов, `char_count` черновиков и истории постов) считаются через `strip_html_tags`. На реальном посте id=133 расхождение — 5597 против 4248 символов (+32 %). Единственным потребителем поля был счётчик «N симв.» под опубликованным постом: игрок видел завышенное число, считал, что пост оплачивает гейт, а сервер отказывал.
~~**Исправлено (Backend Dev, 2026-09-14):** оба места считают `"length": len(strip_html_tags(...))` — `crud.py:1587` (ответ редактирования) и `crud.py:2324` (лента `/client/details`). Баланс не затронут: поле нигде не участвует в проверках, единственный потребитель — счётчик «N симв.». Временный обход на фронте снят: `PostCard.tsx` снова показывает серверное `post.length`, клиентский `useMemo`/`stripHtmlTags` из него удалён, число считается ровно в одном месте. Замер на посте id=133: было `length=5597` при `strip_html_tags`=4248, стало 4248 = 4248. Тест `test_owner_edits_the_latest_post_inside_the_window` сверял `length` с `len(LONG_TEXT)` по сырой строке — переведён на `len(crud.strip_html_tags(LONG_TEXT))` (расхождение было в один концевой пробел, который снимает `.strip()`).~~
**Важно:** сам `strip_html_tags` НЕ трогали — его дефекты (нет разделителя на границах блоков, не декодируются энтити) остаются открытым долгом выше и являются изменением баланса.

### Долг: резолв имён в очереди модерации — N+1 запросов вместо батч-эндпоинта
**Сервисы:** locations-service -> character-service, user-service
**Файлы:** `services/locations-service/app/crud.py` — `_enrich_moderation_items()`, `_fetch_character_brief_map()`, `_fetch_username_map()`
**Обнаружено:** FEAT-158 (Architect, раздел 3.3; подтверждено Reviewer 2026-09-13)
**Описание:** Ни у character-service, ни у user-service нет батч-эндпоинта для получения имён по списку id, поэтому очереди модерации делают по одному HTTP-запросу на каждый **уникальный** id (`GET /characters/{id}/short_info`, `GET /users/{id}`). Сейчас это безопасно: обе очереди фильтруют `status='pending'`, вызовы дедуплицируются через `set()`, идут один раз за запрос уже после SQL, таймаут 5 c, а любой сбой даёт `null`, а не 500. Но на длинной очереди (или если такой резолв переиспользуют на более массовом экране) это линейный рост числа запросов.
**Возможное решение:** завести батч-эндпоинты (`POST /characters/short_info/batch`, `POST /users/batch`) и перевести оба хелпера на один запрос.

### Долг: `action_gates.created_at` никто не читает, а цели гейта не валидируются при создании поста
**Сервис:** locations-service
**Файлы:** `services/locations-service/app/models.py:196` (`ActionGate.created_at`), `services/locations-service/app/main.py:772-784` (`_validate_intent_post`), `services/locations-service/app/crud.py:1033` (`create_action_gates`), точки вызова — `main.py:848` (`POST /locations/posts/`) и `main.py:1284` (`move_and_post`)
**Обнаружено:** FEAT-159 (Codebase Analyst + Architect, раздел 3.9, 2026-09-13). Предсуществующее, фичей не внесено и сознательно вынесено за её пределы.
**Описание:** Две связанные асимметрии на пути **создания** гейта.
1. Колонка `action_gates.created_at` заполняется, но **не читается ни одним запросом** во всём репозитории: ни `ORDER BY`, ни сравнения, ни выборки по ней нет (проверено grep'ом по `services/`). Гейты не резервируют цели, не блокируют других игроков и не разрешают ни одной гонки — два персонажа могут одновременно держать `combat`-гейт на одного моба.
2. Цели гейта **никак не проверяются** при создании поста. `_validate_intent_post` смотрит только на то, что `action_type` входит в `GATED_POST_TYPES`, что у гейта есть хотя бы одна цель и что длина текста покрывает бюджет. Ничто не проверяет, что цель **существует**, что она **находится в этой локации**, что это моб, а не игрок (и наоборот), и что она **жива**. У `combat` и принудительного PvP есть отложенные проверки в battle-service, у `gathering` / `dungeon` / `npc_dialogue` — никаких.
**Почему не исправлено в FEAT-159:** раздел 3.9 фичи разбирал родственный вопрос («запрещать ли цели, появившиеся в локации позже поста») и решил **не** вводить проверку по времени: для `pvp` и `npc_dialogue` она в принципе нереализуема — у персонажей и НПС нет истории прибытия в локацию, `characters.current_location_id` перезаписывается без отметки времени. Полупроверка, покрывающая только `combat`, хуже отсутствующей. Вместо этого выбран путь «обогащать, а не блокировать»; он **реализован** в Phase B фичи — `crud._resolve_gate_targets` (`services/locations-service/app/crud.py:3314`) показывает админу имя и состояние каждой цели заявки, но **только на пути модерации ретро-гейтов**. Путь создания поста (`POST /locations/posts/`, `move_and_post`) как не валидировал цели, так и не валидирует — асимметрия сохраняется и после FEAT-159. Валидация целей там — отдельная задача и затрагивает оба «горячих» эндпоинта постинга.
**Статус после FEAT-159 (2026-09-13):** актуально. `action_gates.created_at` по-прежнему не читает ни один запрос (новый код Phase B выбирает из `action_gates` только `action_type` и `target_ref`).
**Возможное решение:** либо удалить `created_at` как неиспользуемую (дёшево, но теряется аудит), либо начать её использовать осознанно; отдельно — ввести проверку существования и локации цели в `_validate_intent_post` с русскими 400, согласовав с тем, что цель может легально умереть/уйти между постом и действием.

---

## LOW

### Компенсация марками за исчерпанный тираж в боевом пропуске приходит без уведомления
- **Приоритет:** LOW · **Сервис:** battle-pass-service · **Файл:** `services/battle-pass-service/app/crud.py` (`_deliver_item`), вызовы из `activities.py`, `site_themes.py` · **Найдено:** FEAT-277 (ревью 2027-01-01)
- Если наградой БП / активности / подарка темы был предмет с исчерпанным тиражом, игрок получает марки (цена ×2), но не видит сообщения «Этот предмет уже разошёлся по миру — вместо него вы получили N марок» — в отличие от наград заданий и званий фракций. У battle-pass-service нет канала уведомлений (ни RabbitMQ-продюсера, ни pika в зависимостях), поэтому в ревью не исправлено.
- **Что сделать:** либо добавить продюсер `general_notifications` (новая зависимость + `RABBITMQ_URL` в compose), либо вернуть текст в ответах получения награды (claim БП, рулетка, календарь, темы) и показать его тостом на фронте.

### Лорная ошибка: на 3D-столе боя лежит стопка золотых монет
- **Приоритет:** LOW · **Сервис:** frontend · **Файл:** `src/components/pages/BattlePage/Arena3D/TableProps.tsx` (`CoinPile`), `src/components/pages/BattlePage/Arena3D/textures.ts` (`createCoinFaceTexture`) · **Найдено:** FEAT-268 (2026-12-25)
- Деньги в мире — только бумажные «марки», монет нет. В «книгах» дерева навыков монеты плута уже заменены пачкой банкнот (FEAT-268, `ClassProps.tsx` → `Banknotes`); на арене боя монеты остались.
- **Что сделать:** заменить `CoinPile` на пачку банкнот или кошель (можно взять `Banknotes` из `SkillTreeView/Books3D/ClassProps.tsx`).

### Пометка «В пути с …» (FEAT-253) появляется только после первого опроса списка НПС
- **Приоритет:** LOW · **Сервис:** frontend / locations-service · **Файл:** `src/components/pages/LocationPage/LocationPage.tsx` (поллинг `/characters/npcs/by_location`), список `npcs` в деталях локации · **Найдено:** съёмка Технобука (2026-12-21, локалка)
- При открытии локации `location.npcs` берётся из деталей локации, где нет `escorted_by`: у сопровождаемого жителя нет пометки «В пути с …» и видна кнопка «Напасть» (сервер нападение всё равно отклонит 409). Пометка появляется только после первого тика поллинга `NPC_POLL_INTERVAL_MS` (или смены видимости вкладки).
- **Что сделать:** отдавать `escorted_by` и в деталях локации или сразу вызвать `pollNpcs()` при монтировании.

### Причина провала `escort` (FEAT-253) без подписи в журнале
- **Приоритет:** LOW · **Сервис:** frontend · **Файл:** `src/types/quests.ts` (`QuestFailReason`, `QUEST_FAIL_REASON_LABELS`) · **Найдено:** подготовка статьи Технобука id 21 (2026-12-21)
- `quest_failure.REASON_ESCORT = "escort"` (житель погиб при сопровождении) отсутствует в `QUEST_FAIL_REASON_LABELS`, поэтому во вкладке «Проваленные» вместо «Житель погиб» покажется сырое значение (не проверено вживую).
- **Что сделать:** добавить `escort: 'Сопровождаемый житель погиб'` в тип и словарь подписей; не штрафной, как у `world_closed`.

### Флейки-тест `test_houses.py::test_bath_rights_and_a_failed_recovery` (обнаружено на ревью этапа 2 FEAT-249)
- **Приоритет:** LOW · **Сервис:** locations-service (тесты) · **Файл:** `app/tests/test_houses.py` · **Найдено:** ревью этапа 2 FEAT-249 (2026-12-19)
- То же семейство: `test_room_functions_need_the_character_in_that_room` — в полном прогоне FEAT-258 (2026-12-21) один раз упал с 409 «Комната ещё строится», отдельный прогон файла прошёл (74 passed).
- В одном полном прогоне (`-x`, контейнер под нагрузкой: параллельно шёл прогон character-service) упал на AssertionError; отдельно прошёл, и в следующем полном прогоне (6576 passed) тоже прошёл. С зацепками не связан (код домов не трогали). Вероятно, зависит от времени или порядка.
- **Что сделать:** при повторе снять полный вывод assert и проверить зависимость от текущего времени или от границы секунды.

### Флейки-тест `test_quest_branches.py::TestBranchEffect::test_injection_like_answer_text_is_stored_verbatim` (обнаружено в FEAT-249)
- **Приоритет:** LOW · **Сервис:** locations-service (тесты) · **Файл:** `app/tests/stage220_helpers.py` (`history`) · **Найдено:** полный прогон FEAT-249 (2026-12-19)
- В полном прогоне (~40 мин, контейнер под нагрузкой) упал один раз: последняя запись истории оказалась не ответом из диалога (`None` вместо текста). Отдельно и в составе своего файла проходит стабильно (6 прогонов подряд). Вероятная причина: `history` сортирует по `entered_at, id`, а `entered_at` — с точностью до секунды; при переходе через границу секунды порядок записей одного действия может отличаться от ожидаемого. С зацепками FEAT-249 не связан (диалог не вызывает их код, уведомления в тестах выключены).
- **Что сделать:** проверять в тесте запись по `via='dialogue'`, а не последнюю, или сортировать только по `id`.

### `require_private_access` пропускает любой запрос, если `character_id` — НПС (обнаружено на ревью FEAT-246)
- **Приоритет:** LOW · **Сервис:** locations-service · **Найдено:** QA и ревью FEAT-246 (2026-12-18)
- **Где:** `services/locations-service/app/visibility.py` — `can_view_private` (`owner_id is None` → `True`, правило Q6 из FEAT-171) и все эндпоинты с `require_private_access`, в том числе новый `GET /locations/npcs/{npc_id}/capabilities?character_id=`.
- **Описание:** поведение существовало до FEAT-246 и задумано (у НПС нет приватного слоя). Следствие: любой вошедший пользователь может спросить «приватные» чтения от имени НПС (`character_id` = id НПС): квесты, сдачу заданий, личные цены, возможности другого НПС «для этого НПС». Утечки данных игроков нет, но так появляются бессмысленные чтения от имени НПС, и это легко упустить в новом эндпоинте, где важно, чей персонаж.
- **Решение:** в эндпоинтах, где `character_id` должен быть персонажем игрока (capabilities, квесты, turn-ins), отвечать 404/422 на `is_npc = 1`, либо отдельной зависимостью `require_player_character`.

### Тесты battle-service зависят от порядка сбора файлов (обнаружено на ревью FEAT-239)
- **Приоритет:** LOW · **Сервис:** battle-service (только тесты) · **Найдено:** ревью FEAT-239 (2026-12-16)
- **Где:** `services/battle-service/app/tests/test_gated_interactions.py` (модульный уровень: `sys.modules.setdefault("motor"/"aioredis"/"celery", MagicMock())`, подмена `tasks`, `mongo_client`, `*_client`), и все файлы, которые его импортируют (`test_same_account_feat239.py`).
- **Описание:** импорт харнесса подменяет модули в `sys.modules` на MagicMock на всю сессию pytest. Пока он импортируется после `test_battle_fixes` / `test_join_requests` / `test_pvp_*` / `test_redis_state` — всё зелёное; если файл, импортирующий его, назвать раньше по алфавиту (проверено: `test_aa_*.py`), падают 28 тестов этих файлов. Поэтому тест FEAT-239 назван `test_same_account_feat239.py`, а не `test_account_links.py`.
- **Решение:** перенести подмены в фикстуру с `monkeypatch.setitem(sys.modules, ...)` и откатом (или в `conftest.py` единообразно для всех файлов), чтобы порядок сбора не влиял.

### Метка «В бою» у мобов и стай на странице локации никогда не появляется (обнаружено на ревью FEAT-235)
- **Приоритет:** LOW · **Сервисы:** battle-service, character-service · **Найдено:** ревью FEAT-235 (2026-12-15)
- **Где:** `services/battle-service/app/main.py` — `/battles/pack-attack`, `/battles/party/pack-attack` и одиночные атаки мобов; `services/character-service/app/crud.py` — `_recalc_pack_status` и `/characters/internal/active-mob-status/{id}`.
- **Описание:** при старте боя `active_mobs.status` участников остаётся `alive` (battle-service шлёт в character-service только `dead` по итогам боя), поэтому `active_mob_packs.status` тоже не становится `in_battle`. Фронтенд (`EnemiesSection.tsx`) рисует метку «В бою» и блокирует «Напасть» по этому статусу — вживую этого никогда не видно. Двойного нападения нет: battle-service сам отклоняет его по активному бою лидера («Эта стая уже в бою» / «Этот моб уже в бою»). Проверено локально: стая во время боя 422/423 отдавалась со статусом `alive`.
- **Исправление:** ставить `in_battle` участникам при создании боя (и возвращать `alive` при ничьей/побеге), либо считать статус в `get_packs_at_location`/`by_location` по активным боям.

### Редактор титула грузит титул запросом `per_page=1000`, а API принимает максимум 100 (обнаружено в FEAT-233)
- **Сервис:** frontend, `src/api/titles.ts` → `fetchTitle` (вызывается из `components/Admin/TitlesPage/TitleForm.tsx`)
- **Описание:** `GET /characters/admin/titles?per_page=1000` — у эндпоинта `per_page` ограничен `le=100`, поэтому запрос отвечает 422 и форма редактирования существующего титула, вероятно, показывает ошибку вместо данных. Не проверялось вживую. Выбор титула в редакторе заданий и званий (`TitleSelect`) в FEAT-233 уже читает все страницы по 100.
- **Исправление:** читать постранично (как `TitleSelect`) или добавить `GET /characters/admin/titles/{id}`.

### Плитки админки шире маршрутов для трёх разделов (обнаружено в FEAT-232)
- **Сервис:** frontend, `components/Admin/adminPanel/adminSections.ts` (правило перенесено из старого `AdminPage.tsx` без изменений)
- **Описание:** видимость плитки «Заявки» — любое `characters:*`, а маршрут `/requestsPage` требует `characters:approve`; «Стартовые наборы» и «Уровни и опыт» видны по `characters:*`, а маршруты требуют `characters:update`; «Расы» — по `races:*`, маршрут — `races:create`. Пользователь с частью прав видит плитку и упирается в отказ.
- **Решение:** задать этим разделам `permission` в реестре (одна строка на раздел). В FEAT-232 не трогали — задача требовала оставить права как есть.


### Курьерская посылка может не стать краденой, если ответ на выдачу потерялся (locations-service)
- **Приоритет:** LOW · **Сервис:** locations-service · **Найдено:** ревью FEAT-229 (2026-12-14)
- **Где:** `services/locations-service/app/quest_courier.py`, `convert_to_stolen` (первый `UPDATE ... kind = 'stolen'`).
- **Описание:** строка выдачи `kind='issue'` со статусом `pending`/`failed` при штрафном провале подменяется на краденый предмет под тем же ключом `quest_reward:grant:issue:{cq}:{item}`. Если inventory-service на самом деле выдал посылку, но ответ потерялся (таймаут → `failed`), повтор тем же ключом вернёт «уже выполнено» и строка станет `granted` как краденая, а в сумке останется обычная посылка. Дублирования нет, штраф снимается — просто посылка не становится краденой. Нужны одновременно потерянный ответ и провал до любого повтора.
- **Возможное решение:** перед подменой довыдать открытые строки `issue` тем же ключом (`deliver_grants`); если всё ещё не выдано — повторить позже, иначе конвертировать из сумки обычным путём.

### Налёт на караван берёт краденый тюк «с наименьшим id» — редактор предметов теперь может это сдвинуть (character-service)
- **Приоритет:** LOW · **Сервис:** character-service · **Найдено:** ревью FEAT-229 (2026-12-14)
- **Где:** `services/character-service/app/caravan_raid_crud.py` (~495, `SELECT ... WHERE is_stolen = 1 AND bale_group = :g ORDER BY id LIMIT 1`).
- **Описание:** с FEAT-229 галочка «Краденое» правится в редакторе предметов. Если админ пометит краденым старый предмет (id меньше засеянных тюков 1177–1188) в той же группе товаров, налёты на караваны начнут выдавать его вместо тюка этой группы.
- **Возможное решение:** выбирать тюк явно (отдельный флаг/настройка «тюк налёта» на группу) или по известным id из миграции 037.

### Tailwind-класс `border` нигде не рисует рамку: глобальный сброс `* { border: none }` (frontend)
- **Приоритет:** LOW · **Сервис:** frontend · **Найдено:** ревью FEAT-225 (2026-12-13)
- **Где:** `services/frontend/app-chaldea/src/index.css` (~1209, `@layer base { * { padding: 0; margin: 0; border: none; } }`).
- **Проблема:** сброс стоит в том же слое `base`, что и preflight Tailwind, и идёт после него, поэтому `border-style` у всех элементов — `none`. Утилита `border` / `border-white/10` задаёт только ширину и цвет, стиль остаётся `none` — рамка не рисуется. Проверено вживую на `/admin/items`: у 74 элементов с классом `border` ширина рамки 0 (в том числе кнопки ↑/↓ и карточки страниц в редакторе страниц FEAT-225, рамки у полей и плашек в других админках). Рамки, заданные готовыми классами дизайн-системы (`textarea-bordered`, `gold-outline` и т.п.), не страдают.
- **Возможное решение:** убрать `border: none` из сброса (preflight уже ставит `border-width: 0; border-style: solid`) и прогнать визуальную проверку основных страниц — часть элементов, которые сейчас «случайно» без рамки, её получит.

### Доставка предмета по квесту с лимитом времени: срок может истечь во время изъятия предметов (locations-service)
- **Приоритет:** LOW · **Сервис:** locations-service · **Найдено:** ревью FEAT-221 (2026-12-13)
- **Где:** `services/locations-service/app/main.py` `_hand_over_to_npc` (кнопка диалога и, с FEAT-259, фишка «Передать» в посте) → `crud.complete_delivery`.
- **Проблема:** срок и условия провала проверяются до HTTP-изъятия предметов (`_refresh_quests`), а `complete_delivery` статус строки не перечитывает. Если квест провалился (фоновая проверка / истечение) в те секунды, пока inventory-service забирал предметы, цель всё равно отмечается выполненной на уже проваленной строке — предметы потрачены, квест провален. Окно — длительность одного HTTP-вызова; разработчик отметил это как осознанное отступление в задаче #2.
- **Возможное решение:** бронь доставки по аналогии с бронью сдачи (`turn_in_started_at`) или возврат предметов строкой `quest_reward_grants`, если строка к моменту `complete_delivery` уже не `active` (как уже сделано для группового пути в FEAT-221).

### Ключ выдачи денег за квест строится на AUTO_INCREMENT id (locations-service)
- **Где:** `services/locations-service/app/main.py`, `complete_quest` — ключ идемпотентности `quest_reward:cq:{cq_id}` (FEAT-181).
- **Проблема:** журнал экономики переживает таблицу `character_quests`; если её пересоздать (откат миграции 063 и т.п.), id начнутся заново и совпадут со старыми ключами — выплата будет молча считаться уже сделанной.
- **При обычной выкатке не проявляется.** В FEAT-218 остальные ключи квестов переведены на стабильные (UUID / character_id + claim_key / accepted_at); этот оставлен, чтобы не менять формат уже выплаченных ключей.
- **Фикс:** ключ по стабильному значению (например, character_id + quest_id + accepted_at).

### Тесты battle-service: `test_approve_join_request` падает, если перед ним запущен `test_caravan_raid_battle.py` / `test_customs_fight.py` / `test_sea_raid_battle.py`
- **Приоритет:** LOW · **Сервис:** battle-service (только тесты)
- **Файлы:** `services/battle-service/app/tests/test_join_requests.py::TestAdminJoinRequests::test_approve_join_request`, тесты боёв каравана/таможни/морского налёта
- **Описание:** при запуске парой (`pytest tests/test_caravan_raid_battle.py tests/test_join_requests.py`) тест падает на `await load_snapshot(...)` — `TypeError: object MagicMock can't be used in 'await' expression`: какой-то из предыдущих файлов оставляет `main.load_snapshot` подменённым синхронным `MagicMock` (или тест вступления полагается на чужое состояние кэша снимка). Полный прогон `tests/` в алфавитном порядке зелёный, поэтому CI не страдает. Воспроизводится и на коде до FEAT-217.
- **Возможное решение:** в `test_approve_join_request` явно подменять `load_snapshot` / `get_cached_snapshot` через `AsyncMock`, найти утечку патча в файлах налётов.
- **Обнаружено:** FEAT-217, задача #3 (2026-12-06).

### Скрытые страны («Моря») попадают в список «Торговля между странами» в админке экономики
- **Приоритет:** LOW · **Сервис:** character-service (список пар стран для A-«Караваны»), frontend (`EconomyCaravans.tsx`)
- **Описание:** скрытая страна морей (`Countries.is_hidden = 1`, FEAT-213) показывается в списке пар стран как обычная («Мидденгерд ↔ Моря», «Шинзо ↔ Моря» …). Регионов-участников экономики у неё нет, так что открытая пара ни на что не влияет, но список засоряется и вводит админа в заблуждение. Исключить скрытые страны из списка пар (и из счётчика «Открыто пар: N из M»).
- **Обнаружено:** ревью FEAT-215 (2026-11-18).

### Мелочи интерфейса кораблей (FEAT-213)
- **Приоритет:** LOW · **Сервис:** frontend
- `components/pages/LocationPage/ShipDeckHeader.tsx`: после своего поста-посадки шапка палубы не перезагружается сразу, «На борту: N» отстаёт до 30 с (следующий опрос).
- `components/pages/LocationPage/CaptainModal/CaptainModal.tsx` (~66): у пришвартованного корабля `next_port` всегда null, поэтому суффикс « → «порт»» в строке статуса у причала не показывается. Нужен следующий порт из плана в ответе S1/S5 или вывод из `stops`.
- **Обнаружено:** ревью FEAT-213 (2026-11-17).

### Баг: окно победы в налёте пишет «Победитель: <моб>», когда победила сторона охраны каравана
- **Приоритет:** LOW · **Сервис:** frontend (`BattlePage` / окно итогов боя), возможно battle-service (выбор имени победителя)
- **Описание:** при отбитом налёте на караван с охранником-игроком итоговое окно у охранника показывает «Победитель: Бакэзори» (имя моба-охранника), а не сторону/команду игрока. Косметика, на логику наград не влияет.
- **Обнаружено:** ревью FEAT-212 (2026-11-12).

### Долг: удаление района тюрьмы страны посреди срока оставляет заключённого «в пустоте» (FEAT-202, Q5)
**Сервис:** character-service + locations-service
**Файл:** `services/character-service/app/law_facility.py`, `law_crud.jail_out`; `services/locations-service/app/crud.py` (каскадное удаление района)
**Обнаружено:** FEAT-202 (Architect, принято по умолчанию)
**Описание:** снимок `characters.jail_district_id` / `law_jail_terms.district_id` не имеет FK. Если админ удалит район
тюрьмы (его локации удаляются каскадом), у заключённого висит `current_location_id` на несуществующую локацию,
`allowed_location_ids` пустой, ходить некуда. Автоматической обработки нет — помогает освобождение властями
(`POST /characters/admin/law/characters/{id}/release`). Возможное решение: запрет удаления района, назначенного
тюрьмой / с заключёнными, или авто-освобождение.

### Долг: админский перенос заключённого не ограничен тюрьмой (FEAT-202, Q2)
**Сервис:** character-service
**Файл:** `services/character-service/app/main.py` (`POST /characters/admin/{id}/move`)
**Обнаружено:** FEAT-202 (Architect, принято по умолчанию)
**Описание:** staff может перенести заключённого в любую локацию; срок продолжается, а снимок района не меняется —
заключённый окажется вне района и сможет двигаться только в локации района тюрьмы (если они соседние), а
заключённый отделения — никуда до конца срока. Сейчас так задумано (как у отделения в FEAT-198). Альтернатива: отказ или авто-освобождение
при переносе.

### ~~Баг: «Нападение» на NPC с нулевым здоровьем создаёт бой, который никогда не завершается~~ DONE (FEAT-200, 2026-11-04, дубль записи выше: бой против NPC с `current_health <= 0` теперь 409, оживление поднимает HP)
**Сервис:** battle-service (+ character-attributes-service: данные NPC)
**Файл:** `services/battle-service/app/main.py` (`POST /battles/` для `pvp_attack`, `_finalize_battle`)
**Обнаружено:** FEAT-197 (Reviewer, Review #1, 2026-11-04)
**Описание:** на локалке у торговца «Петя» (id 33) `npc_status='alive'`, но `character_attributes.current_health = 0`
(видимо, «воскрешён» сменой статуса без восстановления HP). Нападение создаёт бой, в котором цель уже с 0 HP:
любой ход отвечает 400 «Цель уже повержена», 3D-экран сразу показывает «Вы выиграли», а бой висит `in_progress`
(финализация не вызывается, NPC не умирает). Нужно либо не давать начать бой с целью без HP (или поднимать HP при
`npc_status → alive`), либо финализировать бой, если сторона повержена на старте. Не связано с FEAT-197.

### ~~Баг: прямая ссылка на админ-карточку персонажа открывается пустой~~ DONE (FEAT-200, 2026-11-04, дубль записи выше)
**Сервис:** frontend
**Файл:** `src/components/Admin/CharactersPage/AdminCharacterDetailPage.tsx` (эффект загрузки)
**Обнаружено:** FEAT-197 (Reviewer, Review #1, 2026-11-04)
**Описание:** при открытии `/admin/characters/:id` напрямую (перезагрузка, ссылка) персонаж ищется только в первой
странице списка `fetchAdminCharacters()` (20 шт.); если его там нет — карточка пустая («Персонаж не найден»).
Из списка через поиск открывается нормально. Нужна загрузка персонажа по id. Не связано с FEAT-197.

### Баг: подсказка у края экрана уезжает за границу (3D-медальоны слотов боя)
**Сервис:** frontend
**Файл:** `src/components/CommonComponents/TooltipPortal/TooltipPortal.jsx` (+ `TooltipPortal.module.scss`)
**Обнаружено:** FEAT-189 (Reviewer, Review #2, 2026-11-01)
**Описание:** подсказка центрируется над элементом (`left = центр`, `translateX(-50%)`, `white-space: nowrap`)
и никак не прижимается к границам окна. У 3D-медальонов слотов боя (левый край HUD) подсказка выбранного
навыка обрезается слева: на 2560 px у Кастера левый край подсказки −36 px, срезаны первые буквы «Тип:» и
«Затрата маны». У обычных персонажей обрезка меньше, но тоже есть. На узких экранах будет хуже.
**Решение:** после рендера мерить ширину подсказки и зажимать `left` в `[8, innerWidth − width − 8]`
(или разрешить перенос строк с `max-width`).

### Баг: в профиле список навыков показывает базовую цену, а карточка — цену с учётом уровня
**Сервис:** frontend
**Файл:** `src/components/ProfilePage/SkillsTab/SkillsTab.tsx` (чипы стоимости в списке, `cs.skill?.cost_mana` / `cost_energy`)
**Обнаружено:** FEAT-189 (Reviewer, 2026-10-31)
**Описание:** чипы в списке «Навыки» берут стоимость из базового навыка (`skills.cost_mana`), а карточка
навыка — из разрешённого ранга с перками. Пример: «Энергетический луч» ур. 15 — в списке 30 маны
(у Кастера 27), в карточке 15 (у Кастера 14). Разные числа за одну и ту же вещь путают игрока.
**Решение:** брать стоимость для чипов из resolved-данных (как карточка) или подписать их как «базовая».

### Баг: AoE-навык добивает уже мёртвую цель следующими строками урона
**Сервис:** battle-service
**Файл:** `app/main.py` (`_make_action_core`, цикл строк урона атаки ~3466-3520)
**Обнаружено:** FEAT-189 (Codebase Analyst, 2026-10-31)
**Описание:** список живых врагов `alive_enemies` считается один раз в начале хода (~2742), а цикл
урона навыка не проверяет `hp > 0` у цели перед ударом (в пути предметов такая проверка есть, ~3195).
Если первая строка урона убила цель, вторая строка (или AoE соседа из второй строки) бьёт по трупу:
HP уходит глубже в минус, а `total_damage_dealt` / `total_damage_received` и журнал получают лишние удары.
На исход боя не влияет. **Решение:** пропускать цель с `hp <= 0` в цикле навыка, как в пути предметов.

### Долг: inventory-service читает подкласс персонажа сырым SQL по таблицам skills-service
**Сервис:** inventory-service
**Файл:** `app/equipment_rules.py` (`load_character_scope`, ~строки 124-145)
**Обнаружено:** FEAT-188 (Architect, решение D8, 2026-10-31)
**Описание:** с FEAT-188 у skills-service есть официальный способ узнать подкласс персонажа —
`GET /skills/internal/characters/{id}/subclass` (`X-Internal-Token`). inventory-service по-прежнему сам
джойнит `character_tree_progress` и `tree_nodes` сырым SQL. Правило одно и то же, но живёт в двух местах:
если skills-service поменяет схему узлов или правило выбора подкласса, правила экипировки разойдутся молча.
Переключение отложено осознанно: skills-service сам зовёт inventory `revalidate-equipment` сразу после
`choose_node` / `reset_full`, и обратный вызов внутри того же запроса дал бы цикл и гонку видимости коммита;
к тому же inventory синхронный, а путь экипировки горячий.
**Исправление:** когда понадобится — передавать `subclass_key` в теле `revalidate-equipment` или кэшировать
ответ эндпоинта; сырой SQL убрать.

### Баг: одобрение заявки на вступление в бой регистрирует НПС в автобое по несуществующему пути
**Сервис:** battle-service
**Файл:** `app/main.py` (`admin_approve_join_request`, шаг 8 «Register autobattle if NPC», ~строка 5250)
**Обнаружено:** FEAT-188 (Codebase Analyst, 2026-10-31)
**Описание:** для вступившего НПС вызывается `POST {AUTOBATTLE_SERVICE_URL}/autobattle/register` без `X-Internal-Token`. У
autobattle-service такого пути нет (есть `/register` под JWT и `/internal/register` под internal-токеном, как в
`_assemble_battle`). Ответ не проверяется, исключение только логируется — НПС молча остаётся без ИИ. На практике
заявки подают игроки, поэтому ветка почти мёртвая.
**Исправление:** звать `/internal/register` с `_internal_token_headers()` и проверять статус, как в `_assemble_battle`.

### События регионов: остаточные риски (FEAT-187)
**Сервис:** character-service (`app/econ_tick.py`, `app/economy_events_crud.py`, `app/econ_events.py`)
**Обнаружено:** FEAT-187 (архитектура 3.14, B3/B4). Осознанные ограничения.
**Описание:** (1) Ленты новостей и уведомлений нет; история событий видна только админам, пока газета не добавит
публичного читателя. (2) Монстры от катастроф — позже. (3) Ручной «Пересчитать сейчас» — ещё один шаг расчёта, и
поэтапные дельты стабильности/достатка событий применяются ещё раз (как любой рычаг; броски при этом не делаются).
(4) Изменения населения навсегда; последующее «Заполнить» с «вернуть излишек» может вернуть в эмиссию лишнее из
кошелька уменьшившегося региона. (5) Если календарь (locations-service) недоступен, в этом слоте случаются только
события без сезона. (6) Если шаблон удалён, пока распространяется его событие, новые экземпляры берут длительность
источника. (7) **Ручное событие, которое закончилось раньше первого пересчёта после старта (короткая длительность
или ручной запуск незадолго до конца), так и не применяет разовые эффекты** (запасы/население/расход казны): проход
событий завершает его по часам до транзакции региона, а разовые эффекты применяются только к активным строкам.
Возможное решение — при окончании применять неприменённые разовые эффекты в транзакции региона (или стартовать
такие события только с длительностью ≥ 6 ч). (8) Счётчики событий в списке прогонов выводятся из экземпляров
(в `econ_tick_runs` нет колонок): `events_ended` приблизительный (окончания между стартами соседних прогонов; ручной
старт тоже завершает просроченные экземпляры), `events_failed` — число частей текста ошибки, а не точный счёт.

### Банки: остаточные риски (FEAT-184)
**Сервис:** character-service (`app/economy_bank_crud.py`, `app/econ_bank.py`, `app/econ_tick.py`)
**Обнаружено:** FEAT-184 (архитектура 3.17, B6). Осознанные ограничения, не баги.
**Описание:** (1) Нет уведомлений перед сроком займа и о взыскании долга (нужен notification-service, позже).
(2) Если жители забирают вклады больше, чем у банка есть денег (после сильного кредитования), им выплачивается
частично (`resident_out` ограничен); игроков это не касается — их вклады в отдельном хранилище. (3) Вклады в банке
удалённого региона не приносят процентов, их можно только перевести в другой банк. (4) Получатель перевода по имени
неоднозначен при одинаковых именах (409). (5) Фарм процентов через много персонажей одного пользователя ограничен
только комиссией и ставками. (6) Стартовый капитал, взятый сразу после пополнения казны при «Заполнить регионы»,
опускает казну ниже резерва жалованья (повторный клик «Заполнить» доливает казну снова). (7) Строку `econ_banks`
впервые создают флаг или заливка: два одновременных первых включения одного региона — второе получает 409
«попробуйте ещё раз». (8) Перевод персонажу в момент его удаления может оставить открытый вклад удалённого
персонажа (инвариант книги цел, деньги лежат в хранилище банка; забрать их некому). (9) Кнопка «Забрать» у
созревшего срочного вклада показывает сумму без процента за последний неполный период — выплата на пару марок больше.

### Лавка НПС: остаточные риски игровых потоков (FEAT-183 B4)
**Сервис:** locations-service (`app/main.py`, `buy_from_npc` / `sell_to_npc`; `app/crud.py`)
**Обнаружено:** FEAT-183 (архитектура 3.12, B4).
**Описание:** (1) продажа: если после сбоя зачисления не удался и возврат предмета (inventory и БД недоступны
в пределах миллисекунд), предмет пропадает — пишется `logger.error` с id персонажа/НПС/предмета; возвращается
базовый предмет (заточка проданного теряется). (2) Возврат за несостоявшуюся покупку платит казна места, если касса
НПС уже потрачена тиком (казна может уйти в минус, правило этапа 1); НПС при этом оставляет себе выручку за
невыданный товар. (3) Цены и ставка налога читаются без блокировок — цена может смениться (тик) во время запроса.
(4) Продажа: сбой зачисления, не связанный с деньгами, отвечает 500 «Не удалось завершить продажу» (архитектура
предлагала 409 с текстом про деньги — изменено, чтобы не говорить игроку неправду у обычного торговца). (5)
Комнаты-лавки данжей и аукционисты НПС в модель торговцев не входят.

### Торговцы НПС в тике: остаточные риски (FEAT-183 B6)
**Сервис:** character-service (`app/econ_tick.py`, `app/economy_sim_crud.py`)
**Обнаружено:** FEAT-183 (архитектура 3.4/3.5, B6).
**Описание:** (1) у `econ_tick_runs` нет колонок для торговцев (решение «без миграции»): число регионов с упавшим
шагом торговцев хранится текстом в `error` («торговцы — ошибка в регионах: …») и разбирается обратно для списка
прогонов; при обрезке `error` до 500 символов счётчик занижается. (2) Транзакция региона держит строки лавок и
`characters` его живых торговцев всё время шага (миллисекунды–секунды) — покупка/продажа игрока у этого торговца в
этот момент ждёт. (3) Карта «торговец → регион» строится в начале прогона; торговец, переехавший в другой живой
регион во время прогона, в этом прогоне пропускается (повторная проверка под блокировкой), торгует со следующего.

### Экономика: пересчёт регионов — остаточные риски тика (FEAT-182)
**Сервис:** character-service (`app/econ_tick.py`, `app/econ_scheduler.py`)
**Обнаружено:** FEAT-182 B5 (Backend Dev, 2026-10-29). Осознанные ограничения, не баги.
**Описание:**
- Тик живёт потоком внутри процесса character-service: если сервис лежит весь 6-часовой слот, шаг этого слота
  пропадает (пропуски не догоняются — решение пользователя).
- Упавший посреди работы **ручной** пересчёт не доигрывается: при следующем запуске он закрывается как
  `partial`/`failed` с пометкой «прерван», часть регионов успела сделать лишний шаг, часть — нет. Автоматический
  прогон текущего слота доигрывается (heartbeat старше 10 минут).
- Регион с пустым кошельком жителей, без гранта страны и без излишка в казне застревает в голоде (нет налога → нет
  жалованья); тик пишет об этом WARNING в лог, лечится «Заполнить» или пополнением казны.
- Пока казна региона ниже резерва (7 дней налога), жалованье = 0 и кошелёк жителей медленно тает (≈ налог за тик);
  так задумано в B4 (сначала копится резерв), но около недели после «Заполнить» (без гранта страны) кошельки только убывают.
- Нет сезонных модификаторов производства (обмен товарами между регионами закрыт караванами FEAT-192); `econ_operations`
  прирастает примерно на 4 × число регионов операций в сутки.

### Долг: ключ идемпотентности add_rewards не защищает награды без золота (FEAT-181)
**Сервис:** character-service (`POST /characters/{id}/add_rewards`), battle-pass-service (`_deliver_gold_xp`)
**Обнаружено:** FEAT-181 Q1 (2026-10-29).
**Описание:** повтор узнаётся по операции в `econ_operations`, а её пишет только проводка с золотом. Награда
только с опытом и тем же `idempotency_key` при повторе начислит опыт ещё раз. Для боевого пропуска это
случай «награда доставлена, но ответ потерян» — редкий; раньше идемпотентности не было вовсе, так что это не
регрессия. Исправление: отдельная запись ключа (например, таблица выданных наград) и для наград без золота.

### Долг: «позвать на локацию» (tag-player) не проверяет блокировку адресата
**Сервис:** locations-service (`POST /locations/{id}/tag-player`)
**Обнаружено:** FEAT-175 (2026-10-22).
**Описание:** адресат — пользователь, а не персонаж, и вызов только шлёт уведомление (никого не
перемещает). Отправитель в подземелье/без сознания получает 409, а позвать того, кто сейчас в
подземелье, можно — он просто не сможет прийти. Если появится настоящий призыв персонажа, нужна
проверка блокировки цели.

### Долг: редкая гонка «бой создан, ход откатился» в подземелье
**Сервис:** dungeon-service (`gameplay._move_to_room`)
**Обнаружено:** FEAT-175 (2026-10-22).
**Описание:** выносливость проверяется у всех заранее, но списывается после создания боя. Если
между проверкой и списанием выносливость у кого-то кончится (другое действие персонажа), ход
откатится, а бой в battle-service уже существует без привязки к сессии (колбэк будет проигнорирован,
мобы останутся скрытыми `spawn_type=dungeon`, бой завершится по таймауту хода). Практически недостижимо: персонаж заблокирован в забеге.

### Тесты: `test_feat171_predicate_parity.py` в locations-service не запускается — 36 падений
**Сервис:** locations-service
**Файлы:** `services/locations-service/app/tests/test_feat171_predicate_parity.py`
**Обнаружено:** прогон тестов при работе над категориями уведомлений (2026-10-22)
**Приоритет:** LOW
**Описание:** все 36 тестов файла падают с «async def functions are not natively supported»: в контейнере стоит pytest-asyncio 1.4.0, но async-тесты этого файла им не подхватываются (нет маркера / режима `asyncio_mode`). Остальные 1463 теста сервиса проходят. Падения были и до правок уведомлений — правка затрагивала только `rabbitmq_publisher.py`.
**Возможное решение:** добавить `pytestmark = pytest.mark.asyncio` в файл или `asyncio_mode = auto` в конфиг pytest сервиса и проверить, что тесты проходят по существу.

### Баг: в части админок `endurance` подписан как «Выносливость», хотя это «Живучесть»
**Сервис:** frontend
**Файлы:** `components/Admin/CharactersPage/tabs/AttributesTab.tsx:52`, `components/Admin/DungeonsPage/editor/PropertyPanel.tsx:32`, `components/Admin/MobsPage/AdminMobTemplateForm.tsx:22`, `components/Admin/PerksPage/PerkForm.tsx:89`, `components/Admin/TitlesPage/TitleForm.tsx:58`, `components/AdminNpcsPage/NpcEquipmentEditor.tsx:211`
**Обнаружено:** аудит боевых эффектов (2026-10-16)
**Приоритет:** LOW
**Описание:** в игре `endurance` — «Живучесть» (от неё считается сопротивление эффектам), а «Выносливость» — ресурс `stamina`. Редактор рас (`StatPresetEditor.tsx`), `MobStatsEditor.tsx` и вторая подпись в `PerkForm.tsx:131` называют поле правильно, а перечисленные места — «Выносливость». Админ видит два поля с одним именем и путает их.
**Возможное решение:** заменить подпись `endurance` на «Живучесть» в перечисленных местах (и `endurance_modifier` → «Живучесть» в редакторе экипировки NPC).

### Долг: `GET /battles/character/{id}/in-battle` описан как внутренний, но лежит вне `/internal/`
**Сервис:** battle-service
**Файл:** `services/battle-service/app/main.py:3588` (`check_character_in_battle`)
**Обнаружено:** FEAT-171 (Reviewer, review #1, 2026-09-19)
**Приоритет:** LOW
**Описание:** в докстроке написано «no auth — internal», но путь не под `/battles/internal/`, поэтому nginx его не режет и анонимный запрос отвечает `{"in_battle": true, "battle_id": N}` по любому `character_id`. Сам по себе это слабый сигнал (участие в бою и так видно в локации), но он даёт готовый перебор: по `character_id` узнаётся `battle_id`.
**Почему не исправлено в FEAT-171:** задача #24 закрывала логи боя; у `in-battle` другой набор вызывающих (его читает фронтенд перед PvP-вызовом), и перенос пути под `/internal/` — ломающее изменение контракта, а не фикс по ревью.
**Возможное решение:** либо перенести во внутренний двойник и оставить фронтенду версию с JWT, либо просто повесить `Depends(get_current_user_via_http)` — гость этот маршрут не использует.

### Долг: мёртвая константа `DURABILITY_SLOT_TYPES`
**Сервис:** inventory-service (`app/crud.py`, константа `DURABILITY_SLOT_TYPES`)
**Обнаружено:** FEAT-165 (Backend Dev, 2026-09-18).
**Описание:** константа `{'head', 'body', 'cloak', 'main_weapon', 'additional_weapons'}` нигде не используется (прочность решается по `items.max_durability > 0`). Имена `main_weapon`/`additional_weapons` — это типы слотов экипировки (они существуют), но не типы предметов (после миграции 019 оружие — `weapon`), поэтому любой, кто начнёт сверять с ней `item_type`, получит тихо неверный результат.
**Возможное решение:** удалить константу или переименовать и перевести на типы предметов (`weapon`), если она понадобится.

### Баг: удаление предмета, который лежит у кого-то в инвентаре, падает с 500
**Сервис:** inventory-service (`services/inventory-service/app/main.py`, `DELETE /inventory/items/{item_id}`, `delete_item`)
**Обнаружено:** FEAT-164 (Reviewer, 2026-09-17), вживую на dev-стеке.
**Описание:** эндпоинт делает `db.delete(item)` + `commit()` без проверок и без обработки ошибок. Если на предмет ссылается `character_inventory` (FK `character_inventory_ibfk_1`, без `ON DELETE`), MySQL отклоняет удаление, и админ получает 500 вместо понятного сообщения. Докстринг сам упоминает, что проверки «можно добавить».
**Что сделать:** перед удалением проверять ссылки (инвентари, слоты, рецепты, лавки, аукцион) и возвращать 409 с русским текстом («Предмет используется: …»), либо ловить `IntegrityError` → 409.

### Долг: два теста конкурентности `refund_stamina` не запускаются нигде
**Сервис:** character-attributes-service (`services/character-attributes-service/app/tests/test_refund_stamina.py:207`, `:265`, класс `TestRefundStaminaConcurrency`)
**Обнаружено:** FEAT-164 (QA, 2026-09-17).
**Описание:** оба теста помечены `skipif(dialect == 'sqlite')` с пояснением «the test runs in CI» / «Verified on MySQL CI». Но движок в файле жёстко задан как SQLite, а в CI (`.github/workflows/ci.yml`) MySQL нет — условие пропуска истинно всегда, и тесты не выполняются ни локально, ни в CI. Гарантию сериализации `with_for_update()` в `refund_stamina` на деле ничего не проверяет, а текст причины вводит в заблуждение.
**Что сделать:** либо поднять MySQL-сервис в CI и гонять эти тесты на нём, либо переписать причину пропуска честно (и/или проверять наличие `FOR UPDATE` в сгенерированном SQL).

### Долг: dungeon-service не печатает итоговую строку pytest
**Сервис:** dungeon-service (`services/dungeon-service/app/tests/`)
**Обнаружено:** Reviewer, FEAT-169 (2026-09-20).
**Приоритет:** LOW
**Описание:** прогон `pytest tests/ -q` выводит только точки прогресса, без строки `N passed` — терминальный репортёр чем-то подавлен. **Причина найдена (FEAT-175):** `pytest_sessionfinish` в `conftest.py` делает `os._exit` до вывода итогов (иначе процесс виснет на пулах aiomysql). Временный обход: `PYTEST_NO_FORCE_EXIT=1` (отчёт печатается, процесс может не выйти — запускать с `timeout`), либо `-v | grep -c PASSED`. Результат можно оценить только по коду возврата, из-за чего в логах фичи прогон фиксируется как «exit 0 (135)» вместо числа тестов, а скрипты, ищущие `passed`/`failed`, считают сюиту пустой.
**Что сделать:** найти подавление в `conftest.py` / `pytest.ini` сервиса и вернуть обычный вывод.

### Долг: шаблон свипа по исходникам с фиксированным окном может не заметить потерянный заголовок
**Сервисы:** party-service, locations-service, character-service, battle-pass-service, skills-service
**Файлы:** `party-service/app/tests/test_internal_headers.py:149` (±400), `locations-service/app/tests/test_internal_headers.py:175` (−200/+700), `character-service/app/tests/test_internal_headers.py:308`, `:342`, `battle-pass-service/app/tests/test_internal_headers.py:189`, `skills-service/app/tests/test_internal_headers.py:208`
**Обнаружено:** QA и Reviewer, FEAT-169 (2026-09-20). Наследие шаблона FEAT-167.
**Приоритет:** LOW
**Описание:** свип ищет `_internal_token_headers()` в окне фиксированной длины вокруг URL-литерала. Окно перетекает в соседнюю функцию и видит её хелпер, поэтому потерянный заголовок может остаться незамеченным. FEAT-169 исправил окно в новых свипах (обрезка по первой пустой строке), но перечисленные выше остались со старым шаблоном.
**Почему сейчас не горит:** мутационная проверка Reviewer'а (26 вызовов, FEAT-169) показала, что каждый вызов дополнительно закрыт поведенческим тестом на значение заголовка — ни один не держится на свипе одном.
**Что сделать:** перевести все свипы на разбор по скобкам, как в `inventory-service/app/tests/test_outgoing_internal_headers.py:137`.

### Долг: в локальной БД нет ни одного предмета-еды — сценарий eat-food нельзя проверить живьём
**Сервисы:** inventory-service, character-attributes-service (тестовые данные)
**Обнаружено:** Reviewer, FEAT-169 (2026-09-20).
**Приоритет:** LOW
**Описание:** `SELECT * FROM items WHERE is_food=1` возвращает пустой набор, поэтому маршрут `POST /inventory/{id}/eat-food` и вся механика сытости (FEAT-164/168) не проверяются кликом в локальной среде — только юнит-тестами и прямым вызовом внутреннего маршрута сытости.
**Что сделать:** добавить пару предметов-еды в сид или в инструкцию по локальной подготовке данных.

### Хрупкость теста: `test_approve_join_request` в battle-service падает, если перед ним выполнен `test_finalize_extraction.py`
**Сервис:** battle-service (`services/battle-service/app/tests/test_join_requests.py::TestAdminJoinRequests::test_approve_join_request`, `tests/_feat163_harness.py::patch_main`)
**Обнаружено:** FEAT-164 (QA, 2026-09-17). Воспроизводится и на чистом `HEAD`: `pytest tests/test_finalize_extraction.py tests/test_join_requests.py` → `TypeError: object MagicMock can't be used in 'await' expression`.
**Описание:** модули тестов подменяют `sys.modules` (`redis_state`, `battle_engine` и т.д.) MagicMock-ами, а харнесс FEAT-163 перепривязывает атрибуты `main`; при таком порядке файлов что-то из этого остаётся синхронным MagicMock там, где `admin_approve_join_request` делает `await`. В полном прогоне (алфавитный порядок) тест зелёный, поэтому CI не страдает — но случайный порядок (`pytest-randomly`, `-k`, выборочный запуск) даст ложное падение.
**Что сделать:** изолировать подмены модулей (фикстура с `monkeypatch.setitem(sys.modules, ...)` + восстановление) вместо глобальных `sys.modules[...] = MagicMock()` при импорте.

### Долг: при срабатывании `maxEditLength` jsdiff молотит ~30 секунд, блокируя вкладку, и только потом сдаётся
**Сервис:** frontend (`services/frontend/app-chaldea/src/components/pages/LocationPage/PostVersionHistoryModal.tsx:55`, `:111-117`)
**Обнаружено:** FEAT-160 (Frontend Dev — наблюдение; подтверждено Reviewer 2026-09-14 замером внутри контейнера `frontend`).
**Описание:** `DIFF_MAX_EDIT_LENGTH = 20000` ограничивает **ответ**, а не **ожидание**. jsdiff O(ND) доходит до порога и только тогда возвращает `undefined`; поток при этом занят. Замер (node внутри контейнера, реальный модуль `diff@9` + `Intl.Segmenter('ru')`): 1500 слов / 14 748 символов — 415 мс; 6000 слов / 59 205 символов — 6,6 с; 12 000 слов / 118 570 символов — **30,1 с**, и только после этого `undefined`. Модалка обрабатывает `undefined` корректно (показывает обе версии целиком), но до этого вкладка не отвечает.
**Почему сейчас не горит:** самый длинный пост в базе — 5 597 символов, у прода порядок тот же. Порог на реальных данных недостижим: пара постов максимальной длины считается за сотни миллисекунд. Риск латентный и зависит от того, вырастет ли допустимая длина поста (см. долг про `posts.content` TEXT).
**Возможное решение:** вынести расчёт в Web Worker, либо ограничивать вход по длине текста *до* вызова `diffWords` (например, отказываться от пословного сравнения сразу при > 40 000 символов на сторону) вместо того, чтобы полагаться на `maxEditLength`. Сознательно не правилось в FEAT-160: архитектурное решение 3.2 фиксирует `maxEditLength`, а отход от него — отдельное решение.


### Долг: таблица сервисов в CLAUDE.md п.1 устарела — три живых сервиса не перечислены
**Сервис:** документация (`CLAUDE.md`, раздел 1, «Сервисы и порты»)
**Обнаружено:** FEAT-161 (Architect, раздел 2.2, риск R6; подтверждено Reviewer 2026-09-14 по `docker ps`).
**Описание:** В таблице перечислено 10 backend-сервисов, а в `docker ps` живут ещё три: `dungeon-service`, `battle-pass-service`, `party-service`. Все три имеют собственный код в `services/`, поднимаются обоими compose-файлами и содержат `datetime`-поля в схемах. Агент, который сверяется только с CLAUDE.md, их не увидит и пропустит при любой сквозной правке (ровно это чуть не случилось со списком сервисов в FEAT-161).
**Возможное решение:** дописать три строки в таблицу раздела 1 (порт, путь, особенности) и заодно сверить граф межсервисных зависимостей в разделе 2.

### Долг: CLAUDE.md п.10.7 устарел — locations-service проверяет JWT сам
**Сервис:** документация (`CLAUDE.md`, раздел 10, пункт 7)
**Обнаружено:** FEAT-156 (Architect, 2026-09-13; сначала как «риск» попало в раздел 2 фичи, затем проверено по коду и опровергнуто)
**Описание:** П.10.7 утверждает: «Аутентификация — JWT реализована только в user-service и notification-service. Остальные сервисы не проверяют токены.» Для locations-service это неверно: `services/locations-service/app/auth_http.py:24` определяет `get_current_user_via_http`, которая валидирует Bearer-токен запросом к `user-service GET /users/me`. Зависимость стоит напрямую на **26** маршрутах `main.py` и ещё на **59** через `require_permission(...)` (`auth_http.py:73`), построенный поверх неё. Владелец персонажа сверяется отдельно — `verify_character_ownership` (`main.py:114`).
**Почему это важно:** формулировка уже один раз увела проектирование в сторону — архитектор FEAT-156 начинал с допущения, что для черновиков нужен новый механизм авторизации. Копии `auth_http.py` лежат в 12 сервисах, так что утверждение, скорее всего, устарело шире, чем на один сервис.
**Возможное решение:** перепроверить наличие и применение `auth_http.py` во всех сервисах и переписать п.10.7 по факту. Правка CLAUDE.md в FEAT-156 не делалась намеренно — файл вне области фичи. Фактическое состояние уже описано в `docs/services/locations-service.md` (раздел «Назначение»).

### Долг: прод-база называется `fogdatabase`, а документация говорит `mydatabase`
**Сервис:** документация (`CLAUDE.md` разделы 1 и 2, `docs/ARCHITECTURE.md`)
**Обнаружено:** FEAT-156 (PM, проверка прода 2026-09-13)
**Описание:** И CLAUDE.md, и `docs/ARCHITECTURE.md` называют единую MySQL-базу `mydatabase`. Это имя **локального dev-окружения**; на проде база называется `fogdatabase` — подтверждено прямым запросом к прод-БД при расследовании потерянного поста. Имя MongoDB-базы в `ARCHITECTURE.md` тоже указано как `mydatabase` и на проде не проверялось.
**Чем мешает:** любая инструкция вида «зайди в `mydatabase` и посмотри» на проде не работает, а агент, который поверит документации, решит, что базы нет.
**Возможное решение:** писать в документации оба имени с пометкой, какое из них dev, а какое prod, либо ссылаться на переменную окружения вместо литерала. Проверить заодно и имя базы MongoDB на проде.

### Долг: в миграциях индексы удаляются до таблицы — откат падает на MySQL
**Сервис:** locations-service (и любой другой, где повторят приём)
**Файл:** `app/alembic/versions/031_add_gathering_nodes.py` (в `034_origin_starting_points.py` исправлено в FEAT-155)
**Обнаружено:** FEAT-155 (Reviewer, 2026-09-06). Предсуществующее, не блокирует.
**Описание:** В `downgrade()` вызывается `op.drop_index(...)` **до** `op.drop_table(...)`. Если на индекс опирается внешний ключ, InnoDB отказывает: `(1553, "Cannot drop index '...': needed in a foreign key constraint")`. `drop_table` и так уносит индексы вместе с таблицей, поэтому явные `drop_index` перед ним не нужны и вредны.
**Почему не ловится тестами:** тесты идут на SQLite, который ограничение не проверяет. Дефект виден только при откате на живом MySQL.
**Это третий случай той же природы** в проекте — см. заметку N9 в `features/DONE-FEAT-154-character-creation-overhaul.md` (там порядок мешал снять уникальный индекс) и миграцию `035_origin_drop_map_link` (там внешний ключ искали через `information_schema`).
**Правило на будущее:** в `downgrade()`, удаляющем таблицу целиком, явные `drop_index` не писать. Любую миграцию, трогающую индексы или внешние ключи, прогонять циклом `upgrade → downgrade → upgrade` на живом MySQL, а не только под тестами.

### Долг: подстановочные знаки LIKE не экранируются в публичном лукапе локаций
**Сервис:** locations-service
**Файл:** `app/crud.py:208,213` (`get_locations_lookup`)
**Обнаружено:** FEAT-155 (Backend Dev, 2026-09-06). Предсуществующий, к фиче отношения не имеет.
**Описание:** Пользовательский ввод подставляется в `LIKE '%{q}%'` без экранирования, поэтому запрос `%` возвращает весь список локаций, `_` — любые односимвольные, а локацию с `%` или `_` в названии по этому символу не найти. **Не уязвимость:** параметризация на месте, инъекция не выполняется. Но поиск ведёт себя не так, как ожидает вводящий, и эндпоинт публичный — то есть `%` даёт любому полный список локаций одним запросом.
**Почему просто починить:** в том же модуле уже есть хелпер `_escape_like`, написанный для `search_locations_with_breadcrumbs` в FEAT-155. Правка — две строки: обернуть ввод и добавить `escape=_LIKE_ESCAPE_CHAR`.
**Важно при починке:** символ экранирования — `!`, а не `\`. Обратный слэш является служебным внутри строковых литералов MySQL, и `ESCAPE ''` ведёт себя по-разному на MySQL и SQLite (на котором идут тесты).

### ~~Долг: подстановочные знаки LIKE не экранируются в поиске локаций~~ DONE (FEAT-155)
~~**Сервис:** locations-service~~
~~**Файл:** `app/crud.py` — `search_locations_with_breadcrumbs`~~
~~**Исправлено в FEAT-155** (до выката, код был новый): `q` проходит через `_escape_like()` — экранируются `%`, `_` и сам символ экранирования, а к `LIKE` добавлен `ESCAPE '!'`. Символ `!` выбран вместо обратного слэша, потому что слэш сам является escape-символом внутри строковых литералов MySQL, а `!` одинаково буквален и в MySQL, и в SQLite (на котором идут тесты). Тест `test_like_wildcards_are_not_escaped` переписан в `test_like_wildcards_are_treated_as_literal_characters`, рядом добавлен позитивный случай `test_a_name_containing_a_wildcard_is_findable_by_it`.~~

### Баг: прямая ссылка на `/characters/list` и `/rules/*` отдаёт сырой JSON вместо страницы
**Сервис:** api-gateway (nginx), frontend
**Файлы:** `docker/api-gateway/nginx.conf`, `docker/api-gateway/nginx.prod.conf`, SPA-маршруты в `src/components/App/App.tsx`
**Обнаружено:** FEAT-154 (QA, живая проверка в браузере, 2026-09-06)
**Описание:** Nginx направляет `location /characters/` в character-service, а `/rules/` — в locations-service. Но во фронтенде на этих же путях объявлены SPA-маршруты (`/characters/list` — с FEAT-058, `/rules` — с FEAT-024). Внутри приложения переходы работают, потому что роутер меняет URL без запроса к серверу. А вот **обновление страницы, закладка или ссылка, присланная другому игроку**, уходят на сервер и возвращают ответ API — пользователь видит голый JSON вместо интерфейса.
**Почему важно именно сейчас:** FEAT-154 делает `/characters/list` страницей, на которую игроки будут ссылаться друг другу — там теперь паспорта персонажей.
**Возможное решение:** сузить префиксы в nginx до реальных API-путей, либо развести API и SPA по разным префиксам. Правку делать в обоих конфигах.

### Баг: путь к аватару по умолчанию задан относительным и даёт 404
**Сервис:** frontend
**Файлы:** `src/components/pages/AllUsersPage/AllUsersPage.tsx:7`, `src/components/pages/OnlineUsersPage/OnlineUsersPage.tsx:7`
**Обнаружено:** FEAT-154 (QA, живая проверка в браузере, 2026-09-06). Предсуществующий, из FEAT-029.
**Описание:** `const DEFAULT_AVATAR = 'assets/avatars/avatar.png'` — без ведущего слэша, поэтому путь разрешается относительно текущего маршрута. На любой вложенной странице даёт 404 и сломанную картинку. Например с `/characters/list` уходит запрос на `/characters/assets/avatars/avatar.png`.
**Возможное решение:** ведущий слэш.

### Долг: тесты inventory-service зависят от порядка выполнения
**Сервис:** inventory-service
**Файл:** `app/tests/conftest.py:163`
**Обнаружено:** FEAT-154 (Backend Dev, 2026-09-06)
**Описание:** `drop_all` не может отсортировать таблицы из-за циклической зависимости внешних ключей `items` <-> `recipes`, поэтому состояние между тестами подчищается не полностью. При обычном прогоне набор зелёный (466 passed), но если в окружении окажется плагин, перемешивающий порядок тестов (`pytest-randomly`), падает весь `test_items_bulk.py` — около 20 тестов. **На CI не влияет:** такого плагина нет ни в одном `requirements.txt`, проверено. Это скрытая хрупкость, а не сломанный набор.
**Возможное решение:** `use_alter=True` на одном из внешних ключей в цикле, либо пересоздание схемы между тестами вместо `drop_all`.

### Баг: двойной слэш в URL запроса опыта
**Сервис:** character-service
**Файл:** `app/crud.py:683`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** URL собирается как `{ATTRIBUTES_SERVICE_URL}/{id}/experience`, хотя настройка уже заканчивается на `/`. Получается `//`.

### Долг: блокирующий I/O в асинхронном контексте
**Сервисы:** все (12 копий `auth_http.py`), character-service
**Файлы:** `auth_http.py:30` (блокирующий `requests.get` внутри async-зависимости, срабатывает на каждом аутентифицированном запросе), `character-service/app/crud.py:954` (блокирующий `httpx.post`)
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** Блокирующие вызовы внутри event loop подвешивают весь воркер на время запроса. Связано с уже заведённым пунктом про `async def` эндпоинты character-service с синхронной работой с БД.

### Баг: `auth_http` ловит только `ConnectionError`
**Сервисы:** все (12 копий)
**Файл:** `auth_http.py:32`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** Перехватывается только `ConnectionError`. `Timeout` или `SSLError` от user-service всплывают как 500 вместо 503, то есть временная недоступность выглядит как внутренняя ошибка.

### Баг: photo-service на превышение размера файла отдаёт 500 вместо 413 (общий путь)
**Сервис:** photo-service
**Файлы:** `utils.py:60-66` (`convert_to_webp`), все загрузочные эндпоинты `main.py`, кроме `POST /photo/upload_character_request_avatar`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06); уточнено FEAT-154 (DevSecOps, задача #13)
**Описание:** При файле больше 15 МБ `convert_to_webp` поднимает `ValueError`, который перехватывается общим `except Exception` и превращается в 500. Пользователь не понимает, что файл просто слишком большой. Рядом: `validate_image_mime` (`utils.py:25`) доверяет клиентскому `Content-Type` вместо проверки сигнатуры файла.

**Первопричина:** `convert_to_webp` бросает **голый `ValueError`** для трёх разных условий (превышение размера, битое/не-изображение, неподдерживаемый формат). Различить их можно только по тексту исключения — типизированных исключений в `utils.py` нет.

**Что уже сделано (FEAT-154, решение D14, примечание N3):** новый эндпоинт `POST /photo/upload_character_request_avatar` обрабатывает случай **локально** — ловит `ValueError` и отдаёт **413** с русским сообщением при превышении размера и **400** при некорректном изображении. Различение держится на **совпадении подстроки в тексте исключения** — по первопричине выше это единственный доступный способ, и он хрупок: любая правка формулировки в `utils.py` тихо ломает коды ответов.

**Общий путь остался как был** — все остальные загрузочные эндпоинты photo-service по-прежнему отдают 500 на превышение размера.

**Возможное решение:** ввести в `utils.py` типизированные исключения (например `ImageTooLargeError` / `InvalidImageError` вместо голого `ValueError`), перевести на них новый эндпоинт (убрав сопоставление по подстроке) и добавить обработку во все остальные загрузочные эндпоинты.

### Долг: непоследовательный дефолт CORS в prod — 5 сервисов падают на `*`
**Сервисы:** user-service, character-service, character-attributes-service, inventory-service, photo-service
**Файлы:** `docker-compose.yml` (`CORS_ORIGINS: ${CORS_ORIGINS:-*}`), `docker-compose.prod.yml`
**Обнаружено:** FEAT-154 (DevSecOps, задача #12, 2026-09-06)
**Описание:** В `docker-compose.prod.yml` восемь сервисов (locations, skills, battle, autobattle, battle-pass, dungeon, party, notification) переопределяют `CORS_ORIGINS` дефолтом `https://fallofgods.top`. Оставшиеся пять переопределения не имеют и наследуют базовый `${CORS_ORIGINS:-*}`. Проверено через `docker compose -f docker-compose.yml -f docker-compose.prod.yml config`: при незаданном `CORS_ORIGINS` в `.env` на VPS эти пять сервисов в проде поднимаются с `Access-Control-Allow-Origin: *`. Фактическое состояние прода зависит от `.env` на VPS, но сам дефолт непоследователен и небезопасен (CLAUDE.md п.10.6 — origins захардкожены в каждом сервисе отдельно).
**Возможное решение:** привести prod-дефолт к `https://fallofgods.top` для всех сервисов (либо перенести дефолт в один якорь compose), а `*` оставить только dev-конфигу.

### ~~Долг: расхождение документации с кодом~~ DONE (FEAT-154, задача #29)
**Файлы:** `CLAUDE.md` (раздел 7, п.10.4), `character-service/app/main.py`
**Обнаружено:** FEAT-154 (Codebase Analyst, 2026-09-06)
**Описание:** `CLAUDE.md` раздел 7 указывал notification-service и battle-service как сервисы без Alembic — у обоих Alembic есть. `CLAUDE.md` п.10.4 утверждал, что RabbitMQ-консьюмеры закомментированы в character-service, skills-service, inventory-service и character-attributes-service — реально запускаются в трёх из четырёх. Докстринг одобрения заявки ссылался на `SUBRACE_ATTRIBUTES` из `presets.py`, который является мёртвым кодом (реальный источник пресетов — колонка `subraces.stat_preset`).
~~**Исправлено в FEAT-154 (задача #29):** раздел 7 CLAUDE.md перечисляет battle-service (`alembic_version_battle`) и notification-service (`alembic_version_notification`) среди сервисов с Alembic; п.10.4 переписан — консьюмер закомментирован только в character-service, в skills/inventory/character-attributes он поднимается при старте (со ссылками на строки). Докстринг `approve_character_request` переписан по фактическому 13-шаговому флоу и больше не упоминает `SUBRACE_ATTRIBUTES`. `presets.py` помечен как мёртвый код в `docs/services/character-service.md`.~~

### 17. Неиспользуемые зависимости
**Описание:**
- `lightgbm`, `scikit-learn` в autobattle-service — не импортируются
- `credentials/gcs-credentials.json` в photo-service — не используется
**Решение:** Удалить неиспользуемый код и зависимости.

### ~~21. Schema/ORM mismatch: loot_table vs loot_entries in MobTemplateDetailResponse~~ DONE (FEAT-059, Review)
~~**Сервис:** character-service~~
~~**Исправлено в FEAT-059 Review:** Renamed schema field `loot_table` to `loot_entries` in `MobTemplateDetailResponse` and updated frontend TypeScript interface to match.~~

### ~~22. Баг: вражеские эффекты лечат вместо нанесения урона~~ DONE
~~**Сервис:** battle-service~~
~~**Файл:** `services/battle-service/app/buffs.py`~~
~~**Описание:** `apply_new_effects` для enemy-эффектов с положительной magnitude на HP/mana/energy/stamina прибавляла значение (лечила врага) вместо вычитания.~~
~~**Исправлено:** Добавлен параметр `is_enemy` — при `True` положительная magnitude инвертируется для мгновенных атрибутов.~~

### ~~23. Баг: _normalize_effect падает при effect_name без двоеточия~~ DONE
~~**Сервис:** battle-service~~
~~**Файл:** `services/battle-service/app/buffs.py`~~
~~**Описание:** `kind, tail = name.split(":", 1)` падал с `ValueError` если effect_name не содержал `:` (например "Bleeding").~~
~~**Исправлено:** Проверка `len(parts)` перед распаковкой.~~

### ~~24. battle-service skills_client вызывает admin endpoint без авторизации~~ DONE
~~**Сервис:** battle-service~~
~~**Файл:** `services/battle-service/app/skills_client.py`~~
~~**Описание:** `get_rank()` и `character_ranks()` вызывали `/skills/admin/skill_ranks/{id}` (требует JWT), battle-service не отправлял токен → навыки не загружались в бою.~~
~~**Исправлено:** `character_ranks()` использует данные из публичного ответа `/skills/characters/{id}/skills`. `get_rank()` использует новый публичный endpoint `/skills/skill_ranks/{id}`.~~

### ~~25. Баг: dungeon-service тесты не запускаются (from conftest import)~~ DONE (хелперы давно в `tests/helpers.py`, проверено в FEAT-175)
**Сервис:** dungeon-service
**Файлы:** `services/dungeon-service/app/tests/test_admin_crud.py`, `services/dungeon-service/app/tests/test_room_positions.py`
**Описание:** Тесты используют `from conftest import _dungeon_payload, _room_payload` — это не работает, т.к. `tests/__init__.py` существует и conftest не доступен как обычный модуль. pytest обрабатывает conftest.py автоматически, но прямой import невозможен при наличии `__init__.py`. Затрагивает 2 из 5 тестовых файлов.
**Решение:** Удалить `__init__.py` из `tests/`, либо переименовать helper-функции в фикстуры, либо вынести `_dungeon_payload`/`_room_payload` в отдельный модуль `tests/helpers.py`.

### 19. Несогласованность типов participant_id в battle-service
**Сервис:** battle-service
**Описание:** participant_id хранится как string ключ в Redis dict, но используется как int в разных местах кода. Потенциальный `KeyError`.
**Решение:** Унифицировать: всегда приводить к string при работе с Redis state.

### 26. Неиспользуемые константы в ProfilePage/constants.ts (после FEAT-149)
**Сервис:** frontend
**Файл:** `services/frontend/app-chaldea/src/components/ProfilePage/constants.ts` (строки ~98, ~252)
**Описание:** После редизайна профиля (FEAT-149) константы `MIN_GRID_CELLS` (филлеры сетки инвентаря удалены) и `DERIVED_STATS` (DerivedStatsSection перешёл на собственные COMBAT_CARD_LABELS/RESIST_CHIPS) больше нигде не используются.
**Решение:** Удалить обе константы (безопасный dead-code cleanup, отдельным мелким коммитом).

### 28. Мёртвый код удаления accessToken в useNavigateTo.js
**Сервис:** frontend
**Файл:** `services/frontend/app-chaldea/src/hooks/useNavigateTo.js:9`
**Обнаружено:** FEAT-150 (Reviewer, 2026-07-17). Pre-existing, к фиче не относится.
**Описание:** Хук удаляет `accessToken` (но не `refreshToken`) при `navigateTo('/')`. Ни один текущий вызов не передаёт `'/'` (проверено grep), так что ветка — мёртвый код. Однако она нарушает инвариант FEAT-150 «токены удаляются только в `handleAuthFailure()` / `clearTokens()`»: будущий вызов `navigateTo('/')` создаст «полу-logout» (accessToken удалён, refreshToken жив → интерсептор воскресит сессию).
**Решение:** Удалить ветку `if (link === '/')` из хука (заодно мигрировать файл на TS при первой правке логики, правило T3).

### 29. После логина через форму хедер не показывает пользователя до перезагрузки
**Сервис:** frontend
**Файлы:** `services/frontend/app-chaldea/src/components/StartPage/AuthForm/AuthForm.tsx` (навигация после логина), `src/components/CommonComponents/Header/Header.tsx:29-35` (getMe пропускается на первом маунте)
**Обнаружено:** FEAT-150 (Reviewer, 2026-07-17). Pre-existing поведение, воспроизводится и на HEAD до фичи (проверено).
**Описание:** После успешного логина AuthForm делает SPA-переход на `/home` без dispatch(getMe()). Header монтируется заново и пропускает getMe на первом маунте (`isInitialMount`), App.tsx вызывает getMe только при старте приложения. В итоге сразу после логина хедер выглядит «разлогиненным» (нет аватара/меню) до следующей навигации или F5.
**Решение:** Диспатчить `getMe()` после успешного логина в AuthForm (или убрать пропуск первого маунта в Header).

### 30. `PUT /locations/{id}/update` отвечает 500 вместо 404 на несуществующую локацию
**Сервис:** locations-service
**Файлы:** `services/locations-service/app/crud.py` (`update_location`), `app/main.py` (`update_location_route`)
**Обнаружено:** FEAT-154 (Backend Dev, задача #2). Pre-existing, к фиче отношения не имеет.
**Описание:** `crud.update_location` поднимает `HTTPException(404, "Location not found")`, но её же перехватывает собственный `except Exception` и переоборачивает в `HTTP 500 detail=str(e)`. То же самое повторяет `try/except` в обработчике. Клиент вместо «локация не найдена» получает 500. Дополнительно текст 404 на английском (нарушает правило русских сообщений).
**Решение:** Пробрасывать `HTTPException` без перехвата (`except HTTPException: raise` перед общим `except`), перевести сообщение на русский.

### Долг: применение исправления спеллчекера перемонтирует редактор — теряются курсор и история отмен
**Сервис:** frontend
**Файлы:** `services/frontend/app-chaldea/src/components/pages/LocationPage/PostCreateForm.tsx:140-148` (`replaceContent`, бамп `editorKey`), `:266-272` (`handleApplySuggestion`), `services/frontend/app-chaldea/src/components/CommonComponents/WysiwygEditor/WysiwygEditor.tsx:59-63`
**Обнаружено:** FEAT-157 (Architect, 2026-09-13). Предсуществующее (появилось в FEAT-156), не входит ни в один из трёх симптомов фичи.
**Описание:** Любая программная подмена контента (применение исправления правописания, вставка черновика) делается через смену `key` у `WysiwygEditor`. React размонтирует и монтирует редактор заново: позиция курсора теряется, история undo/redo обнуляется, поле проматывается наверх. При правке нескольких слов подряд это заметно.
**Почему не исправлено в FEAT-157:** правильное решение — применять замену транзакцией ProseMirror, а для этого нужно отдать наружу экземпляр `Editor`, то есть менять публичный контракт общего `WysiwygEditor` (`{ content, onChange, enableArchiveLinks }`), которым пользуются несколько страниц. Это отдельный рефакторинг, а не багфикс.
**Возможное решение:** расширить API `WysiwygEditor` императивным методом (`ref` + `replaceRange`/`setContent` через транзакцию), убрать `editorKey` и перевести на него же вставку черновика.

### Баг: палитра `react-colorful` красит текст при простом перетаскивании, без подтверждения
**Сервис:** frontend
**Файл:** `services/frontend/app-chaldea/src/components/CommonComponents/WysiwygEditor/WysiwygEditor.tsx:376`
**Обнаружено:** FEAT-157 (PM/Architect, 2026-09-13). Побочное наблюдение при разборе бага с цветом, отдельной жалобы от игроков не было.
**Описание:** `react-colorful` шлёт `onChange` непрерывно во время перетаскивания, и обработчик сразу применяет цвет к выделению. Достаточно открыть палитру и дёрнуть мышью, чтобы текст оказался покрашен — в том числе в белый `rgb(255,255,255)`, так как текущий цвет читается как `editor.getAttributes("textStyle").color || "#ffffff"`. Игрок получает цвет, который «не выбирал», а на обычном тексте это ещё и лишний `<span>` в HTML поста.
**Возможное решение:** применять цвет по `onMouseUp`/`onTouchEnd` (или по кнопке «Применить»), а во время перетаскивания показывать только превью; не подставлять `#ffffff` как «текущий цвет», если у выделения цвета нет.

### Долг: смещения спеллчекера ломаются на суррогатных парах (эмодзи)
**Сервис:** frontend
**Файл:** `services/frontend/app-chaldea/src/api/spellcheck.ts` (`htmlToSpellText` / `replaceWordInHtml`)
**Обнаружено:** FEAT-157 (Architect, 2026-09-13). Осознанно принятое ограничение, зафиксировано в разделе 3.3 фичи.
**Описание:** Яндекс.Спеллер возвращает `pos`/`len` в кодовых единицах UTF-16, что совпадает с индексами JS-строк для всей кириллицы и латиницы. Текст с суррогатными парами (эмодзи, редкие символы вне BMP) может дать смещение, не совпадающее с индексом в нашей модели, и исправление применится не к тому фрагменту.
**Почему не исправлено:** для ролевых постов случай редкий, а корректная обработка требует отдельной модели индексации по кодовым точкам во всём пути «HTML → текст → замена».
**Возможное решение:** считать индексы по кодовым точкам и переводить их в UTF-16 при сопоставлении с ответом спеллера, либо отклонять применение исправления, если в диапазоне обнаружена суррогатная пара, и показывать русское сообщение.

### Долг: права `gametime:read|update` заводятся миграцией locations-service, а не user-service
**Сервисы:** locations-service (миграция), user-service (владелец RBAC)
**Файл:** `services/locations-service/app/alembic/versions/004_game_time_config.py:45-66`
**Обнаружено:** FEAT-158 (Architect, раздел 3.5; проверено Reviewer 2026-09-13)
**Описание:** Это единственные права в системе, которые регистрируются вне user-service. Работает только потому, что база MySQL общая. Нарушает CLAUDE.md §10.13 («разрешения заводит владелец RBAC») и, что важнее, делает ненадёжной ровно ту проверку, которая поймала бы баг FEAT-158: «сгрепать `user-service/alembic` и получить полный список прав». Guard-тест `services/user-service/tests/test_moderation_permissions.py` вынужден сканировать оба дерева миграций.
**Возможное решение:** перенести регистрацию `gametime:*` в миграцию user-service (идемпотентным SELECT-then-INSERT, чтобы не задеть существующие установки), из миграции 004 убрать.

### Вопрос продукта: модератор не может открыть `/admin/game-time`
**Сервис:** frontend + user-service (RBAC)
**Файл:** `services/locations-service/app/alembic/versions/004_game_time_config.py:56-62`
**Обнаружено:** FEAT-158 (Architect, раздел 3.5)
**Описание:** Права `gametime:read|update` выдаются только роли `admin` (миграция джойнит `roles r WHERE r.name = 'admin'`). Плитка и маршрут согласованы между собой, поэтому визуального «битого» перехода нет — это не дефект, а не заданный продуктовый вопрос: должен ли модератор видеть игровой календарь.
**Возможное решение:** если ответ «да» — двухстрочная миграция, выдающая оба права роли 3.

### Долг: PUT-эндпоинты рассмотрения модерации объявляют полную read-схему, а отдают 7 полей
**Сервис:** locations-service
**Файлы:** `services/locations-service/app/main.py:2221-2238` (`PUT /admin/moderation/deletion-requests/{id}/review`), `services/locations-service/app/main.py:2241-2258` (`PUT /admin/moderation/reports/{id}/review`), `services/locations-service/app/main.py:2283-2303` + `crud.py:3620-3630` (`PUT /admin/moderation/gate-requests/{id}/review`, FEAT-159 — та же картина)
**Обнаружено:** FEAT-158 (Reviewer, 2026-09-13)
**Описание:** Оба хендлера объявлены с `response_model=PostDeletionRequestRead` / `PostReportRead`, но вручную собирают словарь из 7 ключей. Остальные шесть полей (`post_content`, `post_character_id`, `post_location_id`, `post_character_name`, `post_created_at`, `requester_username`) сериализуются как `null`. Живая проверка: `dismiss` жалобы на **живой** пост вернул `{"post_id":153, ..., "post_content":null}` — по правилу фронта `isPostMissing` (`post_id === null || post_content === null`) это читается как «пост удалён», что неправда. Сегодня безвредно: `AdminModerationPage.tsx` игнорирует тело PUT и перезапрашивает очередь. Но контракт в `/openapi.json` обещает то, чего эндпоинт не отдаёт, и любой следующий потребитель, доверившийся телу ответа, отрисует неверное состояние.
**Дополнено FEAT-159 (2026-09-13):** третий эндпоинт рассмотрения — заявки на ретро-гейты — повторил тот же паттерн: `response_model=PostGateRequestRead`, а `crud.review_gate_request` возвращает 9 ключей из 18 (`post_content`, `post_character_name`, `post_location_name`, `post_edited_at`, `requester_username`, `targets_resolved` -> `null` / `{}`). Симптом тот же и так же безвреден сегодня: фронт игнорирует тело PUT и перезапрашивает очередь.
**Возможное решение:** либо объявить отдельную узкую схему `PostModerationDecisionRead` (7 полей; для гейтов — плюс `gates`), либо заполнять тело теми же данными, что и очередь. Чинить стоит все три эндпоинта разом.

### Долг: видимость плитки в админке проверяет модуль, а маршрут — конкретное право
**Сервис:** frontend
**Файлы:** `services/frontend/app-chaldea/src/components/Admin/AdminPage.tsx:82-84` (`hasModuleAccess`), `services/frontend/app-chaldea/src/components/CommonComponents/ProtectedRoute/ProtectedRoute.tsx:56-58` (`hasPermission`)
**Обнаружено:** FEAT-158 (Reviewer, 2026-09-13)
**Описание:** После FEAT-158 обход `role === 'admin'` убран, и обе проверки идут от прав — это закрыло исходный баг. Но остаётся разная гранулярность: плитка показывается при **любом** праве модуля (`module:*`), а маршрут требует конкретное (`moderation:read`, `items:read` и т. д.). Пользователь, которому выдали только `moderation:review` (или только `items:create`), увидит плитку и будет выброшен на `/home` — тот же симптом, что чинила FEAT-158. Сейчас не воспроизводится: ни одна роль не имеет `review` без `read`, а админ получает все права. Риск реализуется при точечной выдаче прав через `user_permissions`.
**Возможное решение:** хранить в `sections[]` рядом с `module` то же самое право, что стоит в `requiredPermission` маршрута, и фильтровать плитки через `hasPermission`.

### Долг: тест «админ получает все разрешения» не читает миграции и новое право не покрывает
**Сервис:** user-service (тесты)
**Файлы:** `services/user-service/tests/test_rbac_permissions.py` (класс `TestAdminAutoPermissions`)
**Обнаружено:** FEAT-160 (QA, 2026-09-14)
**Описание:** CLAUDE.md §10.13 утверждал, что этот тест «обновится автоматически при добавлении новых разрешений». Это неправда: класс работает на собственном синтетическом сиде из 8 разрешений с захардкоженными счётчиками (`len(perms) == 9`, `== 11`) и дерево Alembic-миграций не читает вообще. Новая строка в `permissions`, заведённая миграцией, в него не попадает — покрытие появляется только если разрешение засеяно явно отдельной секцией. На это утверждение уже опёрлись две фичи, заведшие по разрешению (`characters:teleport` — FEAT-162, `posts:history` — FEAT-160); у обеих покрытие есть, но потому что QA засеял их руками, а не потому что тест сам их подхватил. Формулировка в CLAUDE.md исправлена (FEAT-160, T10); сам тест не трогали.
**Возможное решение:** отдельный guard-тест, который сканирует `user-service/alembic/versions/` (и, пока не закрыт долг про разрешения вне user-service, `locations-service/app/alembic/versions/`), собирает полный список `module:action` и проверяет, что `get_effective_permissions` для админа отдаёт их все. Тогда новое разрешение действительно покрывалось бы без ручного сида.


### Долг: `BattleStatus.forfeit` — мёртвое значение перечисления
**Сервис:** battle-service
**Файлы:** `services/battle-service/app/models.py:17`, `services/battle-service/app/alembic/versions/001_initial_baseline.py:32`; читается на `services/battle-service/app/main.py:4072` и `:4391`
**Обнаружено:** FEAT-163 (Backend Dev, задача #15, 2026-09-14)
**Описание:** значение `forfeit` объявлено в ENUM `battles.status`, читается ровно в двух местах — и в обоих означает ровно то же, что `finished` («Бой уже завершён»). **Не присваивается нигде**: `crud.finish_battle` пишет только `finished`, и никакой другой путь тоже. Собственного поведения значение не несёт.
**Почему FEAT-163 сознательно его не задействовала:** факт выбывания — **пер-участниковый**, а не пер-боевой. В командном бою бой не «сдан» вообще: уходит один участник, остальные доигрывают. Значение уровня боя — неверная гранулярность для основного случая. Кроме того, второй терминальный статус потребовал бы аудита всех мест, где `finished` считается *тем самым* терминальным значением (`_make_action_core`, фильтры админского списка, `battle_history`, выборка по локации, фронтенд). Факт выбывания вместо этого живёт в `battle_participants.dropped_out_at` и в Mongo-событии `participant_timed_out`.
**Возможное решение:** отдельной уборкой убрать `forfeit` из перечисления и из двух проверок (миграция ENUM на `battles.status`), либо оставить как есть и задокументировать как защитное чтение. Сейчас безвредно — просто мёртвый код.

### Ограничение: свипер таймаута не видит бой, потерявший запись в ZSET при живом ключе состояния
**Сервис:** battle-service
**Файлы:** `services/battle-service/app/main.py:5225` (`_sweep_due_deadlines`), `:5310` (`_reconcile_stale_battles`)
**Обнаружено:** FEAT-163 (Backend Dev, автор свипера, 2026-09-14). **Это заявленное покрытие проектного решения, а не регрессия** — записано, чтобы его не «переоткрыли» как баг.
**Описание:** свипер ключуется по `battle:deadlines`. Если запись боя из множества пропала, а ключ `battle:{id}:state` ещё жив (например, процесс упал между атомарным `ZREM`-захватом и повторным `ZADD`), проход по дедлайнам такой бой не увидит. Вторая линия — почасовая сверка с MySQL (`_reconcile_stale_battles`) — требует **отсутствия** ключа состояния, поэтому подхватит бой только после того, как ключ истечёт по `BATTLE_STATE_TTL_HOURS` (48 ч). То есть окно есть, но оно ограничено сверху и самолечится.
**Почему так сделано:** второй guard (отсутствие ключа состояния) — именно то, что не даёт сверке уничтожить живой, но тихий бой. Ослабить его = получить ложные срабатывания на здоровых боях.
**Возможное решение, если понадобится:** перевзводить запись в ZSET из ключа состояния — сверять `state["deadline_at"]` живых `in_progress` боёв с содержимым множества и восстанавливать недостающие записи. Отдельной задачей: это уже третий источник истины по дедлайну.

### Баг: notification-service отдаёт английское сообщение об ошибке авторизации
**Сервис:** notification-service
**Файл:** `services/notification-service/app/auth_http.py:50` (`get_current_user_via_http`)
**Обнаружено:** FEAT-171 (Backend Dev, задача #11, 2026-09-19)
**Приоритет:** LOW
**Описание:** при недействительном токене поднимается `HTTPException(401, "Could not validate credentials")` — единственная английская строка такого рода среди сервисов (в остальных «Не удалось подтвердить учётные данные»). Текст видит пользователь: фронтенд показывает `detail` в тосте. Задача FEAT-171 #11 этого не касалась (там закрывалась история чата для гостя, собственное русское сообщение добавлено отдельной зависимостью `require_chat_reader`), поэтому правка вынесена сюда.
**Возможное решение:** заменить строку на русскую; затронет все JWT-маршруты сервиса, поэтому проверить тесты, сверяющие `detail`.

---

### Долг: `GET /locations/{id}/client/details` анонимно принимает чужой `character_id` (побочный эффект записи)
**Сервис:** locations-service
**Файл:** `services/locations-service/app/main.py:1102` (`get_location_client_details`)
**Обнаружено:** FEAT-171 (Backend Dev, задача #22 — фикс по ревью, 2026-09-20)
**Приоритет:** LOW
**Описание:** маршрут публичный намеренно (страница локации открыта гостю), и ничего персонального в ответе нет. Но `character_id` из query уходит в `crud.finalize_due_sessions(session, character_id=...)` — то есть аноним может назвать чужого персонажа и **ускорить закрытие его просроченных сессий добычи**. Приватных чисел это не раскрывает (ответ от `character_id` не зависит), и операция идемпотентна — закрываются только сессии с `complete_at <= NOW()`, которые и так закрылись бы при следующем чтении владельцем. Поэтому в фикс по ревью не включено: гейт владельца здесь отнял бы у гостя страницу локации целиком.
**Возможное решение:** учитывать `character_id` только для авторизованного владельца (`get_optional_user` на маршруте уже есть), для остальных — общая ветка «финализировать все просроченные», она и так реализована при `character_id is None`.

---

### ~~Баг: locations-service оставляет висящие открытые транзакции после быстрого перемещения~~ DONE (2026-11-05)
**Сервис:** locations-service
**Файл:** `services/locations-service/app/main.py` (`quick_move` и/или вызываемые из него обратные запросы — точное место не установлено)
**Обнаружено:** FEAT-202 (Reviewer, задача #8, 2026-11-05)
**Приоритет:** LOW
**Описание:** при живой проверке в MySQL остались три соединения locations-service в состоянии `Sleep` с **открытой** InnoDB-транзакцией (`information_schema.innodb_trx`), начатые ровно в моменты трёх быстрых перемещений (`POST /locations/{id}/quick_move`; два из них со встречей со стражей, одно — внутри тюрьмы). Пост с перемещением (`move_and_post`) такого не оставлял. Висящая транзакция держит metadata lock: `DROP DATABASE` при восстановлении дампа ждал её бесконечно (пришлось `KILL`), а на проде так же заблокировалось бы любое `ALTER TABLE` миграции. В логах locations-service и раньше встречались `SAWarning: The garbage collector is trying to clean up non-checked-in connection` — похоже на ту же утечку соединения, то есть проблема, скорее всего, старше FEAT-202 (у `quick_move` в FEAT-202 поменялась только проверка блокировки, сессия по-прежнему из `get_db`).
**Причина и исправление:** фоновая задача `_auto_progress_quest` получала сессию запроса, но запускается уже после того, как `get_db` её закрыл. Чтения квестов снова открывали соединение, а коммит был только при продвижении квеста — иначе соединение оставалось `Sleep` с открытой транзакцией (касалось и постов, и перемещения с постом, не только быстрого). Теперь задача открывает и закрывает свою сессию (`main._auto_progress_quest`). Проверено вживую: старый путь — 1 висящая транзакция, новый — 0. Тест: `tests/test_quest_progress_session.py`.

---

### Аудит выдач ГМа: гонка «принять» и «отказаться» в двух вкладках
**Сервис:** locations-service
**Файл:** `services/locations-service/app/quest_assign.py` (`mark_accepted`)
**Обнаружено:** FEAT-224 (Reviewer, 2026-12-13)
**Приоритет:** LOW
**Описание:** `mark_accepted` переводит в `accepted` только строки `offered`/`revoked`. Если игрок отклонил предложение в одной вкладке, пока в другой шло принятие того же предложения, задание берётся, а строка в `quest_assignments` остаётся `declined`. На игру не влияет — расходится только журнал выдач в админке.
**Возможное решение:** блокировать строку выдачи (`SELECT … FOR UPDATE`) на время принятия и отказа или разрешить `declined → accepted` в `mark_accepted`.

---

## GLOBAL TASKS (стратегические задачи)

Крупные задачи по улучшению проекта. Каждая может быть разбита на подзадачи.

### T1. Frontend: переход на Tailwind CSS
**Сервис:** frontend
**Статус:** TODO
**Описание:** Заменить текущий подход к стилям (SCSS/CSS-файлы, inline-стили) на Tailwind CSS. Цель — унифицировать стилизацию, избавиться от разрозненных CSS-файлов, ускорить вёрстку.
**Стратегия: органическая миграция.** Не переписывать всё разом. Вместо этого:
- **Новые компоненты/страницы** — сразу писать на Tailwind, без создания CSS/SCSS-файлов.
- **Изменение существующего компонента** — если задача затрагивает стили компонента, мигрировать весь компонент на Tailwind в том же PR. Удалить старый CSS/SCSS-файл после миграции.
- **Задача не касается стилей** — не трогать стили, оставить как есть.

Таким образом проект постепенно перейдёт на Tailwind без выделения отдельного спринта на миграцию.
**Первый шаг (обязательный перед любой работой по T1):**
- Установить и настроить Tailwind CSS + PostCSS в Vite-проекте
- Настроить `tailwind.config.js` с кастомной цветовой палеттой и шрифтами проекта
- Убедиться, что Tailwind и старые SCSS сосуществуют без конфликтов
**Правила:**
- Не смешивать миграцию стилей с изменениями логики/функциональности — если задача требует и то и другое, делать два коммита.
- Сохранять визуальную идентичность — внешний вид компонента не должен меняться при миграции.
- Перед удалением CSS/SCSS-файла убедиться, что он не импортируется в других компонентах.

### T2. Backend: добавить Alembic во все сервисы
**Сервисы:** все backend-сервисы
**Статус:** DONE (9/9 сервисов с собственными таблицами готовы; проверено в FEAT-154, задача #29)
**Описание:** Цель — единообразное управление схемой БД через Alembic во всех сервисах с автоматическим запуском миграций при старте контейнера.

**Сервисы с Alembic (DONE — auto-migration при старте):**
- user-service — `alembic_version_user` (sync)
- character-attributes-service — `alembic_version_char_attrs` (sync)
- skills-service — `alembic_version_skills` (async)
- locations-service — `alembic_version_locations` (async)
- character-service — `alembic_version_character` (sync)
- inventory-service — `alembic_version_inventory` (sync)
- photo-service — `alembic_version_photo` (sync, mirror models, no own migrations)
- battle-service — `alembic_version_battle` (async) — added in FEAT-059
- notification-service — `alembic_version_notification` (sync)

**Сервисы без Alembic:** нет. autobattle-service своих таблиц не имеет — миграции ему не нужны.

**Стратегия: органическое добавление.** Не делать за раз. Вместо этого:
- **Работа в сервисе без Alembic** — добавить Alembic в рамках текущей задачи: инициализировать, создать initial-миграцию по существующим моделям, добавить `alembic` в `requirements.txt`.
- **Изменение схемы БД в сервисе с Alembic** — создать миграцию через `alembic revision --autogenerate`.
- **Задача не затрагивает БД** — не трогать.
**Правила:**
- **При добавлении Alembic в сервис** — настроить автоматический запуск миграций при старте контейнера: в Dockerfile CMD добавить `alembic upgrade head && uvicorn ...` (fail-fast — если миграция падает, сервис не стартует).
- **Каждый сервис должен использовать уникальное имя `version_table`** в `env.py` (например `alembic_version_user`, `alembic_version_photo`) для избежания коллизий в общей БД.
- **`create_all()` удалить** при добавлении Alembic — схемой БД управляет только Alembic.
- Initial-миграция должна точно соответствовать текущей схеме — не менять таблицы, типы, constraints.
- Для async-сервисов (battle-service) использовать async-конфигурацию Alembic (`run_async`).
- Не удалять SQL-бэкап из `docker/mysql/` — он останется как fallback.
- Добавление Alembic — отдельный коммит от основной задачи.

### T3. Frontend: переход с JavaScript на TypeScript (`.jsx` → `.tsx`)
**Сервис:** frontend
**Статус:** TODO
**Описание:** Сейчас весь фронтенд написан на JS (`.jsx`). Цель — постепенно перевести на TypeScript для типобезопасности, автодополнения и уменьшения runtime-ошибок.
**Стратегия: органическая миграция.** Не переписывать всё разом. Вместо этого:
- **Новые компоненты/файлы** — сразу писать на TypeScript (`.tsx` / `.ts`).
- **Изменение существующего файла** — если задача затрагивает логику компонента, мигрировать его на TypeScript в том же PR. Переименовать `.jsx` -> `.tsx` / `.js` -> `.ts`, добавить типы.
- **Задача не касается логики файла** — не трогать, оставить как есть.
**Первый шаг (обязательный перед любой работой по T3):**
- Убедиться, что `tsconfig.json` настроен в проекте (Vite поддерживает TS из коробки)
- Установить `typescript` и `@types/react`, `@types/react-dom` в devDependencies
- Настроить strict mode постепенно (начать с `"strict": false`, ужесточать позже)
- Убедиться, что `.tsx` и `.jsx` файлы сосуществуют без конфликтов
**Правила:**
- Миграция файла на TS — отдельный коммит от изменений логики.
- Не использовать `any` без явной причины. Если тип неизвестен — оставить `// TODO: type this` и использовать `unknown`.
- Для API-ответов создавать интерфейсы в отдельных файлах (`types/` или рядом с компонентом).
- Redux slices: типизировать state, action payloads, selectors.

### T4. Backend: органическое покрытие тестами (pytest)
**Сервисы:** все backend-сервисы
**Статус:** TODO
**Описание:** Сейчас тестов почти нет (тесты в character-service исправлены в FEAT-011). Цель — постепенно покрыть бекенд unit и integration тестами через pytest.
**Стратегия: органическое покрытие.** Не писать тесты для всего разом. Вместо этого:
- **Новая фича** → тесты обязательны для всех новых/изменённых эндпоинтов и CRUD-логики.
- **Изменение существующего кода** → покрыть тестами изменённую логику.
- **Код не менялся** → не трогать.
- **Фронтенд НЕ тестируем** — только backend Python-код.
**Правила:**
- Тесты размещаются в `services/<service>/app/tests/`.
- Фикстуры — в `conftest.py` (SQLite in-memory для тестов, override `get_db()`).
- Межсервисные HTTP-вызовы всегда мокать (`unittest.mock.patch`).
- Reviewer запускает `pytest` в затронутых сервисах как часть review-чеклиста.
- `pytest` добавлять в `requirements.txt` при первой работе с тестами в сервисе.

### T5. Frontend: адаптивность под мобильные устройства
**Сервис:** frontend
**Статус:** TODO
**Описание:** Сейчас почти ничего не адаптировано под мобильные устройства. Цель — постепенно сделать весь фронтенд рабочим на экранах 360px+.
**Стратегия: органическая адаптация.** Не переделывать всё разом. Вместо этого:
- **Новые компоненты/страницы** — сразу делать адаптивными.
- **Изменение стилей существующего компонента** — если задача затрагивает стили компонента, добавить адаптивность в том же PR.
- **Задача не касается стилей** — не трогать, оставить как есть.
**Правила:**
- Главное: всё должно помещаться и работать на экране 360px+. Контент не должен выходить за viewport.
- Навигация: должна быть доступна на мобильных (бургер-меню, сворачиваемые панели).
- Формы: поля ввода и кнопки удобны для touch.
- Изображения: масштабируются, не выходят за viewport.
- Таблицы: на мобильных либо горизонтальный скролл, либо переформатирование в карточки.
- Использовать Tailwind responsive breakpoints: `sm:`, `md:`, `lg:`, `xl:`.
- Не ломать десктопную версию при добавлении адаптивности.

---

## Статистика

| Приоритет | Количество |
|-----------|-----------|
| CRITICAL | 1 |
| HIGH | 10 |
| MEDIUM | 23 |
| LOW | 41 |
| **Итого** | **75** |

_Пересчитано 2026-09-14 (FEAT-163): таблица разошлась с содержимым файла — считаются только
незакрытые записи (`###`-заголовки без зачёркивания) в секциях CRITICAL/HIGH/MEDIUM/LOW._
