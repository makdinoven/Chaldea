# Frontend

**Порт:** 5555
**Технологии:** React 18, Vite, Redux Toolkit, React Router v6, Axios, ReactFlow, SCSS
**Путь:** `/home/dudka/chaldea/services/frontend/app-chaldea/`

## Назначение

SPA-клиент для браузерной RPG. Аутентификация, создание персонажей, карта мира, PvP-бои, админ-панели.

## Структура файлов

```
src/
├── main.jsx                   # Entry point (Provider + App)
├── api/
│   ├── api.js                 # Base URLs (захардкожены с domain:port)
│   ├── client.js              # Axios instance для inventory
│   ├── items.js               # Item API methods
│   └── characters.js          # Character API methods
├── redux/
│   ├── store.js               # Redux store (10 slices)
│   ├── slices/                # userSlice, countriesSlice, adminLocationsSlice, skillsAdminSlice...
│   ├── actions/               # 8 async thunks
│   └── selectors/             # locationSelectors
├── components/
│   ├── App/Layout/            # Header + Outlet
│   ├── StartPage/             # Login/Register
│   ├── HomePage/              # Dashboard
│   ├── CreateCharacterPage/   # 4-step character creation
│   ├── WorldPage/             # Interactive world map
│   ├── CountryPage/           # Country details
│   ├── pages/
│   │   ├── LocationPage/      # Location details, players, posts
│   │   └── BattlePage/        # PvP combat UI
│   ├── AdminLocationsPage/    # CRUD иерархии мира
│   ├── AdminSkillsPage/       # Skill tree editor (ReactFlow)
│   ├── ItemsAdminPage/        # Item CRUD + issue to characters
│   ├── Admin/RequestsPage/    # Character moderation
│   └── CommonComponents/      # Button, Modal, Input, PlayerCard, Tooltip, Loader...
├── hooks/
│   ├── useNavigateTo          # Navigation wrapper
│   ├── useRequireAuth         # Auth guard
│   ├── useBodyBackground      # Dynamic background images
│   └── useDebounce            # Debounce utility
├── helpers/
│   ├── commonConstants.js     # Translations, skill keys, colors
│   └── helpers.js             # Time/resource formatting
└── assets/                    # Images, SVG icons
```

## Роуты

| Путь | Компонент | Описание |
|------|-----------|----------|
| `/` | StartPage | Login/Register |
| `/home` | HomePage | Dashboard |
| `/createCharacter` | CreateCharacterPage | 4-step wizard |
| `/world` | WorldPage | World map |
| `/world/country/:countryId/` | CountryPage | Country details |
| `/location/:locationId` | LocationPage | Location + players + posts |
| `/location/:locationId/battle/:battleId` | BattlePage | PvP combat |
| `/admin/locations` | AdminLocationsPage | Location editor |
| `/home/admin/skills` | AdminSkillsPage | Skill tree editor |
| `/admin/items` | ItemsAdminPage | Item editor |
| `/requestsPage` | RequestsPage | Character moderation |

## State Management (Redux)

10 slices:
- **userSlice** - auth, profile, `getMe` thunk
- **countriesSlice** - список стран, `fetchCountries`
- **countryDetailsSlice** - детали страны
- **regionsSlice** - `fetchRegionDetails`
- **adminLocationsSlice** - CRUD для admin panel
- **countryEditSlice / regionEditSlice / districtEditSlice / locationEditSlice** - формы редактирования
- **skillsAdminSlice** - `fetchSkills`, `fetchSkillFullTree`, `updateSkillFullTree`

## Ключевые страницы

### BattlePage (самая сложная)
- 2-player PvP interface (left | controls | right)
- Polling каждые 5 секунд для обновления состояния
- Выбор навыков: attack / defense / support
- Использование предметов из быстрых слотов
- Отображение HP/Mana/Energy/Stamina баров
- Активные эффекты (баффы/дебаффы)
- Таймер хода
- **Autobattle toggle** (3 mode: balanced/attack/defence)
- Modal победы/поражения

### Боевые эффекты расходников (FEAT-168)

Общий разбор боевой настройки предмета живёт в `src/utils/itemEffects.ts` — один
модуль на бой и на инвентарь, чтобы описания нигде не разошлись. Все поля
необязательные: бой, начатый до фичи, хранит быстрые слоты без них.

