# FEAT-264 — Страница «Администрация»

Status: DONE

## 1. Feature Brief (RU)
Владелец (2026-12-24): «Администрация — это отдельная страница со списком админов, кто есть кто и т.п.» Делаем сейчас.

Решения PM (дефолты, владелец может поправить):
- Публичная страница (видна всем, включая гостей? — да, это витрина команды; если для гостей сайт закрыт роутингом — как у остальных страниц).
- В списке: все пользователи с ролями Admin / Moderator / Editor (не User). Карточка: аватар, никнейм, роль (role_display_name), строка «За что отвечает» (до 200 символов), кнопки «Профиль» (/user-profile/:userId) и «Написать» (личные сообщения — как это делается в мессенджере сайта).
- Группировка по ролям сверху вниз: Администраторы, Модераторы, Редакторы; внутри — по `staff_order`, затем по нику.
- В админке (страница управления пользователями и ролями) админ задаёт каждому сотруднику: «За что отвечает», порядок, «Скрыть со страницы».
- Тексты RU, мир — Эйдонэя, без «Халдеи».

## 2. Analysis
- Roles live in user-service: `roles` (user 0, editor 20, moderator 50, admin 100), `users.role_id` FK + legacy `users.role` string, custom `users.role_display_name`.
- Role management is strict admin-only (`crud.require_admin`), not permission-based; the staff editor follows the same rule.
- `GET /users/{user_id}` is registered last in `main.py`, so `/users/staff` does not collide.
- DM start pattern: `createConversation({type:'direct', participant_ids:[id], title:null})` from `messengerSlice`, then `navigate('/messages')` (UserProfilePage, FriendsSection).
- Admin users page: route `admin/users-roles` → `components/Admin/RbacAdminPage/UsersTab.tsx` (expandable rows).

## 3. Design
- **Storage:** three columns on `users` (migration `0041`): `staff_duties VARCHAR(200) NULL`, `staff_order INT NOT NULL DEFAULT 0`, `staff_hidden BOOL NOT NULL DEFAULT 0`. Strictly 1:1 with an account, read together with role/avatar in one query, no FK/index needed (avoids the MySQL FK-index gotcha). Separate table rejected as unnecessary.
- **`GET /users/staff`** (public): join `roles`, `level >= 20`, not hidden; order `level desc, staff_order, username`; limit 200. Schema `StaffMemberPublic` has only public fields.
- **`PUT /users/admin/staff/{user_id}`** (`require_admin`): partial `StaffProfileUpdate` (StrictStr/StrictInt/StrictBool), RU 422 for length >200, order outside 0–9999, null hidden/order; 404 unknown user; 400 for non-staff. No new permission (consistent with role management, no migration/test seed needed).
- `AdminUserItem` gains the three fields so the admin page can prefill.
- **Frontend:** `api/staff.ts`; `components/AdministrationPage/{AdministrationPage,StaffCard}.tsx`; route `/administration` in `App.tsx`; staff block in `UsersTab.tsx` (only for roles level ≥ 20).

## 4. Tasks
1. Backend: model + migration 0041 + schemas + endpoints — DONE
2. QA: `tests/test_staff_page.py` (26 tests) — DONE
3. Frontend: page, card, route, admin editor — DONE
4. Docs: `docs/services/user-service.md`, unrelated bug to `docs/ISSUES.md` — DONE

## 5. Verification
- `py_compile` on main.py, schemas.py, models.py, migration — OK.
- `pytest tests/` in `user-service` container (CI flags: none) — 911 passed, 5 skipped (26 new).
- `alembic upgrade head` → 0041 on local MySQL; downgrade -1 / upgrade round-trip OK.
- `npx tsc --noEmit` — exit 0; `npm run build` — OK.
- Live (Chrome, localhost): `/administration` renders 3 sections, 11 cards, no console errors, no horizontal overflow (also in a 360px iframe); admin page saved «За что отвечает» with a success toast and the text appeared on the public page.

## 6. Logging
[LOG] 2026-12-24 — PM: задача создана, запущен full-stack агент.
[LOG] 2026-12-24 — Full-stack агент: добавлены поля staff_* в users (миграция 0041), эндпоинты GET /users/staff и PUT /users/admin/staff/{id}.
[LOG] 2026-12-24 — Full-stack агент: написаны тесты test_staff_page.py (26), весь набор user-service зелёный (911 passed).
[LOG] 2026-12-24 — Full-stack агент: страница /administration и редактор карточки в «Пользователи и роли» готовы; tsc и build проходят.
[LOG] 2026-12-24 — Full-stack агент: живая проверка в Chrome пройдена; тестовая строка оставлена у локального админа «S».
[LOG] 2026-12-24 — Full-stack агент: обнаружен баг (название роли не сохраняется в админке), добавлен в ISSUES.md.
[LOG] 2026-12-24 — PM: баг с названием роли исправлен (бэкенд принимает role_display_name), 2 теста, удалён из ISSUES.md.
[LOG] 2026-12-24 — PM: ревью пройдено (PASS), задача закрыта и закоммичена.
