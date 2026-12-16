# FEAT-244: Гейт, который требует фишка задания, входит в её минимум

## Status: DONE

## 1. Feature Brief (PM, RU)
Пример владельца (2026-12-16): цель задания «Вернитесь и отдайте брёвна — пост 500 символов в локации НПС». Игрок ставит фишку задания, фишка автоматически добавляет гейт «Диалог с НПС» (500), и минимум поста становится 1000 — хотя в задании написано 500. Ожидание игрока и владельца: в задании написано 500 — значит пост на 500.

Решение (PM, по смыслу запроса владельца): если гейт добавлен **потому что его требует выбранная фишка задания**, его стоимость не складывается с минимумом цели, а **входит в него** — для этой пары берётся большее из двух (минимум цели и цена гейта). Гейты, которые игрок выбрал сам (не требуемые фишкой), и другие фишки по-прежнему добавляются сверху. Если один гейт нужен нескольким фишкам — он покрывается один раз. Правило одинаково при публикации и при правке поста (FEAT-243). Тексты уже залитых заданий, где писали «доклад от 300, всего от 800» (обход старой арифметики), — отдельно проверить и при необходимости поправить.

## 2. Analysis (EN)
- Budget: `crud.required_symbols_for_post` = max(300, Σ gate costs + Σ chip min_chars [+ 300/skill]); used by
  `main._validate_intent_post` (create + move_and_post) and `crud.edit_post` (FEAT-243). Frontend mirror
  `requiredSymbolsForPost` (`gateConstants.ts`) in `PostCreateForm` and `PostEditModal`.
- Objectives declare a required action via `rp_post` params `intent` / `intent_target_id`
  (`eligible_post_quest_objectives`, `select_post_quest_objectives` -> 400 «отметьте в посте действие»). The composer
  `toggleQuest` auto-selects that gate target (`PostCreateForm`).
- Crediting: rp_post events carry the post's whole length (`_rp_post_params_match`: chars >= min_chars); the
  `write_chars*` share (`post_char_counter_share`) subtracted gates + rp minimums separately.

## 3. Design (EN)
- New pure `crud.quest_gate_overlap(gates, chips)`: each rp_post chip with an intent requires one gate unit
  `(intent, target)` or `(intent, any)` (targetless intent / no target). Chips on the same unit form a group; overlap
  = Σ over groups min(unit cost, largest min_chars in the group). An `(intent, any)` group of a targeted intent whose
  every target is claimed by specific-target chips joins the first of them. Units nobody requires, counters,
  skills, chips without intent stay additive.
- `required_symbols_for_post(gates, quest_min_chars, quest_chips=None)` subtracts the overlap (old signature unchanged).
- `post_char_counter_share` subtracts the same overlap from the gate cost -> free chars = length - budget w/o counters.
- Chip rows carry `intent` / `intent_target_id` everywhere they feed the budget: `_selected_post_objectives`,
  `post_recorded_quest_objectives`, `quest_marks_for_posts` + `schemas.QuestMark` (optional fields, additive).
