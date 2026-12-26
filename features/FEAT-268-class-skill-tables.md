# FEAT-268: Свой стол для каждого класса в «книгах» дерева навыков

## Meta

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Created** | 2026-12-25 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |

---

## 1. Feature Brief (решения владельца, обязательные)

### Описание
Сейчас один «стол судеб» поделён на три зоны: воин слева, плут в центре, маг справа, и камера ездит между ними. Каждому классу мало места, боковые книги закрывают карту на столе, а плут занимает лучшее место только потому, что стоит в центре.

### Бизнес-правила
1. **Один стол на класс.** Страница открывает стол класса АКТИВНОГО персонажа; перед игроком лежит только книга его класса — по центру, с большим запасом места. Камера больше не ездит вдоль стола.
2. **Стол оформлен под класс.** Свободно разложить по всему столу существующий реквизит класса, свечу и чернильницу, усилить настроение поверхностью, светом и обстановкой:
   - **Воин:** грубый дубовый стол в походном шатре, железная свеча на штыре, щит, клинок, эль, тёплый свет костра, походная карта с пометками.
   - **Плут:** тёмный стол в задней комнате таверны, свеча в горлышке бутылки, кости, отмычки, флакон яда, приглушённый свет.
   - **Маг:** чёрное дерево в башне, хрустальный шар, звёздная карта, парящие свечи с холодным пламенем, кристаллы, холодный синий свет.
   Использовать существующие ассеты и процедурные текстуры; новые — только если дёшево и не бьёт по производительности.
3. **Книги других классов** аккуратно лежат СТОПКОЙ на столе игрока (закрытые, видны корешки и обложки, узнаваемы по классу). Клик по книге в стопке (и маленькая доступная DOM-кнопка «Книга воина / плута / мага» для клавиатуры и скринридеров) проигрывает физическую смену: открытая книга закрывается → откладывается в стопку → выбранная берётся из стопки, кладётся перед игроком и открывается. Стол, свет и реквизит остаются от класса игрока. Свою книгу можно вернуть тем же способом.
4. **Чтение чужой книги — как сейчас:** открыть, читать, листать ветки, видеть какие есть навыки и их описания, но без детальных цифр. Поведение и права — ровно как сегодня.
5. **Карта на столе** (TableMap) должна быть хорошо видна.
6. **Лорная ошибка:** если в реквизите плута есть МОНЕТЫ — заменить на пачку бумажных банкнот или кошель. Деньги в мире — только бумажные «марки», монет нет. Проверить остальной реквизит и текстуры.
7. **Свободное место** под будущий объект: рядом с книгой позже встанет маленькая «небесная сфера» с перками. Сейчас не строить, но оставить место и отметить где.
8. **Сохранить как было:** покупка навыков, улучшения, страницы узлов, главы подклассов и ленты, досье персонажа, фолбэк (облегчённая графика / reduce-motion / без WebGL), мобильная версия 360px.
9. **Производительность:** грузить только реквизит активного стола; не грузить три стола; чанк three.js остаётся ленивым.

### UX / Пользовательский сценарий
1. Игрок открывает «Навыки» в режиме «Книги» — видит стол своего класса, перед ним закрытая книга своего класса, сбоку стопка из двух чужих книг.
2. Клик по книге в стопке (или DOM-кнопка) — своя книга закрывается, уходит в стопку, выбранная ложится перед игроком и открывается (только чтение).
3. Тем же способом игрок возвращает свою книгу.

### Edge Cases
- Дерево другого класса ещё не создано — его книги нет в стопке.
- Повторный клик во время анимации смены — игнорируется.
- prefers-reduced-motion — смена без полётов, мгновенная.

---

## 2. Analysis Report (EN)

- Frontend only: `src/components/SkillTreeView/Books3D/*`, `SkillTreePage.tsx`. No backend/API change.
- Before: `BookTableScene` laid all three books along x at `BOOK_SPACING = 11`, one table, each book with its own candle/inkwell/props, camera damped along x between them; `TableMap` spanned the whole row under the books.
- Read-only for other classes is decided in two places, both kept untouched: `buildSpread(tree, progress, foreign=!own)` (all nodes 'locked', plain ink, foreign intro) and `useNodePage({ readOnly: !book.own })` in `SkillTreePage` (no purchase/upgrade controls, no numbers). `Book.clickable` lets foreign nodes open read-only.
- Fallbacks today: no WebGL → wheel only (`isWebGLAvailable`); «Облегчённая графика» → dpr 1, no AA, no drifting dust. No reduce-motion handling existed in the books.
- Coins: `ClassProps.tsx` `Coins` (rogue) — a gold coin stack. Also `pages/BattlePage/Arena3D/TableProps.tsx` `CoinPile` (battle arena, out of scope → ISSUES.md).

