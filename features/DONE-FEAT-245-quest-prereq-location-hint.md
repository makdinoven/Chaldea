# FEAT-245: Локация требуемого задания в условиях квеста

## Status: DONE

## 1. Feature Brief (PM, RU)
Запрос владельца (2026-12-16): если в условиях задания написано, что для него нужно другое задание («Требуется задание «X»»), рядом показывать, где это задание берут: локацию (и, по возможности, НПС / доску). Не показывать, если у требуемого задания стоит галочка «скрыть» — чтобы начало скрытых цепочек не было легко разгадать. Показ — везде, где игрок видит условие «требуется задание» (карточка задания у НПС / на доске, журнал, недоступные задания и т.п.).

## 2. Analysis (EN)
- No quest-level «скрыть» flag existed. Existing "hidden" notions: `discovery_hidden_until_met` (place quests), dialogue answer «скрыть ответ» (`show_locked`), faction quests (`faction_id`, title already masked as «предыдущее задание»), `is_active`. Owner chose a NEW checkbox (option A).
- Requirement lines come from `quest_requirements.evaluate` (`RequirementResult{kind,text,met}`), consumed by `crud._quest_cards` (NPC list, boards, item notes, finds, GM offers), board access (`crud.board_access`), dialogue options (`locked_reason` string only).
- A quest has exactly ONE source (`source_type` + `npc_id` / `board_id` / `place_location_id`), so one hint per line; no «и др.» case.

## 3. Design (EN)
- New column `quests.hide_source_hint` BOOLEAN NOT NULL DEFAULT 0 (migration `083_quest_hide_source_hint`), admin CRUD + `QuestRead`.
- `RequirementResult.source_hint: Optional[str]`; `as_dict()` adds the key only when present (old shapes unchanged).
- Hint only on an unmet, non-negated `quest_completed` line. Text: «Где взять: {location} — {npc}» / «Где взять: {location} — доска «{board}»» / «Где взять: {location}» (visible find).
- No hint when the required quest is: missing, inactive, closed world quest, faction quest, `hide_source_hint`, place with `discovery_hidden_until_met`, item / personal source, board deleted / inactive / faction board, NPC dead / deleted / unplaced.
- Batching: `RequirementContext.source_hints(ids)` = ONE query (quests + characters + quest_boards + Locations x3), cached; warmed in `prefetch` and in `crud.quest_requirement_results` for every prerequisite of the list not yet completed by the character. Query failure -> warning + no hint.
- `locked_reason` strings are unchanged; dialogue answers keep showing only the string (no hint).

## 4. Tasks (EN)
1. Backend: model, migration, schemas (`QuestCreate/Update/Read.hide_source_hint`, `QuestRequirementRead.source_hint`), crud create/update, `quest_requirements` hints. DONE
2. Frontend: `QuestEditor` checkbox «Скрыть, где берут это задание»; `types/quests.ts` `source_hint?`; new `CommonComponents/QuestRequirementText.tsx` used in `NpcQuestsModal`, `QuestOfferCard`, `QuestBoardModal`. DONE
3. QA: `tests/test_quest_prereq_source_hint.py` (27 tests); alembic head pins bumped to 083 in 7 test files; shared NPC golden (`test_quest_boards_qa.NPC_LIST_GOLDEN`) gets the additive `source_hint`; `test_dialogue_conditions` query budget counts the hint read as its own kind (<= 1 per node). DONE
4. Docs: `docs/services/locations-service.md` section FEAT-245. DONE

## 5. Review notes (EN)
- Diff is separate from FEAT-244: crud.py hunks only in `create_quest` (one kwarg), `update_quest` (one if) and `quest_requirement_results` (one line); schemas.py only quest admin schemas + `QuestRequirementRead`; no touch of post/gate files.

## Review (EN)

### Findings
1. **N+1 / wasted reads (fixed by Reviewer).** `evaluate()` warmed hints through `prefetch()` per call, so (a) the take conditions of every quest in a list, (b) the access conditions of every board in `board_access`, (c) every candidate in `quest_notify.build_unlock_messages` each issued their own hint query; dialogue options (`filter_dialogue_options`, `apply_dialogue_option`) paid one hint query per node for a string they never show (the dev raised the dialogue query budget 7 -> 8 to make room).
   Fix: `prefetch()` no longer reads hints; `evaluate(..., source_hints=True)` warms its own list; `crud.quest_requirement_results` warms prerequisites + take conditions of the whole list in one read; `crud.board_access` warms all boards' conditions in one read; dialogue + unlock notices pass `source_hints=False` (no read). New helper `quest_requirements.hint_quest_ids`. `test_dialogue_conditions` restored to its original budget (<= 7, untouched vs HEAD). 3 new tests in `test_quest_prereq_source_hint.py::TestBatchingReview` (take conditions of 3 quests = 1 read; 2 boards = 1 read; verdict-only = 0 reads).
