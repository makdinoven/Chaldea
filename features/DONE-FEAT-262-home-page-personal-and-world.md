# FEAT-262 — Главная: личный путь + живой мир

Status: DONE

## 1. Feature Brief (RU)

Владелец: «Давай смесь личной главной и живого мира, трогаем /home. Удиви меня». Оценит на локалке.
Не пушить без слова владельца. Тексты для игроков — русские, мир называется Эйдонэя (никогда «Халдея/Chaldea»). Деньги — только «марки».

## 2. Design (by PM)

Page `/home` (`components/HomePage/HomePage.tsx`), top → bottom:

### A. Greeting strip (full width)
- Left: greeting by the player's real local hour — «Доброе утро» (5–11), «Добрый день» (12–17), «Добрый вечер» (18–22), «Доброй ночи» (23–4) + `, <character name>` (or user username when no character).
- Right: in-game date from the existing game-time source (`redux/slices/gameTimeSlice.ts` / `utils/gameTime.ts` / `api/gameTime.ts`): e.g. «Зима · 3-я неделя · 1023 год» (segment name, week if not null, year from `computed.year` — never hardcode a year). Small calendar/moon icon.

### B. Hero «Твой путь» (full width card, two columns ≥ md, stacked on mobile)
- Left ~40% «Портрет странника»: big avatar in a gold ring with a slow-rotating thin runic/dashed outer ring (CSS only; stop under `prefers-reduced-motion`). Name (gold-text), level badge, active title if the character data exposes one (check `/users/me` character payload / titles API; skip if not cheaply available), location line «Сейчас: <location>» linking `/location/:id` (or the house room `/houses/:houseId/room/:roomId` when `current_house` is set). Marks balance «N марок» (`currency_balance`). Buttons: «В путь» (to current place), «Журнал заданий» (`/profile?tab=quests`). Small link «Сменить персонажа» → `/selectCharacter`.
- Right ~60% «Дела в пути»: up to 3 active quests from `GET /locations/quests/active?character_id=` (same call as `ProfilePage/QuestsTab/QuestsTab.tsx`; reuse its types). Each: title, where to go (place), time left if limited, step progress (reuse `CommonComponents/QuestSteps.tsx` if it fits, else a thin progress bar). «Ещё N» link to the journal when more.
  Below quests, compact «печати» tiles shown only when > 0: unread letters/leads (`fetchQuestLeadsUnread`, wax-seal look) linking where letters are read today (see `pages/LocationPage/LocationPage.tsx` usage of `fetchQuestLetters`; if there is no standalone page, link to the current location), pending rewards (`GET /locations/quests/rewards/pending`) → `/profile?tab=quests`.
  Empty state: «Сейчас дел нет. Загляни на доску заданий или поговори с жителями» + link to current location.
- No character at all: the hero becomes a CTA card «Твоя история ещё не началась» → `/createCharacter` (and `/selectCharacter` link).

### B2. Owner changes to the hero (2026-12-24, implemented)
- Portrait column: avatar ring ~13% bigger (200px / 226px from sm); «Сейчас: …» line, «В путь» and «Журнал заданий» removed. Under the name: the marks chip, then one clickable card «Ты сейчас в <место> →» (`Hero/LocationCard.tsx`): the location's `image_url` from `GET /locations/{id}/details` as a darkened background, thin gold frame, hover zoom + gold glow; links to `/location/:id` or the house room (then house · room name, picture of the house's location via `GET /locations/houses/{id}`). No picture / failed fetch → dark fill with a MapPin, name from the user slice. Small «Сменить персонажа» below.
- Right column: segmented switch «Дела в пути» / «Карта края» (`chip-outline`), last choice in `localStorage['home.hero.tab']`. On md+ the content sits in a box of fixed min height (440px) and scrolls inside, so both columns end together and switching tabs never resizes the hero.
- «Дела в пути»: up to 5 dense quest cards (title + one subline «step · place» + thin bar), footer link «Ещё N заданий →» or «Весь журнал →» at the bottom, seals below; the empty state is vertically centred and also links to the journal.
- «Карта края» (`Hero/RegionMapPanel.tsx`, lazy-loaded chunk, fetches only when opened): character location (or the house's location) → `region_id` via `/locations/{id}/details` (fallback: its district's `region_id`) → `/locations/regions/{id}/details` → the world page's `RegionInteractiveMap` with `currentLocationId` («Вы здесь» marker, active paths). Clicks as on the world page: location → `/location/:id`, city district → `/world/region/:id?district=:d`, other district → `/world/region/:id`, arrow → target region. «Открыть на карте мира →» link. States: «Персонаж сейчас вне края», «У этого края пока нет карты», RU error + «Повторить». Mobile: the map keeps min width 560px and scrolls horizontally inside its box. House markers are not shown on the home map (the world page has them).
- The region-map derivation (city-map filtering, edge remapping) moved verbatim from `WorldPage.tsx` into `WorldPage/RegionInteractiveMap/regionMapData.ts` (`buildRegionMapData`), used by both pages.