## 3. Architecture Decision (EN)

- **One table.** New `Books3D/tableLayout.ts` holds every spot in table coordinates (book in front at the origin): candle, inkwell, pile, passport, map, the reserved sphere spot, table-top bounds, camera table view, per-class `TABLE_MOODS` (lights, wood tint, room, dust, warrior fire light), pile poses (`stackPose`) and the dev override reader. New `Books3D/ClassTable.tsx` builds ONE class's table: wood slab, far half of a room (tent canvas / tavern planks / tower stone) and floor, lights, `TableMap` behind the book, the class candle (mage: a second floating group unless low graphics), inkwell, `ClassProps`, dust. Lights moved out of the scene into it.
- **Camera** no longer travels: `CameraRig` lost `focusX`; the table pose frames `TABLE_VIEW` (mirrored, book centred) plus candle flames; open / reading / passport / narrow page-at-a-time poses unchanged.
- **Pile + exchange.** `BookTableScene` keeps `layout = { front, pile }`. Each `Book` sits in a `MovingBook` wrapper whose pose eases on change: `aside` (front → top of pile, arced), `fetch` (out of the pile: slides at its own height until clear (60%), then lowered), `settle` (books above the drawn one drop after it clears). Sequence in `takeBook`: close (OPEN_SECONDS if open) → aside → fetch → open. Extra clicks are ignored while `swapping`. Under `prefers-reduced-motion` the books snap (the cover still closes first) and pointer parallax is off.
- **Book.tsx**: new props `hoverLift` (0 for books under others) and `stacked` (hides Extras and the chapter ribbon while in the pile / in flight); `OPEN_SECONDS`, `HOVER_LIFT` exported. Front pose has yaw 0 so the quill's world-space stroke maths is unchanged.
- **DOM fallback**: the old prev/next switcher became a `role="group"` «Книги на столе» with «Книга воина / плута / мага» buttons (`aria-pressed`, `aria-label` with «ваш класс» / «лежит перед вами»), driving the same `takeBook`. Arrow-key and swipe book switching removed (swipe still turns pages on phones).
- **Read-only** for other classes unchanged: `buildSpread(..., foreign = !own)` and `useNodePage({ readOnly })` untouched; SkillTreePage untouched.
- **TableMap**: new `depth` and `nearCurl` props (the near edge lies under the open book's head and ribbon, so it stays flat).
- **Coins → banknotes**: rogue `Coins` replaced by `Banknotes` (procedural «10/50 МАРОК» notes, a tied bundle and three loose). Warrior gets `CampaignMarks` (red route, crosses, ring and pins) over the map.
- **Reserved**: `SPHERE_SPOT = [3.8, 3.2]`, radius `SPHERE_ROOM = 0.9` — near-right corner between the open spread and the pile, visible in the table view. Nothing is placed there.
- **Dev override**: `?table=warrior|rogue|mage` (only when `import.meta.env.DEV`) lays another class's table; the books/permissions stay the player's.
- **Perf**: only the active class's candle/inkwell/props/room are built (previously three of each); three.js chunk still lazy via `React.lazy` in SkillTreePage.

## 6. Logging

[LOG] 2026-12-25 10:00 — Frontend Dev: начал FEAT-268, изучил BookTableScene/Book/ClassProps/ClassCandle/Inkwell/TableMap, найдены монеты у плута
[LOG] 2026-12-25 11:30 — Frontend Dev: один стол на класс (tableLayout.ts, ClassTable.tsx), стопка книг и физическая смена, DOM-кнопки «Книга воина/плута/мага»
[LOG] 2026-12-25 11:40 — Frontend Dev: монеты плута заменены пачкой бумажных марок; походная карта воина; место под небесную сферу оставлено
[LOG] 2026-12-25 12:10 — Frontend Dev: проверено вживую (воин/плут/маг через ?table=, смена книг туда и обратно, 360px, ?theme=winter), ошибок в консоли нет
[LOG] 2026-12-25 12:15 — Frontend Dev: обнаружены монеты на 3D-арене боя, добавлено в ISSUES.md (не входит в задачу)
[LOG] 2026-12-26 — PM: доводка с владельцем: воин (цвайхандер у края стола, хлеб, фигурки отрядов, кошель, письма из дома, зарубки и потёртости, знамя на стене), маг (светлый состаренный стол, ритуальный круг, песочные часы, исписанные листы, травы, сова, окно башни), плут (палатка из ткани с костром у входа, керосиновая лампа на карте, кинжал в карте, колчан, шифры, карты, три флакона, кот на подушке, винные пятна); свечение кристалла мага больше не просвечивает сквозь книгу сверху
[LOG] 2026-12-26 — PM: tsc проходит; ревью, build и тесты — перед пушем (решение владельца)