2. **Leaks — none found.** Hint only for unmet non-negated `quest_completed`; faction quest (title already masked), `hide_source_hint`, inactive, closed world, hidden find, item/personal, deleted/inactive/faction board, dead/non-NPC/unplaced giver -> no key. `locked_reason` strings unchanged; dialogue 403 text unchanged. Endpoints carrying `requirements[]`: NPC quests, boards, item notes, finds, GM offers (all `_quest_cards` -> same rules), board access. Note (not a leak by current rules): a giver on a ship / sea-zone location is named like any other location.
3. **Migration** `083_quest_hide_source_hint` (26 chars) -> `082_repeat_quest_deadlines`, single head; BOOLEAN NOT NULL server_default 0 + ORM default False; idempotent; MySQL 8 ADD COLUMN at the end = INSTANT, quests table tiny — no lock risk. Local DB already at 083.
4. **Admin** create/update/read round-trip the flag (`None` = unchanged on update); no new endpoints, RBAC unchanged.
5. **Frontend** TS, Tailwind tokens (`text-gold-light`, `accent-gold`, `rounded-card`), no React.FC, wraps (`min-w-0 break-words`) at 360px, Russian text. Hint shown only when unmet, so the parent `line-through` never applies.
6. **Test edits** — head pins 082 -> 083 in 7 files: required by the new migration. Golden NPC list: additive key on an unmet prerequisite whose giver is placed — correct by design. Dialogue budget change: reverted (see 1).

### test_houses
The 2 `test_houses` failures were not reproduced in the Reviewer's runs. The 3 failures of the first full run (`TestOrderGuard` x2, `TestEmittersQA` x1) use `inspect.getsource(crud...)` and broke only because crud.py was edited mid-run; they pass alone and in the clean run.

#### Automated Check Results
- [x] `py_compile` (crud, quest_requirements, quest_notify, schemas, models, 083) — PASS
- [x] focused pytest (source_hint + dialogue_conditions + boards_qa) — 184 passed
- [x] full locations pytest (clean run after fixes, INTERNAL_SERVICE_TOKEN unset) — 5778 passed, 9 skipped, 0 failed (27 min) — PASS
- [x] `npx tsc --noEmit` — PASS
- [x] `npm run build` — PASS
- [x] Live (localhost, Chrome): NPC «Петя» quest list shows «Где взять: Лагерь Теней — Дастин Дурлэ» under «задание «Испытание глубин»»; ticking «Скрыть, где берут это задание» on 990019 + save -> key gone from the API, editor reloads the flag as checked; unticked + saved -> hint back; DB `SUM(hide_source_hint)=0`; no console errors. — PASS

### Verdict: PASS (after Reviewer fixes)

## 6. Logging (RU)
[LOG] 2026-12-16 — PM: фича создана по запросу владельца.
[LOG] 2026-12-16 — Backend/Frontend Dev: анализ — галочки «скрыть» у самого задания нет; найдено несколько разных «скрытых» флагов, работа остановлена до выбора владельцем (вопрос передан PM).
[LOG] 2026-12-16 — PM: владелец выбрал новую галочку «Скрыть, где берут это задание».
[LOG] 2026-12-16 — Backend/Frontend Dev: колонка quests.hide_source_hint (миграция 083), подсказка «Где взять: …» в требованиях (один запрос на список), галочка в редакторе, компонент строки требования; 27 тестов, полный набор, tsc и build пройдены, проверено вживую на localhost. Статус REVIEW.

[LOG] 2026-12-17 — Reviewer: утечек нет (фракции, скрытые, находки, предложения ГМа, доступ к доскам проверены); миграция 083 безопасна (26 символов, одна голова, INSTANT ADD COLUMN).
[LOG] 2026-12-17 — Reviewer: найден N+1 — подсказки читались отдельным запросом на каждое условие взятия, каждую доску и каждое уведомление; диалоги платили лишний запрос. Исправлено: один запрос на список/доски, диалоги и уведомления без запроса; бюджет запросов диалога возвращён к исходному (≤7); +3 теста.
[LOG] 2026-12-17 — Reviewer: падения test_houses не воспроизвелись; 3 падения первого прогона — из-за правки crud.py во время прогона (тесты читают исходник), по отдельности и в чистом прогоне проходят.
[LOG] 2026-12-17 — Reviewer: tsc, build, py_compile — ок; вживую на localhost подсказка показывается, галочка её прячет, галочка снята обратно. Полный набор: 5778 прошло, 0 упало. Вердикт: PASS.

## 7. Summary (RU)