### B3. City maps (2026-12-24, implemented)
- «Вы здесь» on a city district: a location inside a city map is not drawn on the region map, so the region map now marks the city's district marker instead. `buildRegionMapData` returns `cityMarkerByLocation` (location → topmost city district shown on the region map); `RegionInteractiveMap` got an optional `currentDistrictId` prop that overrides its own lookup. Same on the city map for a location inside a sub-district (`cityMapMarkerDistrictId`). Used by the world page (region and `?district=` views) and the home maps.
- City map items moved verbatim from `WorldPage.tsx` into `regionMapData.ts` (`buildCityMapItems`); the world page calls it.
- Third hero tab «Карта города» (lucide `Castle`), shown only while the character is inside a city with its own map. `useStandingPlace` resolves this on page load with light reads (`/locations/{id}/details` + the district chain via `/locations/districts/{id}/details`, topmost ancestor with `map_image_url` = the city); the region details themselves are still fetched only when a map tab is opened. `RegionMapPanel` renders both maps (`mode` prop) in the same ScaledMap and box height, with «Открыть на карте мира →» to `/world/region/:id?district=:cityId`. A stored «Карта города» falls back to «Дела в пути» when the character is no longer in a city. Clicking a sub-district on the home city map opens the world page's city map (its district card lives there).

### C. Two columns (≥ lg: 58% / 42%, stacked below)
- Left «Хроника Эйдонэи»: vertical timeline from the new public endpoint `GET /locations/world/chronicle?limit=8` (see section 3). Thin gold vertical line, a medallion per entry: Skull icon for `unique_mob_killed` («<mob> повержен(а)», who: character_name + «и ещё N» from participant_names), Crown/Flag icon for `world_quest_closed` («<quest_title>» свершилось, ending_title as italic subline, who). Location name + relative time («3 дня назад», RU plurals). Entries fade/slide in staggered (`motion/react`, already a dependency). Empty: «Летопись пока пуста — мир ждёт своих героев». Error: visible RU message.
- Right «Куда отправимся»: the existing 3 large tiles (`HomePage/Button/Button.tsx`, keep images) with fixed links (below), stacked.

### D. Quick links row + large tiles (owner's change of plan, 2026-12-24)
Original tiles and labels are kept exactly — every future page gets its own feature later:
- «Игровой мир» `/world`: Персонажи `/characters`, Навыки `/skill-tree`, Аукцион `/auction`.
- «Руководство» `/guide`: Обучение `/guide/technobook` (slug verified in `constants/guideSections.ts`), Консультант (soon), Архив `/archive`.
- «Магазин» (tile itself soon, `/shop` does not exist): Рулетка (soon), События `/events` (live), Валюта (soon).
- Small: «Предложения» (soon), «Администрация» (soon), «Бестиарий» `/bestiary`, «Поиск игрока» → `/players`.

Not-yet-existing routes (`/shop`, `/consultant`, `/roulette`, `/currency`, `/offers`, `/administration`) carry `soon: true` on the tile / link in `buttonsData` (`ButtonData.soon`, `ButtonLink.soon` in `HomePage/Button/Button.tsx`): rendered muted with a small «Скоро» badge, `title="Скоро в Эйдонэе"`, no navigation. Adding the real page later = deleting the flag. The owner allowed regrouping them; they stay in their tiles (the layout reads well that way).

