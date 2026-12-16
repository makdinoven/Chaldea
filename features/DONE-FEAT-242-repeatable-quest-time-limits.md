# FEAT-242: Лимит времени для ежедневных и еженедельных заданий

## Status: DONE

## 1. Feature Brief (PM, RU)
Сейчас ежедневные и еженедельные задания можно набрать у доски и выполнять сколько угодно долго — например, копить дейлики несколько дней и сдать огромной пачкой. Это не столько абуз, сколько странность для мира: «патруль на сегодня», сделанный через полгода.

Решение владельца (2026-12-16):
- ежедневное задание — срок **сутки** с момента взятия;
- еженедельное — срок **7 дней** с момента взятия;
- если не успел — задание **тихо снимается, без штрафа** (без провала с последствиями, без потери репутации/предметов); взять снова можно по обычным правилам повтора;
- правило действует для всех повторяемых daily/weekly, в том числе уже залитых на проде (Орос, Шепшир) и будущих; если у задания уже задан свой срок короче — действует свой.

## 2. Analysis (EN)
- FEAT-221 machinery (locations-service `quest_failure.py`): `deadline_at` fixed at accept in `crud._new_character_quest`
  (used by solo and party accepts); expiry is lazy (`refresh_character` on every player path) + background
  `sweep_once` (`expire_due` -> `fail_rows(REASON_TIMEOUT)`, a penalising failure: courier penalties, retake
  cooldown / final, «Проваленные», failure notification). No "fail ending" concept exists.
- Repeat types: `quests.quest_type` in standard / daily / weekly / repeatable. Daily blocks retake only when completed
  in the current UTC day, weekly — in the current week (`_completed_blocks`); failures block only via
  `retry_cooldown_minutes` / `fail_is_final` of PENALISING reasons (`last_failures`).
- Courier quests = non-empty `issue_items` (FEAT-229): abandon/failure = theft with penalties; left untouched.
- UI: the journal already shows a countdown (`QuestTimer`) for any row with `seconds_left`.

## 3. Design (EN)
- `quest_failure.accept_deadline(quest_type, own_limit, issue_items, now) -> (deadline, quiet)`: daily 24 h / weekly
  7 d unless the own limit is shorter or equal (then it is a regular FEAT-221 timeout) or the quest is a courier one.
- New column `character_quests.quiet_expiry` (fixed at accept, like the deadline, so later admin edits of the quest
  do not change what happens to an already taken row).
- `expire_due` routes quiet rows / runs to `expire_quietly`: status `'expired'` (a new terminal status, like
  `'abandoned'`), `failed_at` = deadline, `fail_reason = 'expired'`, stage path closed, empty party run closed with
  reason `expired`. Not in FAIL_REASONS / PENALISING_REASONS -> no penalties, no cooldown, not in «Проваленные».
- Neutral notification `kind = 'expired'`; turn-in / abandon of an expired row answer «Срок задания истёк»
  (abandon: `failed: false`).
- `GET /quests/active` + `expires_quietly`; frontend timer texts + `abandonCountsAsFailure` respect it.
- Migration `082_repeat_quest_deadlines`: column + back-fill of active daily/weekly non-courier rows without a deadline.

## 4. Tasks (EN)
1. Backend (locations-service): accept_deadline, quiet expiry, notification, abandon/turn-in texts, schema field,
   migration 082. — done
2. Frontend: `questModel.ts` (`expires_quietly`, `abandonCountsAsFailure`), `QuestTimer.tsx` texts. — done
3. QA: `tests/test_repeat_quest_deadlines.py`. — done
4. Docs: `docs/services/locations-service.md` section FEAT-242. — done

## 5. Review notes (EN)
- An item-note daily (`source_type = 'item'`, note consumed at accept) that expires loses the note, same as a plain
  abandon — acceptable.
- Quest cards on boards / NPC lists: added by Reviewer (PM request) — «Ежедневное: срок — сутки с момента взятия» /
  «Еженедельное: срок — 7 дней с момента взятия» (`QuestRepeatDeadlineHint`).

## Review (EN)
**Verdict: PASS** (2026-12-16, Reviewer)

Checked:
- Expiry paths: lazy `refresh_character` and `sweep_once` both go through `expire_due`, which now routes `quiet_expiry`
  rows / runs to `expire_quietly` (status `expired`, no `claim_penalties`, stage path closed, empty run closed with
  reason `expired`). Party run: all rows share deadline + quiet flag (same `now` in `_new_character_quest`), the whole run
  is taken along.
- `expired` is never treated as completed/failed: `_completed_blocks`/`last_completed` read `completed`, `last_failures`
  and «Проваленные» read `failed`; player status falls through to `available`; `active_slot` (computed column) is NULL
  for `expired` -> immediate retake. Pools: a rotated-out quest is hidden once no longer active (same as abandon).
- Grep of every reader of `character_quests.status`: other services (battle-pass `completed` count, character-service
  factions `completed`) and locations modules (region stats `completed`/`failed`, requirements, notify, riddles, party,
  stages, world, courier settle by `penalty` key) — no list/enum that mishandles `expired`. Frontend: fail-reason labels
  are only used by «Проваленные» (failed rows only); `kind: 'expired'` falls into the generic `string` branch.