- **Журнал боя** (`BattlePageBar.tsx`, `formatBattleEvent`) — ветки для
  `item_use` (восстановление, включая выносливость, и остаток стопки),
  `item_rejected` (яд уже на оружии), `weapon_coating_applied` /
  `weapon_coating_expired`, `effects_removed`, `item_broken`, а также урон от
  предмета (`source_kind: "item"`). Запасной перевод никогда не печатает
  английское имя события.
- **Быстрые слоты** (`SkillPicker.tsx`) — под каждым предметом видно, что он
  делает, сколько осталось; второй яд отключён, пока действует прежний
  (`participants[pid].weapon_coating`).
- **Админка предметов** — `ItemEffectSections.tsx` (урон, эффекты, очищение, яд
  на оружие) и `ItemXpBuffsEditor.tsx` (до 8 строк ускорения опыта). Словарь
  эффектов импортируется из `AdminSkillsPage/skillConstants.ts`, не копируется.
  Сообщения проверок дословно совпадают с сообщениями inventory-service.
- **Инвентарь** — блоки «В бою» и «Ускорение опыта» в `ItemDetailModal`,
  краткая сводка в подсказке ячейки, подписи всех 8 видов опыта в
  `ActiveBuffIndicator`.

### Охрана караванов из игроков (FEAT-212)

- **Найм** — `components/pages/LocationPage/CaravaneerModal/CaravaneerModal.tsx`
  (кнопка «Караваны» в `NpcProfileModal` у НПС с ролью `caravaneer`, если персонаж
  рядом): караваны на сборах у ворот, «есть места / мест нет», ожидаемая плата,
  причина отказа, подтверждение найма. 403 гейта показывается с подсказкой про пост
  «Диалог с НПС» (та же подсказка в `GuildModal`).
- **В охране** — `components/CaravanEscort/CaravanEscortModal.tsx` (+
  `CaravanEscortRoute.tsx`, `CaravanEscortChannel.tsx`, `escortLabels.ts`): маршрут
  с текущей точкой, отсчёт до перехода, охранники, плата, налёт со ссылкой на бой,
  караванный канал (опрос 15 с), «Сойти с каравана» с подтверждением.
- **Блокировка** — причина `caravan_escort` в `hooks/useActivityLock.ts`;
  `CommonComponents/ActivityLockBanner.tsx` рисует полосу «Вы в охране каравана» с
  кнопкой «Караван», `LocationPage` — блок с тем же входом в окно.
- **Автобой** — участнику с `autobattle_forbidden` в состоянии боя (охранник в
  налёте) переключатель автобоя скрыт (`BattlePage` / `useBattleBar`), 403
  autobattle-service показывается тостом.
- API/типы: `api/caravanEscort.ts`, `types/caravanEscort.ts`.

### CreateCharacterPage
- 4 шага: раса -> класс -> биография -> review
- Предпросмотр стартовых навыков и предметов по классу

### AdminSkillsPage
- Визуальный редактор дерева навыков через ReactFlow
- Drag-and-drop нод
- Загрузка изображений рангов

## API Integration

**Захардкоженные URL** в api.js (используется конкретный домен + порты):
- `http://4452515-co41851.twc1.net:8006` - locations
- `http://4452515-co41851.twc1.net:8000` - users
- `http://4452515-co41851.twc1.net:8010` - battles
- `http://4452515-co41851.twc1.net:8011` - autobattle
- и т.д.

**Auth:** Token в localStorage, Bearer header.

## Известные проблемы

1. **Захардкоженные URL** - не через env variables, разбросаны по файлам
2. **Нет Error Boundaries** - компоненты могут крэшнуть без graceful fallback
3. **Микс axios и fetch** - непоследовательный подход
4. **alert() для UX** - вместо toast/notification system
5. **Polling вместо WebSocket** - BattlePage опрашивает каждые 5 сек
6. **refreshKey={Math.random()}** - антипаттерн для принудительного ре-рендера
7. **Нет refresh token rotation** - нет обработки expired tokens
8. **Неимплементированные роуты** - auction, guide, learning, shop - упоминаются в меню
9. **Захардкоженные данные** - HomePage stats, class previews
10. **Нет accessibility** - ARIA labels, keyboard navigation

## FEAT-237 этап 3 — взаимодействия через гейты (LocationPage)

- `gateConstants.ts`: новые типы `trade` 400, `duel` 500, `party_invite` 400, `npc_attack` 1000, `pvp` 1000 («Нападение
  на игрока», выбирается в `PostActionsPicker`, цели только на небезопасной локации); `hasOpenGate`,
  `gateNeededHint`. `LocationPage.gateOptions`: игроки локации кроме своего персонажа, `npc_attack` — НПС локации.