### E. Keep as is: «Живая лента» (`LatestRoleplayPosts`) and «Зал славы» (`Stats`).
### F. Remove the placeholder slider («Мы открываемся!2…») from the page (leave Slider component files; CreateCharacterPage imports CircleButton from it).

### Ambient touch
A few slow drifting ember/dust particles behind the hero (pure CSS, ≤ 12 elements, pointer-events none, disabled under `prefers-reduced-motion`).

### Rules
Tailwind only, no new SCSS; TypeScript; no `React.FC`; responsive 360px+; design system classes from `docs/DESIGN-SYSTEM.md` (gold-text, gray-bg, btn-blue, btn-line, gold-outline, etc.); "airy" translucent cards matching the current page (dark translucent cards over the site background, uppercase section titles via `HomePage/SectionTitle.tsx`). Every API call has visible RU error handling; one failing block must not break the others.

### B4. «События мира» on /world and the bento «Куда отправимся» (2026-12-24, implemented)
- The separate `/world/events` page was dropped (owner's change of idea); no route was added. `WorldPage.tsx` got a switch «Карта мира» / «События мира» (`WorldPage/Events/WorldViewSwitch.tsx`, same chip-outline look as the home hero switch) on the top-level views (`/world`, `/world/area/:id`); country / region / city views and `?district=` / `?citadel=` stay map-only and unchanged. Events are addressable as `/world?tab=events` (the auto-forward from `/world` to the area map is skipped for it); «Карта мира» goes back to `/world` → area map, so the back button works both ways.
- `WorldPage/Events/WorldEvents.tsx` — a list of blocks (now one: «Хроника Эйдонэи»); the newspaper / news are added by appending an entry. `WorldPage/Events/ChronicleTimeline.tsx` — the timeline (gold thread, medallions, staggered entrance, RU states) from `GET /locations/world/chronicle?limit=30` via `api/worldChronicle.ts`.
- /home «Куда отправимся» rebuilt (`HomePage/Destinations/`): every tile is one link (art or a large faint icon + gold icon ring + title). lg: «Игровой мир» 2×2 (subtitle «Карта и события мира»), Персонажи / Навыки / Аукцион / Руководство 2×2 beside it, then wide «Архив» + Бестиарий + Поиск игрока; 420px–lg two columns; below one column. Art: homepagebutton1/2, smallhomebutton3/4 and the new homepage_tile_characters/skills/auction/archive; a dark gradient plus a corner shadow pool keep the titles readable on busy art.
- Not-yet-available destinations (Магазин, Рулетка, Валюта, Консультант, Предложения, Администрация) moved to the muted, non-navigating strip «Скоро в Эйдонэе» (tooltip «Скоро в Эйдонэе»); opening one = moving its entry from `SOON` to `TILES`. `HomePage/Button/Button.tsx` (old tiles with sublinks and the `soon` flag) was unused afterwards and deleted; the images homepagebutton3 / smallhomebutton1/2 stay in assets.
- Hero tabs on phones under 400px use short names «Дела / Край / Город» so all three fit in 360px.

## 3. API contract — `GET /locations/world/chronicle`

Public (no auth), locations-service, raw SQL like the admin chronicle in `app/quest_world.py` (`/admin/world/events`).
Query: `limit` int, default 8, 1..30.
Only `event_type IN ('world_quest_closed','unique_mob_killed')`, newest first (created_at DESC, id DESC).
Response `WorldChronicleResponse`:
```json
{"items": [{"id": 1, "event_type": "unique_mob_killed", "created_at": "2026-12-20T10:00:00",
  "quest_title": null, "mob_name": "Кербер", "character_name": "…", "participant_names": ["…"],
  "ending_title": null, "location_id": 12, "location_name": "…"}]}
```
No staff-only fields (no closed_by, staff_notified_at, quest_id, mob_template_id, source_key).

## 6. Logging
[LOG] 2026-12-24 — PM: дизайн и контракт записаны, запущены backend и frontend агенты.
[LOG] 2026-12-24 — Backend Dev + QA: добавлен публичный `GET /locations/world/chronicle` (quest_world.public_chronicle, схемы WorldChronicleItem/WorldChronicleResponse), тесты test_world_chronicle_public.py (14 шт.) проходят, документация сервиса обновлена.
[LOG] 2026-12-24 — Frontend Dev: главная собрана — приветствие с датой Эйдонэи, «Твой путь» (портрет в рунном кольце, искры, дела в пути, печати писем/зацепок/наград, карточка без персонажа), «Хроника Эйдонэи» на таймлайне; старые плитки сохранены, несуществующие страницы помечены «Скоро» (флаг soon); слайдер убран. tsc и build проходят; живая проверка в Chrome прервана фильтром вывода (только десктоп, без персонажа).
[LOG] 2026-12-24 — Frontend Dev: доработки владельца по герою — переключатель «Дела в пути / Карта края» (карта края грузится по запросу, выбор запоминается), карточка «Ты сейчас в …» с картинкой локации вместо «В путь» и «Журнала заданий», аватар крупнее, до 5 заданий и ссылка «Весь журнал», колонки одной высоты; логика карты края вынесена из WorldPage в общий regionMapData.ts. tsc и build проходят, живая проверка в Chrome (десктоп + 375px через iframe) — без ошибок в консоли.
[LOG] 2026-12-24 — Frontend Dev: «Вы здесь» на маркере городского района (карта края — и на главной, и на странице мира), третья вкладка «Карта города» для персонажа внутри города; логика городской карты вынесена в regionMapData.ts. tsc и build проходят; живая проверка: активным локально оказался Годрик (персонажа не переключал) — он в Эйдорбурге, на обеих картах и в /world/region/9 (с ?district=16 и без) «Вы здесь» на месте, ошибок в консоли нет.
[LOG] 2026-12-24 — Frontend Dev: на /world переключатель «Карта мира / События мира» (/world?tab=events, хроника на 30 записей), отдельной страницы нет; «Куда отправимся» переделан в бенто из одиночных плиток с картинками, недоступные разделы — в полосе «Скоро в Эйдонэе»; старый Button.tsx удалён как неиспользуемый. tsc и build проходят, живая проверка (десктоп + 360px) без ошибок в консоли.
[LOG] 2026-12-24 — Frontend Dev: хаб боевого пропуска переименован из «События» в «Активности» (меню шапки на десктопе и мобильном, заголовок /events, ссылки «← Активности» / «← К активностям» и пустое состояние на /events/battle-pass); добавлен алиас /activities → /events, адреса /events работают как раньше; админские «События» экономики и «События мира» не тронуты. Из «Скоро в Эйдонэе» убраны Предложения, Валюта и Рулетка, остались Магазин, Консультант и Администрация. tsc и build проходят, живая проверка без ошибок в консоли.
[LOG] 2026-12-24 — Frontend Dev: страница-заглушка /shop «Премиум-магазин» (бейдж «Скоро», рунное кольцо с искрами, короткая строка о будущих облике аккаунта, подписках и ускорениях без цен и сроков, ссылка «На главную»; components/ShopPage/ShopPage.tsx, маршрут в App.tsx одной строкой рядом с аукционом). На главной «Магазин» и «Администрация» перенесены из «Скоро в Эйдонэе» в сетку плитками без арта (иконка-заглушка, подписи «Премиум-лавка» и «Кто ведёт Эйдонэю»), стоят парой половинок последним рядом; в «Скоро» остался только «Консультант». tsc и build проходят, живая проверка (десктоп + 360px) без ошибок в консоли.
[LOG] 2026-12-24 — PM: ScrollToTop — при переходе на новую страницу прокрутка наверх (кроме «Назад/Вперёд» и смены ?tab), проверено вживую.
[LOG] 2026-12-24 — PM: ревью пройдено (PASS), задача закрыта и закоммичена.
