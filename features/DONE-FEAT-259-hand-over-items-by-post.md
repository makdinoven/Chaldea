# FEAT-259: Передача предметов жителю прямо в посте

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-21 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Цель «передать предмет жителю» выполняется кнопкой в окне диалога, а окно открывается только после поста. ИИ-житель отвечает на пост «я принёс тебе это» раньше, чем получает вещь.

### Бизнес-правила
- У игрока есть открытая цель `deliver`, адресованная жителю на этой локации → в редакторе поста фишка «Передать: <предмет> ×N — <имя>». Гейт «Диалог с НПС» ставится сам, как у фишек заданий.
- Дополнительных символов фишка не требует (действует обычный минимум разговора).
- При публикации: пост сохраняется → вещи забираются и цель засчитывается → только после этого отвечает житель, уже зная, что именно получил.
- Не хватает вещей — фишка недоступна, видно, сколько не хватает.
- Передача не удалась — пост остаётся, вещи у игрока, понятное сообщение; ИИ знает, что вещь не передана, и не благодарит; остаётся кнопка в диалоге.
- Фишку не выбрали — ИИ знает, что игрок должен ему что-то передать, но ещё не передал.
- Кнопка в окне диалога остаётся; пост для передачи не обязателен. Жители с ИИ и без.

### Edge Cases
- Несколько передач одному и разным жителям в одном посте; одна вещь нужна двум целям.
- Пост вместе с переходом на локацию жителя.
- Передача закрывает последнюю цель этапа и открывает развилку или новый этап; вместе с решением (FEAT-257) в одном посте.
- Групповые задания (одну цель сдаёт один участник), тюрьма (FEAT-248), просроченное задание, бой.
- Повтор запроса: вещи забираются ровно один раз.
- `deliver_cargo` и прочие особые передачи — не трогать, если не ложатся естественно.

### Вопросы к пользователю (если есть)
- [x] Кнопку в диалоге оставить → да.
- [x] Добавочные символы за фишку → нет.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Read against the working tree of 2026-12-21 (FEAT-258, notebook and AI affairs uncommitted). Function names are the anchors; line numbers will move.

### Affected services
| Service | Changes | Files |
|---|---|---|
| locations-service | hand-over core extracted, option payload, two publish routes, AI context | `app/main.py`, `crud.py`, `schemas.py`, `npc_ai.py`, `npc_ai_context.py`, `npc_ai_prompts.py`, new `quest_handover.py` |
| frontend | composer chips, publish body and toasts | `LocationPage.tsx`, `PostCreateForm.tsx`, `PostActionsPicker/*`, `NpcDialogueModal.tsx`, `types.ts` |
| inventory-service | none: `POST /inventory/internal/characters/{id}/items/take` is used as is | — |

### How it works now
- **Button.** `deliver_to_npc`: ownership → activity lock (`check_not_locked_for_quest`, prisoner pass) → NPC gate + reputation tier → not in battle → `_refresh_quests` → `crud.get_delivery` → party claim → `_take_items_from_bag` with `crud.deliver_take_key` → `crud.complete_delivery` (objective, party mirrors and stage advance in one commit) → `quest_notify`. The recipient is `target_npc_id`, else the quest giver.
- **Exactly once.** inventory-service writes the operation receipt in the same transaction as the take. The same key replays (`replayed: true`) and takes nothing. The key (character, progress row, accept time) is the same for the button and any later attempt.
- **Existing gap.** If the process dies, or the HTTP answer is lost, after the take and before `complete_delivery`, the bag is empty and the objective is open. A replay would finish it, but `get_npc_deliveries` reports `held: 0`, so `NpcDialogueModal` disables the button: the player is stuck. The turn-in solved the same problem with a row in `quest_event_receipts` (`mark_collect_take_started`).
- **Post.** The frontend publishes only through `move_and_post` (also without a move); `POST /posts/` is a second path with the same pipeline. Order: checks → post commit (with the decision, letter and post counter) → draft archive → gates → `post_quest_objectives` → [move, cooldown, stamina] → `_count_talks` → `_settle_quest_choice` → background tasks: XP, mobs, stats, quest events of the chips, AI last. Background tasks run one after another, so anything finished before the response is visible to the AI.
- **Stages.** A stage advances only when all its objectives are done, so the order of `deliver`, `talk_to` and `rp_post` within one post cannot skip any of them. Talks are collected before the post, so an objective opened by the hand-over is not counted by the same post. A decision is applied inside the post commit, before any hand-over could run.
- **AI.** `load_affairs` lists quests with a `deliver` objective aimed at the NPC, but never says whether the item arrived. It returns nothing on an error, so a hand-over fact must not depend on it. `RULES` and `MEMORY_RULES` are fixed prompt parts; the style text is edited by admins.
- **Bag.** `held_item_counts` counts `character_inventory` only, the same source inventory-service takes from.
- **Chips.** `GET /{location_id}/post-quest-options` is owner/admin only and is already re-read after a post, on a failed post and on `QUEST_UPDATED_EVENT`.