- Abandon of a live daily is still a plain `abandoned` (backend `quest_has_fail_rules` is quest-level, not deadline-based;
  frontend `abandonCountsAsFailure` now matches). Turn-in / abandon of an expired row -> «Срок задания истёк», abandon
  `failed: false`.
- Migration 082: revision id 26 chars, down_revision `081_same_account_cleanup` (081 is the previous head), column added
  only when missing, BOOLEAN NOT NULL server_default 0, back-fill only `deadline_at IS NULL` rows -> idempotent; never
  imports app code. Prod effect: active non-courier dailies taken >24 h ago (weeklies >7 d) are removed quietly by the
  first sweep after deploy, one neutral notification each — accepted by the owner.

Fix / addition by Reviewer (PM request): limit line on quest cards before accept — `types/quests.ts`
(`QUEST_REPEAT_LIMIT_MINUTES`, `repeatDeadlineText`, mirror of `accept_deadline`: daily/weekly, no issued items, own
limit shorter/equal hides it), new `components/CommonComponents/QuestRepeatDeadlineHint.tsx` (Tailwind, TS, no React.FC,
wraps at 360px), used in `NpcQuestsModal.tsx` and `QuestOfferCard.tsx` (board note detail, GM offers, item notes). Docs
section updated.

Checks:
- `py_compile` of all changed backend files + migration + new test — OK.
- locations-service full suite (container, `INTERNAL_SERVICE_TOKEN` unset): **5702 passed, 9 skipped** (27 min locally).
- Other services: not affected (they only read `status = 'completed'`), not re-run.
- Frontend container: `npx tsc --noEmit` — 0 errors; `npm run build` — OK.
- Live (localhost, own tab, character Аэлис 761, temporary gates): NPC «Петя» cards show «Ежедневное: срок — сутки с
  момента взятия»; accepted «[FEAT-230] Житель: поручение 1» -> `deadline_at` +24 h, `quiet_expiry = 1`; journal
  «Осталось 23 ч 59 мин» + «Не успеете — задание снимется без штрафа…»; deadline moved to the past -> abandon answered
  `{"detail":"Срок задания истёк","failed":false}`, row `expired`/`expired`, not in active, not in «Проваленные»,
  notification «Срок задания «…» истёк — оно снято без штрафа», NPC list `player_status: available`; retake -> 200.
  Cleanup: test rows 999956/999957, notification 1480, gates 246/247 deleted.

Notes / risks:
- Locations suite took 27 min locally; if CI is similar it may approach the job time limit — worth watching on push.
- Leftover from the dev's earlier live check: notifications 1475/1476 for user 4 (local only, harmless).

## 6. Logging (RU)
[LOG] 2026-12-16 — PM: фича создана по решению владельца.
[LOG] 2026-12-16 — Backend Dev: срок 24 ч / 7 д при взятии daily/weekly (свой более короткий — главнее, курьерские не трогаем), тихое снятие по сроку (статус expired, без штрафа и отката), нейтральное уведомление, миграция 082 с бэкфиллом активных.
[LOG] 2026-12-16 — Frontend Dev: таймер в журнале для таких заданий пишет «снимется без штрафа» / «Срок истёк»; отказ от такого задания не помечается как провал.
[LOG] 2026-12-16 — QA: tests/test_repeat_quest_deadlines.py (22 теста) — зелёные; полный прогон locations: 5695 passed, 7 упали — 6 закреплённых голов alembic (обновлены на 082) и 1 тест пулов, где взятый дейлик держится дольше суток (срок продлён в тесте); после правок 546/546 в затронутых файлах.
[LOG] 2026-12-16 — Backend Dev: живая проверка на localhost: дейлик взят — срок +24 ч, в журнале «Осталось 23 ч 59 мин» и «снимется без штрафа»; срок сдвинут в БД — задание тихо снято (expired, без штрафа, не в «Проваленных»), сразу взято снова; тестовые строки удалены. Миграция 082 применена локально: два старых активных дейлика получили срок и были тихо сняты sweep-ом.

[LOG] 2026-12-16 — Reviewer: проверены оба пути истечения (ленивый и sweep), групповые забеги, пулы, правила повтора; все чтения character_quests.status по сервисам и фронту — статус expired нигде не ломается. Миграция 082 безопасна и идемпотентна.
[LOG] 2026-12-16 — Reviewer: по просьбе PM добавлена строка срока на карточки до взятия («Ежедневное: срок — сутки с момента взятия» / «Еженедельное: срок — 7 дней…») у НПС и на доске; документация дополнена.
[LOG] 2026-12-16 — Reviewer: py_compile OK; locations 5702 passed / 9 skipped; tsc и build OK; живая проверка на localhost пройдена (карточка, таймер, тихое снятие, повторное взятие), тестовые данные удалены. Вердикт: PASS.

## 7. Summary (RU)
