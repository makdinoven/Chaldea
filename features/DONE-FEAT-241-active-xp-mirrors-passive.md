# FEAT-241: Активный опыт начисляется вместе с пассивным (1 к 1)

## Status: DONE

## 1. Feature Brief (PM, RU)
Активный опыт (за него покупаются и улучшаются навыки) сейчас ничем в игре не начисляется — только титулами и ручной выдачей админа. Игроки качают уровень (пассивный опыт) за мобов, бои, квесты, посты и т.д., а активный остаётся 0.

Решение владельца (2026-12-16): **всё, что даёт пассивный опыт, даёт столько же активного, 1 к 1** — мобы, бои, квесты, **посты** и любые другие источники (добыча, книги опыта и т.д.). Так проще считать и настраивать.

Титулы: у титула свои поля наград, им проставлено активный = пассивный (rare 150/150, legendary 400/400) — путь титулов не должен начислять активный опыт второй раз.

Задним числом — **да** (решение владельца 2026-12-16): каждому персонажу один раз активный += текущий пассивный (миграцией, идемпотентно).

## 2. Analysis (EN)

Every code path that INCREASES `character_attributes.passive_experience`:

| # | Path | Service / style | Sources feeding it |
|---|------|-----------------|--------------------|
| P1 | `PUT /attributes/{id}/passive_experience` (`main.update_passive_experience`) | character-attributes, sync ORM | locations `crud.award_post_xp_and_log` (RP posts in locations AND house posts — `houses.py` uses the same task; shrine/library post bonuses are XP-book multipliers applied before the call); party-service `_award_passive_xp` (party self-bonus + trickle for combat and posts) |
| P2 | `character-service crud.add_rewards_to_character` (`POST /characters/{id}/add_rewards`) | character, sync, raw SQL on shared table | battle-service PvE win (mobs, incl. dungeon fights and party fights — dungeon-service has no XP code of its own), battle-pass-service claims |
| P3 | `character-service crud.add_passive_xp` | character, raw SQL | `faction_rewards` rank XP deliveries |
| P4 | `economy_guild_crud` step 10a | character, raw SQL | guild hand-in XP |
| P5 | `locations-service crud.add_experience` | locations, async raw SQL | quest completion (`POST /quests/{id}/complete` incl. stage endings, boards, pools, couriers, region/world quests — all finish there), party turn-in (`commit=False`), NPC dialogue `give_xp` gift |
| T  | `character-service crud._grant_title_xp` | character, raw SQL | titles — writes passive + `reward_active_exp` itself |

Not gameplay gains (admin tools): `PUT /attributes/admin/{id}` (admin panel edit), `PUT /characters/admin/{id}` level-change sync (goes through the admin attributes route), `crud.raise_xp_to_level_thresholds` (normalisation after hand-set levels / steeper table).
No passive XP is written by inventory-service (gathering/crafting give profession XP; XP books and house buffs are multipliers resolved by the paths above), dungeon-service, user-service, skills-service, battle-service directly.

## 3. Architecture Decision (EN)

- Mirror at the write site, in the same statement, with the amount actually awarded (after the XP-book multiplier): P1 in the endpoint (`amount > 0` → `active += amount`), P2–P5 by adding `active_experience = COALESCE(active_experience,0) + :x` to the existing UPDATE. Each service keeps its style (sync ORM / sync raw SQL / async raw SQL).
- Negative/zero deltas never touch active (P1 `amount > 0` guard, P2/P5 `max(x, 0)`, P3/P4 already only run for `x > 0`).
- Titles (T) untouched: title pays its own `reward_active_exp` → no double grant.
- Admin tools are NOT mirrored (admin edits passive directly; owner did not ask to mirror; admin can also edit active in the same form).
- Book-boosted XP: active mirrors the boosted amount (1:1 with what landed in passive). Titles still keep «active not multiplied» (title path unchanged).
- Level-up logic untouched.
- Retroactive grant: character-attributes Alembic `010_active_xp_backfill` (down `009_add_stealth`): `active += passive` once for rows with passive > 0; downgrade no-op.

## 4. Tasks (EN)

1. [done] Mirror in P1–P5.
2. [done] Migration `010_active_xp_backfill`.
3. [done] Tests: attributes `test_passive_experience.py::TestActiveXpMirrorsPassive` (+, −, 0, refused deduction, NULL) and `TestActiveXpBackfillMigration` (upgrade math on SQLite, chain); `test_stealth_stat` head check relaxed to «single head»; character `test_xp_paths_real_session` (add_rewards mirrors incl. book, negative XP leaves active, zero XP, title no double), `test_econ_guild_api` (guild XP mirrored once), `test_factions_flows` (rank XP mirrored, hand-set passive not); locations `test_xp_books` (add_experience mirrors / negative), `test_quest_complete_real_session`, `test_dialogue_actions` (gift).
4. [done] Docs: character-attributes-service.md, character-service.md, locations-service.md, guides/skills-and-attributes.md.

## 5. Review (EN)

**Verdict: PASS** (Reviewer, 2026-12-16)