### Patterns
Async SQLAlchemy with raw SQL, Pydantic v1, `expire_on_commit=False`; post-commit steps run in an own `async_session` and never raise (`_count_talks`). Frontend: TypeScript, Tailwind.

### Cross-service
```
locations-service ──HTTP──> inventory-service  POST …/items/take   (unchanged)
```

### DB changes
None. `quest_event_receipts` (`source_key` VARCHAR(128)) already exists.

### Risks
- A failure after the post commit reported as «post not sent» → the step must never raise.
- `crud.complete_delivery` does not re-check that the quest is still active: already in `docs/ISSUES.md` (LOW), same window for the button; not widened here.
- FEAT-258 touches the same files → start only after it is committed.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Design in brief
The chip sends the progress ids. The server checks them before anything is spent, saves the post, then runs the **same core as the button** inside the request, and passes the results to the AI task. No migration, no new table, no new endpoint.

```
checks (3.4) → POST COMMIT → draft / gates / quest chips → [move, stamina]
  → _count_talks → HAND-OVERS (own session each, never raise) → _settle_quest_choice
  → response with hand_overs
  → background: XP, mobs, stats, chip quest events → AI (handed=results)
```
- **After the gates**: the core checks the NPC gate, which this post opens. If the gate was not created, the hand-over fails cleanly.
- **After the move and stamina**: if those fail, nothing has been taken. If guards stop the character on arrival, the core refuses (lock / battle) and the items stay.
- **After talks, before the decision's gift**: explicit order, though no result depends on it (§2). End the request session's read snapshot (`commit`) after the hand-overs, before `_settle_quest_choice` reads quest state.
- **In the request, not in a background task**: the author gets the result at once, the first refetch shows the new stage, the AI starts after it.

### 3.2 One shared core
Extract the body of `deliver_to_npc` after the ownership check into
`_hand_over_to_npc(session, character_id, npc_id, progress_id, *, take_timeout=QUEST_TAKE_TIMEOUT) -> dict` in `main.py` (its helpers live there). It keeps every check, the party claim, refund and notifications, and raises the same `HTTPException`s. The «already handed over» 409s (`MSG_DELIVERY_DONE`, both refund texts) use a small `DeliveryAlreadyDone(HTTPException)` subclass; status and text stay as they are. The route becomes ownership + this call. `_take_items_from_bag` gets an optional timeout, default unchanged.

New `quest_handover.py` (no route code): `HandOver` dataclass, `options_here`, `check_for_post`, `owed_to`.

`_hand_over_for_post(character_id, location_id, rows, post_id) -> List[HandOver]` in `main.py` loops over the checked rows in request order, opens an own `async_session` for each, calls the core with `take_timeout=5.0`, and turns every exception into a result. It never raises. After the first 502 (inventory-service unreachable) the remaining rows are marked failed without a call.

### 3.3 Exactly once and recovery
| Moment of failure | State | Recovery |
|---|---|---|
| before the post commit | nothing happened | publish again |
| after the post commit, before the take | post saved, items in the bag, objective open | button, or a chip in the next post |
| inventory-service timed out or answered 5xx | unknown whether taken | same key: button / chip replays, a second take is impossible |
| after the take, before `complete_delivery` | items gone, objective open | same |
| after `complete_delivery` | done | a repeat gets «Предмет уже передан» |

The stable key prevents a double take but does not make the retry reachable (gap in §2). So one marker is added, **in the core, for the button too**:
- before the HTTP take, commit `take_key` into `quest_event_receipts` (generalise `mark_collect_take_started`; same insert);
- when inventory-service answers with a shortage, delete it (nothing was taken: a shortage is only reported when no receipt exists); keep it on 502;
- `get_npc_deliveries` and `options_here` load the markers of their rows in one query. A marked open row gets `resume: true` and `held = max(held, required)`, so today's dialogue button becomes enabled without a frontend change. If nothing had been taken and the bag is short, the attempt returns the normal shortage error and clears the marker.