- `LocationInteractionContext.ts` — `gateStatus`, `refetchGates`, `squadInvitePartyId` (свой отряд, если персонаж
  лидер со свободным местом), `squadMemberIds`, `onSquadChanged`. Провайдер — `LocationPage`; читают
  `PlayerActionsMenu` и `hooks/useNpcAttack.ts`, без проброса пропсов через карточки.
- `PlayerActionsMenu`: пункты без гейта видны, но неактивны с подсказкой «Нужен пост с действием «…» с этим персонажем
  (N симв.)» (Q6); «Пригласить в отряд» (Q5) — `api/squads.invitePlayer`. Меню рендерится порталом в `<body>`:
  на ≥ sm привязано к кнопке, на < sm — нижний лист на всю ширину (карточка «Кто здесь» обрезает overflow).
  После действий, тратящих гейт, и после ошибок — `refetchGates()`.
- `useNpcAttack` → `POST /battles/npc-attack {character_id, npc_id}`; возвращает `gateOpen` / `lockedHint`; кнопки
  «Напасть» на НПС (карточка, пост НПС, профиль НПС) без гейта приглушены и по нажатию объясняют, какой пост нужен.
- `types/quests.ts QUEST_POST_INTENTS` и `ObjectiveParamsEditor` — новые намерения для целей «написать пост» (Q7).

## FEAT-257 — решение через пост, одно предложение ИИ-жителя (LocationPage)

- Ответ диалога с `by_post` (двигает задание) не вызывает `choose`: `NpcDialogueModal` и `AiReplyPanel` кладут его в
  редактор через `useLocationInteraction().pickQuestChoice` (`false` — отказ уже показан, `null` — нет страницы локации).
- `usePendingQuestChoice` — фишка «Решение: <имя>» (одна на пост): замена, снятие при смене локации / персонажа,
  перепроверка по `talk-state` после отказа. Недоступная фишка краснеет, но не пропадает; текст поста остаётся.
  +300 симв. (`QUEST_CHOICE_SYMBOL_COST`), «Диалог с НПС» добавляется сам, если гейт закрыт; публикация — через `ConfirmDialog`.
- `useOwnChoiceTexts` — точный текст своего решения (`GET /posts/quest-choices`); в ленте у всех только `choice_mark`.
- `useNpcTalkStates` — `talk-state` жителей, чьи ИИ-ответы есть в ленте; перечитывается по `talkStateVersion`
  (свой пост, `npc_ai_reply`, `QUEST_UPDATED_EVENT`). Кнопки решений — только под последним ответом жителя;
  карточка задания без кнопки «Задания», устаревшая — «Предложение уже неактуально».
- `NpcQuestsModal` показывает то, что прислал сервер (взятое задание остаётся с пометкой «Задание принято»); подсказка и пустое состояние — из `offer`.
- `talk_progress` после поста: окно диалога первого жителя без ИИ открывается само, про остальных — тост.
- Неудачное перечитывание уже открытой локации — только тост: экран ошибки снял бы редактор вместе с текстом.

## FEAT-258 — показ этапов задания заранее

- `components/CommonComponents/QuestSteps.tsx`: `QuestCardSteps` — блок карточки (окно жителя, доска с
  `tone="parchment"`, записка, находка, предложение ГМ-а); `QuestJournalSteps` / `hasJournalSteps` — «Дальше по
  заданию» в журнале; `QuestHiddenStepsNote` — «Что будет дальше, пока неизвестно».
- Источник — `stage_path` (`types/quests.ts QuestStagePath`): объект — путь до первой развилки, `null` при
  `has_stages` — путь скрыт, `null` без этапов — ни пути, ни пометки. Клиент ничего не додумывает и не прячет сам.
- Журнал: `stages[0]` — текущий этап (выделен, цели выше), нумерация с `current_stage.number`; на концовке скрытого
  задания пометки нет — там уже стоит «Концовка: …».
- `QuestEditor`: «Показывать этапы заранее» (`show_stages`, отправляется всегда) меняется вместе с «Мировым событием»
  на противоположное, потом его можно поправить вручную.

## FEAT-259 — передача предметов жителю прямо в посте (LocationPage)

