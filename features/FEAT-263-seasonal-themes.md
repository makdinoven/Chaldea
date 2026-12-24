# FEAT-263 — Сезонные темы сайта (реальные праздники)

Status: OPEN (отложено владельцем до завершения FEAT-262 — главной)

## 1. Feature Brief (RU)

Оформление сайта под реальные праздники; первая тема — Новый год/Рождество («зимняя»). Решения владельца (2026-12-24):
- Фон по умолчанию меняется на зимний; свой фон игрока (site_background_url) и фоны страниц (useBodyBackground) не трогаем.
- Снега/снежинок на экране НЕТ (раздражало игроков).
- Палитра: все золотые рамки/обводки/акценты → нейтрально-голубые; тёмные подложки → тёмно-синие с той же прозрачностью.
- Иней — эффект поверх кнопок/плашек («сайт подмёрз»), ненавязчиво.
- Тихая гирлянда на шапке (без мигания).
- Логотип «замёрзший голубой» (logo_fog.png в Header.tsx и MobileHeader.tsx; вероятно CSS-фильтр или отдельный ассет).
- Расписание тем в админке — только для админов высшего уровня (Admin, не модераторы), отдельное право; у темы: включена, начало и конец (дата/время); тема включается/выключается сама.
- Приветствие на главной в дни темы: «С наступающим, <имя>!» + отсчёт до полуночи (местное время), после — «С Новым годом!».
- Подарок «Зимний свёрток»: кнопка на главной, один раз на персонажа; содержимое задаётся в настройках темы (титул, предмет×кол-во, марки).
- Нарисовать: зимний фон по умолчанию, картинку свёртка; титул и предмет создать на проде через админку.

## 2. Analysis (Explore agent, 2026-12-24, summary)

- Gold: tailwind tokens are static hex (gold.light #fff9b8, gold #f0d95c, gold.dark #bcab4c; site.bg rgba(9,10,16,.62)); ~2170 token uses in ~476 files — convert tokens to CSS vars `rgb(var(--gold) / <alpha-value>)` + `html.theme-winter` overrides covers ~90%.
- index.css @layer components: ~40 literal gold hex/rgba (gold-text gradient, gold-outline, scrollbars, chip-outline-active, rarity borders, hover-gold-overlay, dark fills rgba(14,15,21,.98)/rgba(9,10,16,.62)); global.scss mixins; seal-glow keyframe in tailwind config.
- Hardcoded elsewhere: ~176 lines/66 files (shadow-[…rgba(240,217,92…)] ×32 in 24 files; SVG fill/stroke/stopColor; ReactFlow styles).
- Keep gold (semantic / out of scope): rarity-legendary, stamina, currency, cosmetic frames, parchment/lore UI (Bestiary, Archive, book-page), colour-picker presets, admin zone colours, player pawn colours, canvas/WebGL/3D (Books3D, dungeon three, Arena3D).
- Default background: index.css body rule (background-main.png) → `html.theme-winter body {…}`; user bg set inline in Layout.tsx wins automatically.
- Class toggle point: next to components/App/ClientPrefsEffects.tsx (already toggles reduce-motion on <html>).
- Header: components/CommonComponents/Header/Header.tsx (<header> ~line 73), MobileHeader.tsx (~166).
- ~420 `bg-black/NN` panels incl. header won't turn blue unless migrated selectively.

## 3. Open design points
- Where to store themes + gift claims (user-service has RBAC; titles/currency/items live in character/inventory services) — Architect to decide; new permission via Alembic migration + RBAC test seed (CLAUDE.md §10.13).

## 6. Logging
[LOG] 2026-12-24 — PM: решения владельца и анализ записаны; задача отложена до завершения FEAT-262.