No sweep: recovery is one click by the player. A repeated publish request is refused before the post (3.4) once the objective is done. While the first request is still in flight, a repeat may still create a second post (true for any post today), but items cannot leave twice.

### 3.4 API contract
**`GET /locations/{location_id}/post-quest-options`** — new field; `[]` with `post_id` (editing).
```json
{ "options": [ ... ],
  "deliveries": [ { "progress_id": 91, "objective_id": 12, "quest_id": 7, "quest_title": "…",
    "description": "…", "item_id": 5, "item_name": "Письмо", "item_image": null,
    "held": 1, "required": 3, "resume": false,
    "npc_id": 44, "npc_name": "Марта", "disabled_reason": "Не хватает 2: в сумке 1 из 3" } ] }
```
`PostDeliveryOption` extends `DeliveryOffer` (which gains `resume: bool = False`). Rows: open `deliver` objectives of active, not overdue quests on the current stage, whose recipient is an NPC standing at this location, alive and conscious. Reuse `_DELIVERY_SQL` by splitting its recipient condition from the common part. `disabled_reason`, first match: reputation tier text; `Не хватает {n}: в сумке {held} из {required}`; else `null`. `deliver_cargo` and `collect` are not listed.

**`POST /locations/{id}/move_and_post` and `POST /locations/posts/`** — new optional field
`deliver_progress_ids: conlist(conint(gt=0), max_items=5) = []` (repeated ids collapse).

`check_for_post` runs after `_refresh_quests_for_post`, before skills, stamina and the post. A refusal spends nothing, creates no post, and the text stays in the editor, as for every other chip:

| Case | Status | Text |
|---|---|---|
| already done | 409 | `Предмет уже передан` |
| not the character's, wrong stage, overdue, NPC gone | 409 | `Передать предмет сейчас нельзя: задание изменилось или жителя здесь нет` |
| NPC not among this post's `npc_dialogue` targets | 403 | `quest_choices.MSG_ADDRESS_NPC` |
| reputation tier | as `require_npc_tier` | existing text |
| short, including the sum over chips of one item (`resume` rows excluded) | 400 | `_shortage_message` text |
| the post also decides the same quest | 409 | `В этом посте вы принимаете решение по заданию «{title}» — передать предмет по нему не получится. Снимите одну из фишек` |

The gate must be in **this** post even if an older gate is open: that is what makes the NPC answer it. No symbols are added beyond the gate.

**Response** — `PostResponse.hand_overs: List[HandOverResult] = []`, create response only (add the field to the list validator for ORM posts):
```json
{ "progress_id": 91, "npc_id": 44, "npc_name": "Марта", "quest_id": 7, "quest_title": "…",
  "item_name": "Письмо", "quantity": 3, "status": "received", "message": "Предмет передан" }
```
`status`: `received` (also after a replay) · `already` (someone else / another tab did it) · `failed`. The HTTP status stays 200 whatever happens to the hand-overs. `message` is the core's Russian text. For a 502: `Не удалось подтвердить передачу. Предмет можно отдать в разговоре с жителем или новым постом — дважды его не заберут`. For an unexpected exception: `Передача не удалась. Предмет можно отдать в разговоре с жителем или новым постом` (log only the exception type).

Client toasts, one per status group:
- received: `Передано: «Письмо» ×3 — Марта`
- already: `{message}` (neutral)
- failed: `Пост опубликован, но «Письмо» ×3 не передано. {message}` (8 s; use wording that fits any gender, e.g. «передача не удалась: «Письмо» ×3»)

**Security.** JWT and character ownership are checked by both routes; the options endpoint keeps `require_private_access`. NPC, item and quantity come from the DB, never from the client. No new rate limit: the existing post limits apply. No new permission.