- `post-quest-options` → `deliveries`: секция «Передать жителю» в `PostActionsPicker` (только создание поста).
  Причина недоступности — строкой под фишкой: ответ сервера, решение по тому же заданию, больше 5 передач,
  нехватка с учётом других выбранных фишек того же предмета (`PostActionsPicker/deliveryChips.ts`).
- Выбор фишки отмечает «Диалог с НПС» этого жителя; своих символов у неё нет. Без отметки пост не уходит.
- `move_and_post` получает `deliver_progress_ids`; итог из `hand_overs` — только тосты (передано / уже передано /
  передача не удалась), окно диалога не открывается. При отказе текст остаётся в редакторе.
- Варианты перечитываются при открытии панели действий и по `QUEST_UPDATED_EVENT`; неудачное перечитывание не снимает
  уже выбранное. `NpcDialogueModal` шлёт это событие после передачи, а на 400 / 409 перечитывает список передач.

## FEAT-260 — «Кто не знает о задании» (QuestEditor)

- `AdminNpcsPage/QuestNpcSecretsEditor.tsx`: жители из `npc_secret_candidates`, режим «Не знает о задании» (плюс этапы,
  где узнаёт правду) или «Не знает об этапах»; выдающему задание (по форме, не по сохранённому) доступен только второй.
- Этапы — только сохранённые (с id), подписаны названием; удалённые в форме в запрос не попадают.
- `npc_secrets` уходит при каждом сохранении существующего задания (`[]` очищает), при создании — нет.
  Поля есть только в ответах админки; в экранах игрока их быть не должно.

## FEAT-277 — тираж и урон по игрокам

- Админка предметов (`ItemForm`): поле «Тираж» (пусто = без ограничения, `itemFormRules.maxCopiesValue`), под ним
  `ItemCopiesCounter` — «в мире: X / N» (живой счёт `GET /inventory/admin/items/{id}/copies`) и «Пересчитать»;
  модификатор «Урон по игрокам, %» в `ATTR_MODS`. Выдача (`IssueItemModal`): на 409 `code: copies_exhausted` —
  подтверждение и повтор с `force: true`. `api/client` теперь кладёт `code` тела ответа в `ApiError.code`.
- Карточка предмета (`ItemStatsView`): строка «Тираж: X из N» (`copiesLine`) и модификатор «Урон по игрокам».
- Профиль, «Показатели»: карточка «Урон по игрокам» появляется, только если бонус > 0.

## FEAT-278 — сундук с выбором

- Инвентарь: у предмета с `is_choice_chest` в меню появляется «Открыть» (`ItemContextMenu`), открывается
  `ProfilePage/InventoryTab/ChoiceChestModal.tsx` (ModalShell `lg`): карточки всех вариантов (`ItemTypeLine` +
  описание + `ItemStatsView`), выбор одного, «Забрать». Вариант с `fits_class: false` помечен «Не подходит вашему классу —
  надеть не сможете» и требует второго подтверждения («Да, забрать»). API — `api/choiceChest.ts`. Ошибки — тостом и
  текстом в окне. Сундук не подсвечивает быстрые слоты при перетаскивании (`InventoryDndContext`).
- `ItemTypeLine`: тип «Сундук с выбором» вместо «Разное».
- Админка предметов: для типа «Разное» — блок `ItemsAdminPage/ChoiceChestSection.tsx` (флаг, варианты через `ItemPicker`,
  количество, порядок, удаление). `choiceChestProblem` повторяет серверные проверки до запроса, `choiceChestPayload`
  кладёт `is_choice_chest` / `choice_options` в тело.

## FEAT-280 — значок результата у предмета-рецепта

- `CommonComponents/RecipeResultBadge.tsx`: в правом нижнем углу иконки рецепта — иконка того, что он создаёт
  (~40 % ширины, тёмная скруглённая подложка, тонкая рамка, минимум 16px). Родитель должен быть `relative`.
  `recipeResultTitle(item)` — строка подсказки «Рецепт: создаёт «…»». Поля `recipe_result_image` / `recipe_result_name`.
- Где показан: инвентарь (`ItemCell`, количество у рецепта переезжает в левый нижний угол; у неопознанного значка нет),
  `ItemArtwork` (окно предмета, превью товара, лот аукциона), витрина и вкладка продажи `NpcShopModal`, карточка лота
  `AuctionListingCard`.
- Пока без значка: `ItemSlot` (рюкзак персонажа, инвентарь данжа — у них свой источник данных), лут на локации,
  награды заданий и сундуков, обмен, быстрые слоты/бой, мои лоты и склад аукциона.
