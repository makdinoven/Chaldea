# FEAT-243: Добавление фишки задания при правке поста

## Status: DONE

## 1. Feature Brief (PM, RU)
Игрок забыл поставить фишку задания при публикации поста — сейчас в окне правки выбранные задания только для чтения (решение В1 FEAT-237). Владелец разрешил (2026-12-16) добавлять фишку правкой при условиях:
1. **Только добавление** — убрать или заменить уже выбранную фишку нельзя.
2. **Бюджет длины**: длины поста должно хватать на все фишки вместе с новой — то же правило, что при публикации (минимумы целей, резервы `write_chars` и т.п., плюс гейты и навыки поста).
3. **Задание должно быть взято до публикации поста** (accepted_at ≤ времени поста); пост засчитывается в цель так же, как если бы фишка стояла при публикации (те же проверки локации, цели, этапа, условий).
4. **Окно — 1 час** после публикации поста.
5. Посты в домах в задания не идут (как раньше). Одна цель — один пост: фишку цели, уже закрытой/засчитанной другим постом, добавить нельзя.

## 2. Analysis (EN)
- Edit path: `PUT /locations/posts/{id}` -> `crud.edit_post` (row lock, owner/admin limits, FEAT-159 gate budget,
  FEAT-160 history). Before this feature its budget ignored quest chips and skills.
- Publication path: `main.create_new_post` -> `crud.select_post_quest_objectives` (eligibility via
  `eligible_post_quest_objectives` + required intent) -> `required_symbols_for_post` -> `record_post_quest_objectives`
  -> background `crud.post_quest_events` (rp_post / write_posts* +1 / write_chars* share) with receipts
  `rpq:`/`rpc:{post}:{objective}`.
- House posts live in a separate table (`house_posts`, `houses.py`) and never carry chips.

## 3. Design (EN)
- `PostEditRequest.quest_objective_ids: Optional[List[int]]` = full chip set (None = untouched). Server enforces
  add-only, author-only, `POST_QUEST_CHIP_ADD_WINDOW_HOURS = 1` (evaluated in SQL; binds admins too), publication
  eligibility on the post's location with the post's granted `action_gates`, `accepted_at <= posts.created_at`.
- Budget of every edit = `required_symbols_for_post(merged gates, all chips' min_chars + 300 * skills)`.
- Crediting atomic: pqo rows + `process_quest_event_batch` (which commits) in the edit transaction; events from
  `post_quest_events` over all chips, filtered to the new ones (`edit_added_quest_events`). Transitions are
  notified in a background task after the commit. Response `quest_objectives_added`.
- `GET post-quest-options` gains `post_id` (edit mode: drops recorded chips and quests taken after the post).
- `quest_marks` carry `objective_type` + `min_chars` for the client budget.
- `PUT /houses/posts/{id}` refuses a non-empty `quest_objective_ids` (400).

## 4. Tasks (EN)
- Backend: `crud.py`, `schemas.py`, `main.py`, `houses.py`; tests `test_post_quest_chip_edit.py` (19), fixtures of
  5 edit test files get `post_quest_objectives` / `post_skill_uses` tables, two contract assertions updated.
- Frontend: `PostEditModal.tsx` (chips within the window, live publication budget, hint, timer lock),
  `PostActionsPicker.tsx` (`questBlocker`, `questSectionNote` props), `LocationPage.tsx` (edit options fetch,
  payload, toast), `types.ts` (`QuestMark.objective_type/min_chars`).
- Docs: `docs/services/locations-service.md` section «FEAT-243».

## 5. Verification (EN)
- py_compile of modified files: OK. Full locations suite in container (INTERNAL_SERVICE_TOKEN unset): 5721 passed, 9 skipped.
- `npx tsc --noEmit` and `npm run build` in the frontend container: OK.
- Live (localhost, character 761, temporary quest 999243): post without chip -> edit modal shows both chips and the
  hint; selecting both -> counter 503/700, save disabled; server also answered 400 with the same figure; save with
  the rp_post chip -> progress 1/1 completed, pqo row, receipt `rpq:990248:9992431`; removal -> 400; created_at
  moved back 2 h -> 403 window message (admin-owner); modal shows the chip locked and «Час после публикации
  прошёл…». Test data deleted afterwards.

