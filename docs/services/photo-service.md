# photo-service

**Порт:** 8001
**Технологии:** FastAPI, PyMySQL (raw SQL), boto3 (S3), Pillow (обработка изображений)
**Путь:** `/home/dudka/chaldea/services/photo-service/`

## Назначение

Загрузка, обработка и хранение изображений для всех сущностей системы: аватары пользователей и персонажей, карты, изображения локаций, навыков, предметов.

## Структура файлов

```
photo-service/
├── main.py          # FastAPI app, 13 эндпоинтов (251 строка)
├── crud.py          # SQL-операции через PyMySQL DictCursor (207 строк)
├── utils.py         # S3, конвертация изображений (131 строка)
├── requirements.txt
├── credentials/     # GCS credentials (не используется)
└── media/maps/      # Локальные файлы (legacy?)
```

## API Endpoints (13 штук)

| Метод | Путь | Описание |
|-------|------|----------|
| POST | `/photo/change_user_avatar_photo` | Загрузить/обновить аватар пользователя |
| DELETE | `/photo/delete_user_avatar_photo` | Удалить аватар пользователя |
| POST | `/photo/change_character_avatar_photo` | Загрузить аватар персонажа |
| POST | `/photo/character_avatar_preview` | Превью аватара персонажа |
| POST | `/photo/user_avatar_preview` | Превью аватара пользователя |
| POST | `/photo/change_country_map` | Карта страны |
| GET | `/photo/map_outlines/settings/{area\|country}/{id}` | Сохранённые образцы воды и чувствительность карты (`locations:update`) |
| POST | `/photo/map_outlines/preview` | Превью маски суши по образцам воды (`map_outlines.py`, numpy + OpenCV) |
| POST | `/photo/map_outlines/apply` | Сохранить настройки и пересчитать `ClickableZones.precise_path` всех зон карты: грубый многоугольник ∩ суша → SVG-путь с островами. После загрузки новой карты области/страны пересчёт идёт сам по сохранённым настройкам (при сбое в ответе `outlines_warning`) |
| POST | `/photo/change_region_map` | Карта региона |
| POST | `/photo/change_origin_emblem` | Герб происхождения → `origin_countries.emblem_url` (папка `emblems/`, право `photos:upload`, 404 если происхождения нет) |
| POST | `/photo/change_origin_map` | Карта происхождения → `origin_countries.map_image_url` (папка `maps/`, право `photos:upload`) |
| POST | `/photo/change_region_image` | Изображение региона |
| POST | `/photo/change_district_image` | Изображение района |
| POST | `/photo/change_location_image` | Изображение локации |
| POST | `/photo/change_skill_image` | Изображение навыка |
| POST | `/photo/change_skill_rank_image` | Изображение ранга навыка |
| POST | `/photo/change_item_image` | Изображение предмета: оригинал → `items.full_image`, иконка по `crop_x/crop_y/crop_width/crop_height` (пиксели оригинала, все четыре или ни одного) → `items.image` |
| POST | `/photo/recrop_item_image` | Перевырезать иконку предмета из сохранённого `full_image` (404, если оригинала нет) |
| POST | `/photo/upload_episode_image` | Картинка эпизода, его локации или мини-роли (FEAT-179): любой вошедший игрок, папка `episode_images/`, без записи в БД — URL сохраняет locations-service |
| POST | `/photo/upload_tarot_image` | **FEAT-265:** лицо аркана (`kind=face`, `card_id` 0..21) или рубашка (`kind=back`) для «Карт Таро»; право `activities:update`, папка `tarot_images/`, без записи в БД — URL сохраняет battle-pass-service (принимает только URL с `/tarot_images/`) |
| POST | `/photo/upload_calendar_image` | **FEAT-265:** картинка темы месяца календаря входов; право `activities:update`, папка `calendar_images/`, без записи в БД — URL сохраняет battle-pass-service (принимает только URL с `/calendar_images/`) |
| POST | `/photo/recrop_user_avatar` | Новый кадр аватара пользователя из целой картинки (только свой) |
| POST | `/photo/recrop_character_avatar` | Новый кадр аватара своего персонажа из целой картинки |
| POST | `/photo/recrop_image` | Новый кадр картинки мини-роли или заявки на персонажа (папки `episode_images`, `character_avatar_drafts`); возвращает URL, ничего не пишет |

## Обработка изображений

1. Приём файла (UploadFile)
2. Валидация: файл не пустой, max 15MB
3. Конвертация в **WebP** (quality=80, method=6, lossless=False)
4. Генерация уникального имени: `{prefix}_{entity_id}_{uuid.hex}.webp`
5. Загрузка в S3 с MD5 checksum
6. Обновление URL в MySQL
7. Возврат URL

## S3 Storage

- **Endpoint:** `https://s3.twcstorage.ru`
- **Region:** `ru-1`
- **ACL:** public-read
- **Cache-Control:** max-age=31536000 (1 год)
- **Подкаталоги:** `user_avatars/`, `character_avatars/`, `maps/`, `locations/`, `skills/`, `skill_ranks/`, `items/`, `character_preview/`, `user_preview/`

## Обновляемые таблицы (raw SQL)

| Таблица | Поле | Сущность |
|---------|------|----------|
| users | avatar | Аватар пользователя |
| users_avatar_preview | avatar | Превью аватара |
| characters | avatar | Аватар персонажа |
| users_avatar_character_preview | avatar | Превью персонажа |
| Countries | map_image_url | Карта страны |
| Regions | map_image_url, image_url | Карта/изображение региона |
| origin_countries | emblem_url, map_image_url | Герб/карта происхождения (таблица locations-service) |
| Districts | image_url | Изображение района |
| Locations | image_url | Изображение локации |
| skills | skill_image | Изображение навыка |
| skill_ranks | rank_image | Изображение ранга |
| items | image | Изображение предмета |

## Особенности

- **Использует raw SQL** через PyMySQL DictCursor (не SQLAlchemy ORM)
- **Нет аутентификации** - user_id передаётся как form parameter
- **env-файл** для S3-credentials
- **GCS credentials** в `/credentials/gcs-credentials.json` - не используются (legacy)

## Известные проблемы

1. **Нет аутентификации** - любой может загрузить аватар любого пользователя
2. **Bare except** clauses - ловит все исключения включая SystemExit
3. **Захардкоженный CORS origin** - `http://4452515-co41851.twc1.net`
4. **Нет валидации типа файла** - принимает любой файл (только PIL проверит при открытии)
5. **Fragile S3 URL parsing** - `"/".join(file_url.split("/")[3:])` предполагает конкретную структуру URL
6. **Комментарий-опечатка** - эндпоинт для items описан как "для ранга навыка"

## Кадрирование аватаров

Аватары пользователей и персонажей, портрет в заявке на персонажа и аватар мини-роли эпизода принимают
необязательные `crop_x/crop_y/crop_width/crop_height` (квадрат в пикселях исходника). Целая картинка
сохраняется, аватаром становится вырезанный квадрат (до 640 px) с именем `<целая картинка>.crop-<код>.<ext>`
в той же папке — по имени всегда находится исходник (`avatar_crop.original_of`), поэтому кадр меняется без
повторной загрузки и без новых колонок в БД. Картинка, загруженная до кадрирования, считается своим исходником.
Код: `avatar_crop.py`, тесты `tests/test_avatar_crop.py`.
