# FEAT-266 — Отдельная страница «Живая лента»

Status: DONE

## 1. Feature Brief (RU)
Владелец (2026-12-24): «нажимая на кнопку в живой ленте, открывалась отдельная страница со списком всех постов за последние условно 7 дней, от нового к старым. Сейчас лента показывает только 6 последних, но если игроков много будет, надо чтобы была отдельная страница с фиксацией постов.»

Решения PM (дефолты):
- На главной в заголовке блока «Живая лента» — ссылка «Вся лента →» на новую страницу `/feed`.
- Страница «Живая лента Эйдонэи»: все РП-посты за последние 7 дней, от новых к старым, с подгрузкой порциями («Показать ещё» или бесконечная прокрутка), те же карточки постов, что на главной (локация-плашка, автор, время, «Сгенерировано ИИ» для ответов жителей).
- Видимость — ровно как у нынешней ленты на главной (`GET /locations/posts/latest`): что там скрыто (дома, приватные локации и т.п.), скрыто и здесь.
- Простые фильтры, если дёшево: «Все / Только игроки / Только жители (ИИ)» и по краю — по желанию агента, без усложнения.

## 2. Analysis
- Homepage widget: `GET /locations/posts/latest` -> `crud.get_latest_posts_details` (`select(Post, Location.name)` join, `created_at DESC, id DESC`, no extra filter). House posts (`house_posts`) and episode posts (`episode_posts`) are separate tables; deleted posts are hard-deleted. So "visibility" today = the posts/Locations join, nothing more.
- Card UI lived inline in `HomePage/LatestRoleplayPosts/LatestRoleplayPosts.tsx`.
- NPC authors are `characters.is_npc = 1` (shared DB, already read directly elsewhere in crud) -> the author filter is one subquery.

## 3. Design
- Backend: split the helper into `_public_posts_query()` (single visibility rule) + `_enrich_public_post_rows()` (shared enrichment: profile, likes, gates, quest/skill/letter/choice marks, NPC purposes, AI mark). `get_latest_posts_details` uses both, behaviour unchanged. New `get_posts_feed(days, before_id, limit, author, now)`.
- `GET /locations/posts/feed?days=1..7(7)&before_id>=1&limit=1..50(20)&author=all|players|npc` -> `PostsFeedResponse {items: LatestPostResponse[], has_more, next_before_id}`. Keyset on `posts.id DESC` (ids are auto-increment, `created_at` is NOW() at insert, so id order == time order); `limit+1` rows read to compute `has_more`. Declared right after `/posts/latest`, literal path, not shadowed by `/{location_id}/...` or `/posts/{post_id}/versions`. Public, no auth.
- Frontend: shared `HomePage/LatestRoleplayPosts/RoleplayPostCard.tsx` (extracted verbatim); new page `pages/FeedPage/FeedPage.tsx` at `/feed` inside `Layout`; `getPostsFeed` in `api/api.ts`; «Вся лента →» link in the home «Живая лента» header.

- Owner follow-up: on `/feed` each post is ONE compact row (`pages/FeedPage/FeedPostRow.tsx`) styled after the profile «История постов» card (`ProfilePage/PostHistoryTab`): `ProfileCard` surface, gold location link, grey time, blue toggle, `sanitizePostHtml` for the full text. Collapsed: small avatar, author, location link, one-line ellipsis preview, time, AI mark. «Показать весь пост» expands the full text plus title, LVL and likes. The PostHistoryTab card itself was not extracted (different data shape: char_count / XP); only `ProfileCard` + `sanitizePostHtml` are shared, plus `getRarityColorClass` / `toPlainPreview` exported from `RoleplayPostCard.tsx`. Home widget cards unchanged.

## 4. Tasks
- [x] Backend: helper split, feed crud, schema, route.
- [x] QA: `tests/test_posts_feed.py`.
- [x] Frontend: card extraction, FeedPage, route, home link.
- [x] Docs: `docs/services/locations-service.md`.

## 5. Review / Verification
- `py_compile` crud/main/schemas/test: OK. `pytest --asyncio-mode=auto tests/test_posts_feed.py tests/test_latest_posts.py`: 27 passed (19 new + 8 existing).
- `npx tsc --noEmit`: OK. `npm run build`: OK.
- Live (localhost): API pages of 3 chain without overlap, `days=9` -> 422; `/feed` renders 12 cards (all local posts of 7 days), «Это все посты за последние 7 дней», filter «Жители» shows only NPC posts, 360px frame without horizontal overflow, no console errors; home header shows «Онлайн» + «Вся лента →» (`/feed`). «Показать ещё» not clickable live (only 12 posts locally < page size 20); pagination covered by tests and the API check.

- Follow-up (rows): tsc OK, build OK; live: 12 rows, expand/collapse works, 5 AI marks, 360px frame without horizontal overflow, no console errors.

## 6. Logging
[LOG] 2026-12-24 — PM: задача создана, запущен full-stack агент.
[LOG] 2026-12-24 — Full-stack: эндпоинт GET /locations/posts/feed (курсор before_id, 1–7 дней, 1–50 на страницу, фильтр игроки/жители), общая видимость и обогащение с /posts/latest.
[LOG] 2026-12-24 — Full-stack: 19 новых тестов, вместе с тестами /posts/latest — 27 passed.
[LOG] 2026-12-24 — Full-stack: страница /feed «Живая лента Эйдонэи», общая карточка поста, ссылка «Вся лента →» на главной; tsc и build проходят, живая проверка на localhost без ошибок.
[LOG] 2026-12-24 — Full-stack: по просьбе владельца посты на /feed — компактные строки с кнопкой «Показать весь пост» в стиле истории постов профиля; карточки на главной не тронуты; tsc, build и живая проверка пройдены.
[LOG] 2026-12-24 — PM: ревью пройдено (PASS), задача закрыта и закоммичена.