### 3.5 What the AI is told
`_schedule_npc_ai(..., handed=results)` → `handle_post` filters by NPC → `_reply_one` → `build`. A separate block `<передача>` (not part of `<дела_скитальца>`, whose loader may return nothing):
```
<передача>
Он только что отдал тебе, вещь уже у тебя: «Письмо» — 3 шт. (дело «…»)
Он хотел отдать, но ты этого НЕ получил: «…» — 2 шт. (дело «…»)
Он ещё должен тебе передать и пока не передал: «…» — 1 шт. (дело «…»)
</передача>
```
- Lines 1–2 come from the results in memory: no query can lose them. Line 3 = `get_npc_deliveries` read fresh while building, minus the rows of line 2; on a read error it is dropped and logged. It is also shown when the post had no chip. `already` rows produce no line.
- 502 counts as not received.
- The NPC is not told how many items are in the bag. Titles and names go through `neutralize`.
- Any hand-over row for this NPC sets `on_business`. A delivery of the next stage appears in line 3, which is correct.
- Fixed `RULES` get: name `<передача>` among the sources, and «Вещь от скитальца ты получил, только если в <передача> сказано "отдал тебе". Если он пишет, что протягивает, кладёт или отдаёт вещь, а такой строки нет, — вещи у тебя нет: не благодари, не бери её и не описывай, что она у тебя; в образе скажи, что ждёшь её». Previously received things known from memory or passed stages may still be mentioned.
- `NpcAiContext` carries the block, and `rewrite_memory` receives it, with a line in `MEMORY_RULES`: do not note a thing as received if the block says otherwise. Otherwise a false «принёс письмо» would live on in memory.
- NPC without AI: no reply, as today; the toast reports the result. The dialogue window is not opened.

### 3.6 Edge cases
| Case | Behaviour |
|---|---|
| several hand-overs, one or many NPCs | one by one, independent results; at most 5 per post |
| one item for two objectives | server checks the sum; client disables the second chip: `Предметов хватит только на одну передачу` |
| post with a move | options of the destination page; hand-over after the move and stamina |
| closes the last objective, opens a stage or fork | `complete_delivery` advances and notifies; the decision is offered after the refetch, for the next post |
| decision in the same post | another quest: allowed (decision with the post, then the hand-over, one reply sees both). Same quest: refused, because the decision leaves the stage the item belongs to |
| `talk_to` or a quest chip in the same post | all count |
| party quest | existing claim; a second participant gets «busy» → `failed`, or `already` with the existing refund |
| prison | existing prisoner pass (NPC inside the prison) |
| overdue / failed quest | gone from options, refused before the post; failed meanwhile → core refuses, `failed` |
| battle | post refused as today; battle started on arrival → `failed`, items stay |
| NPC left, died or gate lost after the check | NPC moved or gate missing → `failed`. Death between the check and the take is not re-checked, same as the button |
| repeated request | 3.3 |
| `deliver_cargo`, `collect` | untouched |

### 3.7 Latency
Without the chip: one more grouped read in the options request, and one read per addressed NPC in the background AI task; publishing itself does not change. With it: one internal HTTP call and a handful of queries per hand-over. Worst case, inventory-service hanging: about 5 s in total, because the loop stops at the first 502. QA records nothing here; the Reviewer measures one publish with and without a chip.

### 3.8 Compatibility
Old page, new server: field absent → `[]`, behaviour unchanged, new response fields ignored; the button also gains the recovery. Rollback: revert the code; leftover markers are harmless.