## Review (EN)
**Verdict: PASS** (after one reviewer fix).

Checked: add-only / author-only / 1 h window evaluated in SQL on the locked row (binds admins); eligibility = publication
`select_post_quest_objectives` on the post's location with its granted gates; `accepted_at <= posts.created_at`;
budget via `required_symbols_for_post` (gates + all chips + 300 per skill); pqo rows + `process_quest_event_batch` in one
commit; receipts `rpq:`/`rpc:` + `uq_pqo_post_objective` (409) make replays no-ops; notifications in a background task
after the commit; publication path untouched (only `quest_marks` gained `objective_type`/`min_chars`, defaults keep the
schema backward compatible); houses refuse chips (400). Frontend: TS, Tailwind, no `React.FC`, Russian messages, errors
shown (options load error + retry, save errors inline), flex-wrap chips fit 360px.

PM decisions: (1) stricter budget on every edit — kept. (3) no presence requirement — kept (objective still checked
against the post's location).

**Fix (PM decision 2, double count).** The developer's version credited a later `write_chars*` chip with its even share
over ALL chips while the recorded one had already received the whole free text at publication (1600 chars -> 1600 + 800).
Receipts do not store amounts, so «the remainder» cannot be known without a schema change. Rule chosen (simplest that
guarantees no over-count): a post's free characters go to `write_chars*` chips ONCE — at publication or by the first edit
that adds such chips (several added together split evenly); a post that already holds a `write_chars*` chip refuses a new
one (400, `MSG_POST_QUEST_CHARS_TWICE`). `crud.select_added_post_quest_objectives`; frontend `PostEditModal` blocks the
chip with the same reason; docs updated. Tests: the old `test_new_char_chip_gets_its_share_of_all_chips` (which asserted
the double count) replaced by 3 tests (refusal, two chips added together split once + later write_posts ok, write_chars
after a non-char chip).

**Residual (for PM):** adding an `rp_post` / `write_posts*` chip to a post whose characters already went to a
`write_chars*` chip does not retroactively shrink that credit (with all chips at publication it would have been
smaller by the new reserve, e.g. 300). Kept deliberately: refusing would block the main «forgot the rp_post chip» case.
Concurrency: the `FOR UPDATE` is the transaction's first statement, so the later pqo read sees a concurrent edit's
committed chips; a lost race ends in 409 via the unique key.

Verification: py_compile OK; `test_post_quest_chip_edit.py` 21 passed; full locations suite (INTERNAL_SERVICE_TOKEN unset) 5723 passed, 9 skipped; `tsc --noEmit` 0,
`npm run build` OK. Live (localhost API, character 761, temporary quests 999301–999303, posts 999501–999503): options
with `post_id` drop the recorded chip; second write_chars -> 400; dropping a recorded chip -> 400; write_posts added ->
200, progress +1, receipt; replay -> `quest_objectives_added: []`; post 2 h old -> 403; two write_chars added together
on a fresh 1200-char post -> 600 + 600. Test data deleted.

## 6. Logging (RU)
[LOG] 2026-12-16 — PM: фича создана по решению владельца.
[LOG] 2026-12-16 — Backend Dev: правка поста принимает полный набор фишек заданий; добавление только автором в течение часа, проверки как при публикации, зачёт в одной транзакции с правкой; бюджет правки = публикационный (гейты + все фишки + навыки).
[LOG] 2026-12-16 — Frontend Dev: в окне правки — выбор забытых фишек в течение часа, живой бюджет, подсказка, заблокированные выбранные.
[LOG] 2026-12-16 — QA: 19 тестов в test_post_quest_chip_edit.py; фикстуры правки дополнены таблицами фишек и навыков.
[LOG] 2026-12-16 — Backend Dev: живая проверка на localhost пройдена, тестовые данные удалены; статус REVIEW.
[LOG] 2026-12-16 — Reviewer: найден двойной зачёт символов (вторая фишка «символы» получала долю поверх уже засчитанного); исправлено — символы поста засчитываются в фишки «символы» один раз, вторая такая фишка правкой отклоняется (бэкенд + окно правки + документация), 3 новых теста вместо старого.
[LOG] 2026-12-16 — Reviewer: живая проверка на localhost (API) пройдена, тестовые данные удалены; tsc и сборка — ок; вердикт PASS.

## 7. Summary (RU)