- Frontend: `questGateOverlap` mirror; `requiredSymbolsForPost(gates, mins, chips, targetsKnown)`; edit modal passes
  `targetsKnown=false` (held gates' target ids are not on the wire; the server validated the units).

## 4. Tasks (EN)
- [x] Backend: overlap + budget + share + chip intent fields (crud.py, main.py, schemas.py).
- [x] Frontend: mirror in gateConstants.ts, PostCreateForm.tsx, PostEditModal.tsx, types.ts.
- [x] Tests: tests/test_post_quest_gate_overlap.py (pure, share, create path); test_post_quest_chip_edit.py::TestGateInsideChip.
- [x] Docs: docs/services/locations-service.md (FEAT-244 section).

## 5. Verification (EN)
- py_compile OK; full locations-service pytest in container (INTERNAL_SERVICE_TOKEN unset); `npx tsc --noEmit` OK,
  `npm run build` OK.
- Live (localhost, Аэлис @197, «Знак Скитальца» objective 990032 min 500 + dialogue with Петя): composer shows
  «минимум 500 симв.» / «500 / 500 символов»; a 500-char post was accepted and the objective credited. Test post and
  its rows deleted, objective progress back to its original 1/1.

## 6. Logging (RU)
[LOG] 2026-12-16 — PM: фича создана по замечанию владельца.
[LOG] 2026-12-16 — Backend/Frontend Dev: гейт, требуемый фишкой задания, теперь входит в её минимум (публикация, перенос, правка); доля «символов» считается так же; фронт-зеркало в составителе и окне правки.
[LOG] 2026-12-16 — Backend/Frontend Dev: тесты написаны, полный прогон locations-service, tsc и build зелёные; живая проверка на локалке — счётчик 500, пост на 500 принят и засчитан, следы убраны. Статус REVIEW.

## Review (Reviewer, 2026-12-16)

**Verdict: PASS** (with one fix applied by the reviewer, see below).

#### Findings
- Rule implemented as specified: `quest_gate_overlap` subtracts Σ over required units min(unit cost, group max
  min_chars); unrequired gates, other targets, counters, skills, chips without intent stay additive. «Any target»
  chips group per intent and join the first specific group only when every target is claimed. Applied on create,
  `move_and_post`, `edit_post` (FEAT-243) and the `write_chars*` share (publication and `edit_added_quest_events`).
  `required_symbols_for_post(gates, quest_min_chars)` keeps the old 2-arg behaviour.
- No objective is credited below its own `min_chars`: the budget is ≥ the largest minimum of every group, and the
  engine still checks `chars >= min_chars` per rp_post event (`test_engine_still_checks_each_minimum`).
- Gate moderation, intent validation (`select_post_quest_objectives`, `_gate_has_intent`), house posts untouched.
- Server/client parity: fuzzed 4000 random gate/chip sets (incl. invalid chips) through `crud` and the bundled
  `gateConstants.ts` — 0 mismatches (`targetsKnown=true`). For the edit modal (`targetsKnown=false`, synthetic
  target ids) — 0 mismatches on every chip set the server accepts, never stricter.
- **Issue (fixed): edit modal could be looser.** With `targetsKnown=false` the modal took a NEW chip as covered by
  any held gate of the same type: post holds «Диалог с НПС → A», the chip needs «→ B» — modal showed min 500
  (471 of 2317 invalid fuzz sets were looser), server answered 400. Fix: `post_quest_options_for_edit` now returns
  `intent_held` (the post holds the exact unit, target included; `_gate_has_intent` over `gate_list_for_post`),
  `schemas.PostQuestOption.intent_held: Optional[bool] = None` (additive), `types.ts`, and the modal's
  `questBlocker` blocks such a chip with «Нужно действие «…» с целью «…», объявленное в этом посте». Recorded chips
  are always covered (action_gates rows are never deleted — only expired), so with the fix the modal equals the server.
- Added tests: `test_post_quest_chip_edit.py::TestGateInsideChip::test_edit_options_say_whether_the_unit_is_held`;
  `test_post_quest_gate_overlap.py::TestMoveAndPostPath::test_hand_in_on_arrival` (move_and_post had no FEAT-244 test).
- Frontend rules: TS only, no new styles (one string changed), no React.FC, errors in Russian.
- LOW (not fixed, design edge): in an edit with pending/requested gates, an «any target» chip's grouping counts the
  pending targets too (same on server and client), so it may «cover» a not-yet-granted target.
- Note: `docs/guides/skills-and-attributes.md` is also modified in the working tree — not part of FEAT-244.

#### Automated Check Results
- [x] `py_compile` (crud, main, schemas, 3 test files) — PASS
- [x] `pytest` locations-service full suite (INTERNAL_SERVICE_TOKEN unset) — PASS, 5748 passed, 9 skipped, 0 failed (36 min)
- [x] FEAT-244/243/237 suites after the fix — PASS, 75 passed
- [x] `npx tsc --noEmit` — PASS
- [x] `npm run build` — PASS
- [x] `docker compose config` — PASS
- [x] Live verification (localhost, Chrome, own tab, Аэлис @197) — PASS: chip «Знак Скитальца» 500 + dialogue Петя →
  «минимум 500 симв.»; chip at 800 + trade with Лина Инверс → «минимум 1200 симв.» / «0 / 1200 символов»; edit modal
  of post 990219 (chip + held dialogue) → «минимум 500 симв.», closed without saving. Objective params and progress
  restored (500, 1/1); no posts / gates / chip rows created.

[LOG] 2026-12-16 — Reviewer: проверка FEAT-244; правило совпадает на сервере и фронте (4000 случайных наборов, 0 расхождений).
[LOG] 2026-12-16 — Reviewer: найдено — окно правки могло показать минимум ниже сервера (фишка на другую цель того же действия); исправлено полем `intent_held` в опциях правки, тест добавлен.
[LOG] 2026-12-16 — Reviewer: добавлен тест на перенос с постом (move_and_post); py_compile, полный pytest, tsc, build — зелёные.
[LOG] 2026-12-16 — Reviewer: живая проверка на локалке — 500, 1200 и окно правки 500; задание и прогресс возвращены как были. Вердикт PASS.

## 7. Summary (RU)