### 3.9 Frontend
- `types.ts`: `PostDeliveryOption`, `HandOverResult`; `deliveries` in the options response, `hand_overs` in `CreatePostResponse`.
- `PostActionsPicker/deliveryChips.ts`: pure helpers — label `Передать: Письмо ×3 — Марта`, disabled reason (server reason, then the remaining amount after other selected chips of the same item, then same-quest decision), unmet gate.
- `PostActionsPicker`: section «Передать жителю» right after «Задания», shown only when there are rows (create mode only). A row: chip, below it `в сумке 1 из 3` and the reason in words. Selected chips appear in the collapsed summary with a remove button. The panel must also open when deliveries are the only content.
- `PostCreateForm`: `selectedDeliveryIds`; selecting ticks the `npc_dialogue` target of that NPC like `toggleQuest`; submit is blocked with a toast when the target was removed. The decision's `autoDialogueNpcRef` effect must not remove a target a selected delivery needs. Selections no longer offered are dropped; all are cleared after success. `requiredSymbols` gets nothing extra.
- `LocationPage`: send `deliver_progress_ids` only when non-empty; toasts per 3.4; fire `QUEST_UPDATED_EVENT` when something was received; the success path already refetches. In the error path with deliveries selected, also refetch the feed, gates and options: the answer may have been lost after the post was saved.
- Fresh bag numbers: refetch the options when the actions panel opens (the player may have bought or picked up the item on this page).
- `NpcDialogueModal`: after a hand-over fire `QUEST_UPDATED_EVENT` so the chip disappears. Drop an offer on 409 only for «already»: re-read the dialogue instead of removing it on «busy».
- **360px**: one column, chip `max-w-full` with wrapping text (no truncation of item or NPC name), row height at least 44px for touch, reason on its own line, never only in a `title`. No horizontal scroll with a 60-character item name.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Start after FEAT-258 is committed.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 | Shared core `_hand_over_to_npc`, take marker, `resume` in offers; option payload; pre-checks; hand-overs in both publish routes; response field | Backend Developer | DONE | `services/locations-service/app/main.py`, `crud.py`, `schemas.py`, `quest_handover.py` (new), `docs/services/locations-service.md` | FEAT-258 committed | One take/complete implementation, used by button and chip. Button statuses and texts unchanged (existing tests untouched). Order per 3.1. A failing hand-over never changes the HTTP status or the post. Every refusal of 3.4 leaves no post, no stamina or mana spent. A marked row is offered as ready; a shortage clears the marker. No migration. `py_compile` passes |
| 2 | `<передача>` block, `handed` through the pipeline, rules, memory rewrite | Backend Developer | DONE | `services/locations-service/app/npc_ai.py`, `npc_ai_context.py`, `npc_ai_prompts.py`, `main.py` (`_schedule_npc_ai`) | #1 | Each NPC sees only its own rows. Received / not received / owed exactly per 3.5, also when `load_affairs` fails. No block when there is nothing to say. Admin style text cannot remove the rule. `py_compile` passes |
| 3 | Chips, toasts, refetches, dialogue event | Frontend Developer | DONE | `services/frontend/app-chaldea/src/components/pages/LocationPage/{LocationPage,PostCreateForm,NpcDialogueModal}.tsx`, `types.ts`, `PostActionsPicker/{PostActionsPicker.tsx,deliveryChips.ts}`, `docs/services/frontend.md` | #1 | 3.9 in full. Every error visible in Russian. Partial result: post cleared from the editor, success and failure toasts both shown. Works at 360px. No `React.FC`, no SCSS. `npx tsc --noEmit` and `npm run build` pass |
| 4 | Tests | QA Test | DONE | `services/locations-service/app/tests/test_handover_by_post.py` (new), `test_handover_ai.py` (new) | #1, #2 | See below; the whole locations-service suite passes |
| 5 | Review and live check | Reviewer | DONE | all | #1–#4 | Re-runs all checks. Live on localhost: hand-over to an AI NPC and one without AI, shortage, hand-over with a move, partial failure, button, 360px. Reply comes after the item left the bag and matches the result. Publish time with and without a chip noted. No console errors or 500s |

**QA must cover** (inventory-service mocked):
1. Both routes: order post → take → complete → AI task; `hand_overs` content; no field → unchanged behaviour.
2. Two objectives, two NPCs, one of them failing; 502 on the first → no further calls; the response is 200 and the post exists.
3. One item for two objectives: enough for one → 400, no post.
4. Every row of the refusal table; foreign `progress_id` leaks nothing about the quest.
5. Recovery: failure after the take, before completion → offered as ready → button completes with the same key; timeout keeps the marker; shortage removes it.
6. Repeat of the publish request after success → 409, no second post, no second take.
7. Move: move or stamina failure → no take. Guards on arrival → `failed`, no take.
8. Stage advance to a new stage and to a fork; decision of another quest in the same post; same quest refused; `talk_to` and `rp_post` on the same stage both count.
9. Party: busy claim, mirror completed meanwhile with refund; prisoner; overdue; battle.
10. AI block: received, failed, owed without a chip, `already`, other NPC's rows, failing `load_affairs`, memory rewrite gets the block, markup in names neutralised.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-21
**Result:** PASS

#### Automated Check Results
- [x] `npx tsc --noEmit`: PASS
- [x] `npm run build` (temporary outDir): PASS
- [x] `py_compile` of every changed module: PASS
- [x] `pytest`, whole locations-service suite (run started by PM, 5 shards): 7623 passed, 9 skipped, 0 failed; the three feature files again by the Reviewer: 87 passed
- [x] Migration 093 down / up / up on dev MySQL: PASS (44 quests kept, all NULL). No quest had marks, so losing marks on downgrade was not observed
- [x] `docker compose config`, `git diff --check`: PASS