Owner confirmations (2026-12-16, relayed by PM):
1. XP books/boosts speed up passive AND active equally — active mirrors the boosted amount 1:1. This is what P1–P5 do (amount after the multiplier). Note: the title path (T) is unchanged and still multiplies only passive (`reward_active_exp` is not boosted) — left as is per §3 («titles untouched»); flagged to PM in case the owner wants titles boosted too.
2. Admin edits of passive XP / level are NOT mirrored; granting active XP (admin `POST /attributes/admin/{id}/grant_active_xp`, service `PUT /attributes/{id}/active_experience`) changes only `active_experience` — no passive change, no level check. Verified in code (neither path touches passive or calls character-service except the admin log) and pinned by new tests `TestActiveXpGrantLeavesLevelAndPassiveAlone` (3 tests, in `test_passive_experience.py`).

Path audit (independent grep of all services for `passive_experience` writes, raw SQL `UPDATE character_attributes`, callers of `PUT .../passive_experience` and `/add_rewards`):
- Writers found: attributes P1 endpoint, admin edit, unused `crud.update_passive_experience`; character-service `add_rewards_to_character`, `add_passive_xp` (faction rewards), `_grant_title_xp`, guild hand-in, `raise_xp_to_level_thresholds`, admin level sync; locations `add_experience`. P1 callers: locations post XP task, party-service `_award_passive_xp`. `/add_rewards` callers: battle-service (PvE win), battle-pass-service. No writes in battle/dungeon/battle-pass/inventory/user/autobattle/skills/notification/celery. → Matches §2; nothing missed.
- No double counting: no caller of P1 adds active itself (party-service only *deducts* active for squad cost, amount 0 now); no path both calls P1 and writes directly; titles pay only their own field.
- Negative/zero/NULL: guarded everywhere (`amount > 0`, `max(x,0)`, `COALESCE`).
- Migration: id `010_active_xp_backfill` (22 chars), down `009_add_stealth` = previous single head, pure `UPDATE character_attributes SET active_experience = ...` — touches only that column, no DDL/FK/ENUM; downgrade no-op (documented). Locally applied (head = 010).
- Level-up logic untouched.
- Tests read values back from the table (no silent-failure fixtures); SQLite fixtures that lacked `active_experience` were fixed by the developer. Remaining fixtures without the column (law/reputation/customs/shadow/titles/mob_hp worlds) do not exercise XP gains.

Checks: py_compile OK on all changed files. Full suites: character-attributes 1059 passed (+3 new tests → file 14 passed), character-service 11594 passed / 2 skipped, locations-service 5664 passed / 9 skipped (asyncio-mode=auto). 0 failures.
Live (localhost): `add_rewards` xp 15 (battle-reward path) and P1 +8 (post path) on char 678: passive 62→77→85, active 62→77→85; char 761 reward +20 → profile shows «Актив. опыт 1 173»; skill upgrade with a temporary cost 200 spent 100 active, passive and level unchanged. All test data restored (attributes, skill level, skill cost, cumulative stat).

Found (pre-existing, not FEAT-241): skill upgrade at max level charges active XP before returning 409 → added to `docs/ISSUES.md` (MEDIUM). More visible now that everyone has active XP.

## 6. Logging (RU)
[LOG] 2026-12-16 — PM: фича создана по решению владельца.
[LOG] 2026-12-16 — Backend Dev: найдено 5 путей начисления пассивного опыта (эндпоинт атрибутов, add_rewards, награды рангов фракций, гильдия, add_experience в локациях); во все добавлен активный 1 к 1, титулы и админские правки не трогаются.
[LOG] 2026-12-16 — Backend Dev: миграция 010_active_xp_backfill (активный += пассивный один раз), прогнана локально.
[LOG] 2026-12-16 — Backend Dev: тесты дописаны, живая проверка на локалке: пост +8/+8, награда за бой +15/+15; следы проверки убраны.
[LOG] 2026-12-16 — Backend Dev: полные прогоны: character-attributes 1059 passed, character-service 11594 passed, locations-service 5664 passed (последние падения — старые ожидания тестов, исправлены и перепроверены по файлам). В SQLite-фикстурах add_rewards/золота/уровней не было колонки active_experience — UPDATE молча падал (исключение глушится в add_rewards_to_character), колонку добавили, XP читается из таблицы.

[LOG] 2026-12-16 — Reviewer: независимо перепроверены все сервисы на запись пассивного опыта — пропущенных путей нет, двойного начисления нет, отрицательные и NULL обработаны.
[LOG] 2026-12-16 — Reviewer: подтверждения владельца записаны: книги опыта ускоряют пассивный и активный 1 к 1; выдача активного опыта (админка и сервисный PUT) не трогает пассивный и уровень — добавлены 3 теста на это.
[LOG] 2026-12-16 — Reviewer: миграция 010 проверена (id 22 символа, предыдущая голова 009, меняет только active_experience).
[LOG] 2026-12-16 — Reviewer: прогоны: character-attributes 1059 passed (+3 новых), character-service 11594 passed, locations-service 5664 passed; py_compile OK.
[LOG] 2026-12-16 — Reviewer: живая проверка на локалке: награда за бой и пост дают пассивный и активный поровну, в профиле «Актив. опыт» виден, улучшение навыка тратит активный опыт без смены уровня; тестовые данные откачены.
[LOG] 2026-12-16 — Reviewer: обнаружен баг (улучшение навыка на макс. уровне списывает опыт и отвечает 409), добавлен в ISSUES.md.
[LOG] 2026-12-16 — Reviewer: вердикт PASS.

## 7. Summary (RU)