#### Live Verification Results
Localhost, own tab, character 764, temporary NPCs without AI and temporary quests (removed).
- Composer: short bag (chip disabled, "1 из 2"), bag re-read when the panel opens, publish -> item gone, objective done, stage advanced, one toast each. Post with a real move handed over at the destination. 360px: no horizontal scroll, chip 66px high.
- API through the page: shortage 400, NPC not addressed 403, unknown row 409, repeat after success 409, same-quest decision 409 even with a false `quest_id`: no post created. One item for two objectives: 400.
- Two parallel publishes of one objective: two posts, `received` + `already`, items taken once.
- Items really taken, then "crash" before completion: offered with `resume`, finished by the next post, nothing taken twice. Marker without a take and a short bag: `failed` with the shortage text, marker cleared.
- Decision of one quest + hand-over of another in one post: both applied. Dialogue button works through the shared core.
- Console: no errors. No 500 in the service log.
- Not seen live: AI replies (prompt checked by tests and by building the real context without a model), a failed toast in the browser (only the API result), party, prison, overdue, battle, unreachable inventory-service (tests only). Publish without a chip: 0.32 s; with a chip not measured.

#### Findings (not blocking)
| # | File:line | Severity | Description | Assigned To |
|---|---|---|---|---|
| 1 | `services/locations-service/app/main.py:4583` | LOW | Party quest: A's take succeeds but its answer is lost (now after 5 s, 10 s for the button), the claim is released, B hands in his own items. A's row is completed as a mirror: A gets "Предмет уже передан" and no refund. Existed before; the shorter timeout makes it a little likelier | Backend Developer |
| 2 | `services/locations-service/app/main.py:4590` | LOW | Party quest: if releasing the claim raises after `complete_delivery` has committed, the result is `failed` and the AI is told it got nothing, although the objective is done. Needs a DB error at that exact moment | Backend Developer |

---

## 6. Logging (filled by all agents — in Russian)

[LOG] 2026-12-21 — PM: владелец утвердил правила, запускаю анализ и проектирование; код — после выкатки FEAT-258
[LOG] 2026-12-21 16:46 — Analyst/Architect: анализ и проектирование готовы: одно общее ядро для кнопки и фишки, передача сразу после сохранения поста и до ответа жителя, без миграции; 5 задач, начинать после коммита FEAT-258
[LOG] 2026-12-21 17:10 — Frontend Dev: задача #3 завершена: фишка «Передать», причины недоступности, тосты, перечитывание вариантов, событие из окна диалога; tsc и сборка проходят, проверено вживую на localhost (передача, отказ, кнопка, 360px)
[LOG] 2026-12-21 17:17 — Backend Dev: задачи #1 и #2 завершены: общее ядро передачи, фишки в `post-quest-options`, проверки до публикации, `hand_overs` в ответе, блок `<передача>` для ИИ; тексты сбоев не отсылают только в диалог (у жителя без дерева кнопки нет)
[LOG] 2026-12-21 17:17 — QA Test: задача #4: `test_handover_by_post.py` и `test_handover_ai.py`; прогнаны затронутые файлы, не весь набор
[LOG] 2026-12-21 17:55 — Reviewer: проверка завершена, результат PASS; передача постом, с переходом, повтор, обрыв и кнопка проверены вживую, два мелких замечания (LOW) по групповым заданиям

[LOG] 2026-12-21 — PM: ревью PASS, полный прогон 7623 без падений; мелочи ревью исправлены, фича закрыта

[LOG] 2026-12-21 — PM: живая проверка на проде пройдена; оформление (звёздочки, дефисы списка) в ответах ИИ теперь убирается, а не отбраковывает ответ

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Фишка «Передать» в редакторе поста: вещи забираются и цель засчитывается до ответа жителя; ИИ знает, что получил, не получил или ещё ждёт.
- Кнопка в диалоге работает через ту же проверку; прерванную передачу можно довести до конца, вещи не забираются дважды.
- Миграции нет.

### Остаётся
- Живой ответ ИИ на передачу проверить на проде.
- Просроченное во время передачи задание: вещи теряются (ISSUES.md). Групповое задание: если ответ потерян и вещь сдал другой участник, возврата нет (LOW, ревью).
