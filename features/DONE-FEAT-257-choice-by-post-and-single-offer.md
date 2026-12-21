# FEAT-257: Выбор на развилке через пост, одно задание от ИИ-жителя, «Поговорить» засчитывается постом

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
Продолжение FEAT-246 (вариант 2 развилок) и две жалобы игроков. Разговор с жителем должен идти через посты: решение отыгрывается, житель предлагает то, о чём говорит, а цель «Поговорить» засчитывается за сам разговор.

### Бизнес-правила
**А. Выбор через пост (у всех жителей, с ИИ и без)**
- Касается вариантов диалога, которые двигают задание (`quest_effect` = `quest_set_stage`). Обычная болтовня, подарки, бои, передача предметов остаются в окне диалога как сейчас.
- У ИИ-жителя доступные игроку варианты показываются кнопками под его ответом (видит только адресат). У любого жителя те же варианты есть в окне диалога.
- Нажатие не применяет выбор, а даёт в редактор поста фишку «Решение: <имя жителя>» (по образцу «Вскрыть письмо»). До публикации её можно убрать и передумать.
- Минимум 300 символов, по тем же правилам, что у письма.
- При публикации подтверждение: «Точно? Изменить решение будет нельзя».
- Выбор применяет сервер вместе с публикацией поста; все проверки (условия, этап, репутация, местонахождение жителя) — заново на сервере. Нейросеть ничего не решает.
- Прямое применение таких вариантов в обход поста закрыто на сервере.
- Точный текст варианта на фишке/посте видит только автор; остальные видят «Решение: <имя>».
- После поста ИИ-житель отвечает новым постом своими словами по тексту выбранной ветки (другие ветки в контекст не попадают). Житель без ИИ или сбой/лимит ИИ — появляется готовая реплика из дерева.
- Решение закрепляется в памяти жителя строкой, которую ИИ не переписывает (`npc_ai_pinned_facts`), в том числе у жителей без ИИ.

**Б. Одно задание от ИИ-жителя**
- Под ответом, где предложено задание, — только карточка этого задания с «Взять», без кнопки общего списка.
- В окне этого жителя тоже только предложенное задание плюс уже взятые и сдача. Обход закрыт и на сервере.
- Другая работа — новый пост; можно спросить про конкретное дело.
- ИИ предложил задание без пометки — сервер просит ответить ещё раз.
- ИИ выключен, лимит, сбой — открыт полный список, никто не застревает.
- Жителей без ИИ не касается.

**В. Цель «Поговорить с НПС»**
- `talk_to` засчитывается при публикации поста с обращением к этому жителю (гейт `npc_dialogue`), у жителей с ИИ и без. Открытие диалога засчитывает как раньше; двойного счёта нет.

### Edge Cases
- Дерево сохранили в админке, пока фишка лежит в редакторе (id узлов меняются) — понятная ошибка, текст поста не теряется.
- Пост отклонён — выбор не применён; выбор не применился — пост не опубликован.
- Обращение к нескольким жителям в одном посте.
- Житель ушёл, умер, игрок в тюрьме (FEAT-248), задание провалено или просрочено.
- `talk_to` продвинул этап этим же постом: ИИ должен отвечать по смыслу разговора, а важный текст дерева не должен потеряться для игрока.
- Первый разговор: задание ещё не предложено — что видно в окне ИИ-жителя.
- Выдача заданий не через список жителя (доски, книги, мировые) не меняется.

### Вопросы к пользователю (если есть)
- [x] Минимум поста с решением → 300 символов.
- [x] Выбор через пост → у всех жителей.
- [x] Готовая реплика из дерева при молчании ИИ → да.

Решения PM по итогам анализа (рекомендации аналитика; сообщены владельцу, он может поправить):
- Предмет или деньги на реплике сразу после выбора выдаются автоматически вместе с постом («Письмо Командора» не должно сломаться).
- Предложенное задание держится до нового предложения, взятия или недоступности.
- ИИ-житель, который ещё ничего не предлагал: список пуст, подсказка «Спросите о работе в посте».
- Готовая реплика из дерева — обычный публичный пост жителя, без метки ИИ.
- Варианты, сразу проваливающие задание (`quest_fail`), тоже идут через пост.
- Одно решение на пост.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Paths without a prefix are under `services/locations-service/app/`; frontend component paths are under `services/frontend/app-chaldea/src/components/pages/LocationPage/`. Line numbers are for commit `ba31a523`.
Content figures come from the tree / quest JSON exports in `D:\zdesyalyajitdudka\chaldea_demo_quests` (243 trees, 698 quests). These are snapshots, some taken before later edits, and they do not cover every region. Treat them as trends and re-check on prod before the rollout.

### 2.0 Affected services
| Service | Type of changes | Files |
|---|---|---|
| locations-service (async SQLAlchemy, Pydantic v1, Alembic head `090_quest_lead_letters`) | post routes, `choose`, accept, quest list, AI pipeline, feed marks, probably a migration | `main.py`, `crud.py`, `schemas.py`, `models.py`, `npc_ai.py`, `npc_ai_context.py`, `npc_ai_prompts.py`, `npc_fates.py` (`pin_fact`), `alembic/versions/`; `quest_letters.py` as the pattern |
| frontend | chip, buttons under the AI reply, dialogue window, NPC quest window, confirmation | `AiReplyPanel.tsx`, `PostCard.tsx`, `PostCreateForm.tsx`, `PostActionsPicker/PostActionsPicker.tsx`, `LocationPage.tsx`, `NpcProfileModal.tsx`, `NpcDialogueModal.tsx`, `NpcQuestsModal.tsx`, `types.ts`, `src/types/npcAi.ts`, `src/types/quests.ts` |

No other service was found calling the dialogue or accept routes. No new env, Nginx or RabbitMQ work was found.

### 2.1 Post-publish paths and transaction boundaries

| Path | Where | `npc_dialogue` gate / AI |
|---|---|---|
| `POST /locations/posts/` `create_new_post` | `main.py:1625-1757` | yes. Not called by the frontend, but open to players, so it needs the same rules |
| `POST /locations/{dest}/move_and_post` | `main.py:2046-2381` | yes. **The only path the UI uses**, also for posts without a move (`LocationPage.tsx:980-1048`, `handleSubmitPost`) |
| `quick_move` | `main.py:2384` | writes no post since FEAT-250 |
| `POST /posts/as-npc` | `main.py:2606-2638` | admin, no gates |
| gathering auto-post, AI reply | `crud.py:15142`, `npc_ai.py:418` | `crud.create_post` with defaults, no gates |
| house room posts | `houses.py:1812` | separate route, not part of this flow |
| `PUT /posts/{id}` (`crud.edit_post`, `crud.py:1874`) + moderation approval | `crud.py:4709` | can open an `npc_dialogue` gate **later**; the approval emits no quest events and schedules no AI reply |

**Order in both routes** (line numbers: create / move):
1. Locks, location, minimum length.
2. `normalize_gates` → `_select_post_quests` → skill shape → `_check_npc_purposes` → `quest_letters.check_sealed` (1676 / 2188) → `_validate_intent_post` (budget) → target checks.
3. `post_skills.plan_skill_uses` + `execute_plan`: skills are cast and paid for before the post exists.
4. `_create_written_post` (1416-1441) → `crud.create_post` (`crud.py:1552-1576`) = **commit 1**: post, post counter, skill rows, `before_commit(session, post_id)`.
5. `add_post_npc_purposes` + `create_action_gates` = **commit 2**, best effort: a failure is only logged.
6. `record_post_quest_objectives`.
7. Move route only: `_update_character_location` (2247), cooldown, `consume_stamina`.
8. Background tasks, run one after another in the order added: XP, mob spawn, stats, `_emit_quest_events`, `_schedule_npc_ai` (always last).

**How the letter chip is atomic.** `check_sealed` is the early check, before anything is spent. `quest_letters.opener` (493) returns the `before_commit` hook. `open_in_post` (470-490) claims with a conditional `UPDATE … opened_at IS NULL`, raises 409 when `rowcount != 1`, and never commits, so the post rolls back with it. `_create_written_post` rolls back, refunds mana / energy and passes the HTTPException through; heals already applied to targets are not reverted.

**Consequence for the choice.** `before_commit` is the point where post and choice succeed or fail together. It is a single callable, so a letter and a choice in one post must be composed.

**`crud.apply_dialogue_option` (`crud.py:5174-5250`) cannot be used inside the hook as it is:**
- it commits by itself after `advance_stages`;
- on a lost claim it calls `session.rollback()`, which would also drop the uncommitted post; for an identical concurrent click it then returns *success* (`[], None`);
- "already on the target stage" is a silent no-op (`[], None`): the post would be published with a decision that did nothing;
- notifications are sent by the caller after the commit (`main.py:3794-3797`).

Commit-free pieces that already exist: `quest_stages.enter_stage` (138, conditional UPDATE claim), `quest_stages.advance_stages` (202), `quest_party.stage_mirror_rows` (165), `npc_fates.pin_fact` (130).

**Failure after commit 1 (move route).** `_update_character_location` also runs for in-place posts (it is skipped only for `POST_IN_PLACE`, i.e. a jailed character) and raises 409 / 500 (`main.py:484-509`); a failed `consume_stamina` raises 500. The post, and in future the choice, is already committed. The player sees an error, the text stays in the editor, and **no background task runs**: no quest events, no `talk_to`, no AI reply, no ready line. The flaw exists today; an irreversible choice makes it worse. A retry then meets "already on the target stage".

**NPC access when the choice arrives with the post.** `_require_npc_gate` (`main.py:1534-1547`) looks for an open gate row at the NPC's location, then the reputation tier. If the same post is the first to address the NPC, that row appears only in commit 2, so the check has to accept "open gate **or** this post's own `npc_dialogue` target". Gates stay open until the character leaves the location, and talking does not consume them.

**Targets of `npc_dialogue` are not validated.** `validate_character_gate_targets` covers player intents and `npc_attack` only (`crud.py:62-64`). A post may name an NPC who is elsewhere or dead. `_require_npc_gate` and GET dialogue do not check alive / unconscious either (only `npc_ai_context.npc_unavailable`, 296, does), and an NPC without a location skips the gate check.

**Prisoners.** Posting is limited by `check_not_locked_for_post`; `choose` uses `check_not_locked_for_quest` with the NPC's location (`main.py:391-404`). A choice by post needs the second check too.

**Symbol budget.** The letter adds `LETTER_OPEN_SYMBOL_COST = 300` on top of the gates (`_validate_intent_post`, 1356-1379; frontend `requiredSymbolsForPost`, `PostCreateForm.tsx:226-234`). "Same rules as the letter" therefore means 300 when the NPC's gate is already open, and 500 + 300 = 800 when the same post also addresses the NPC.

**AI scheduling.** `_schedule_npc_ai` (1494-1507) takes only this post's `npc_dialogue` targets. A post carrying only the decision chip would get no answer; the chosen NPC has to be added to the reply targets.

### 2.2 Consumers of `choose` and `quest_effect`

- **Route:** `choose_dialogue_option`, `main.py:3735-3821`. Only frontend caller: `NpcDialogueModal.tsx:196-232`. Plain answers and merely conditional answers use the same route and must keep working.
- **Filtering:** `crud.filter_dialogue_options` (5117), used by GET dialogue (`main.py:3448`) and `choose` (3815). `DialogueOptionResponse` (`schemas.py:1755`) has only `id, text, next_node_id, locked, locked_reason`: **the client cannot tell that an option moves a quest**, a flag is needed.
- **Effect types:** `quest_set_stage` and `quest_fail` (`normalize_quest_effect`, `schemas.py:1476`), both applied by `apply_dialogue_option`. Section 1 moves only `quest_set_stage` to posts, so `quest_fail` stays an immediate click (3 such options in the exports).
- **Party:** one member's choice moves every active row of the run on that stage (`stage_mirror_rows`).
- **History already kept:** `character_quest_stages` stores `via='dialogue'`, `choice_text` (≤ 500), `npc_id`, `entered_at`; the journal shows it. It has no post id, so a feed mark needs a new link.
- **Other readers:** `crud.py:7332` (where a quest / stage is used), `dialogue_option_warnings`, the admin `DialogueEditor.tsx`.

**What the trees look like** (168 options with an effect: 165 `quest_set_stage`, 3 `quest_fail`; 136 of 243 trees have one):
- The region scripts build a star: root → option → one answer node → «Спросить о другом.» back to the root. 167 effect options sit on the root, 1 at depth 1.
- **No chains:** no effect option can be reached from another one's answer node without going back to the root.
- 18 nodes hold effect options of **several quests** at once; 22 nodes have 2-4 effect options.
- **64 of 76 forks are spread over several NPCs**, each holding its own branch. One NPC often shows a single option; the panel must not look as if that were the whole fork.
- **111 of 148 fork options that could be matched to a quest belong to an NPC who is not the quest giver** (see 2.6).
- 1 effect option has no `from_stage_ids`.

**An action right after a quest-moving choice does exist, and it is quest-critical:**
- **Quest «Письмо Командора» (code А4, NPC 1509 Мария Эси, tree 463; on prod per `vitaland_apply/log.md`).** All three fork options lead to a node with `action_type='give_item'` (the letter), and all three endings require delivering that letter. Source: `vitaland_apply/quests_p1_trees.js:28-30`, `quests_p1.js:93-102`. Today the player presses «Получить предмет» on the answer node. With a choice by post nobody opens that node, and the option disappears once the stage moves: **the quest could no longer be finished**.
- Tree 59 (NPC 951): `give_gold` after a `quest_fail` option; unaffected while `quest_fail` stays in the window.
- No `give_quest`, `teleport` or `start_battle` was found after a fork, but the engine allows any of them.
- Actions run only through `POST /npcs/{npc}/dialogue/{node}/action` (`run_dialogue_action`, `main.py:4068-4125`), which needs the current node id. Gifts are claimed once per `(character, claim_key)` in `dialogue_node_claims`.

**Stable references.** `crud.update_dialogue_tree` (4858-4926) deletes and re-creates every node and option, so ids change on each save.
- Node: `dialogue_nodes.claim_key` (UUID) survives if the editor sends the old node id back; a node sent without an id gets a new key.
- Option: **no stable key.** Columns: node_id, text, next_node_id, sort_order, conditions, quest_effect, show_locked.
- The natural identity is the effect: `(npc_id, quest_id, to_stage_id)`, whose ids do not depend on the tree. It is **not unique**: one exported node has two options with the same effect, so the text (or its hash) is needed as a tie-breaker.
- Effect + text survives a harmless tree save, and a changed text or target gives the clear error section 1 asks for. A bare `option_id` fails after any save.
- `npc_ai_replies.dialogue_node_id` (`models.py:2170`, INT, always NULL) would hold a node id: it goes stale on every save, and `dialogue_nodes.id` is BIGINT. It is weak as a reference.

### 2.3 Reaching nested options; computing the buttons on the server

- GET dialogue returns only the root (`crud.get_active_dialogue_for_npc`, 4960); the player walks with `choose`, one node at a time.
- An option's own conditions are checked per click, but **reachability is not**: `get_dialogue_node` (4994) only checks that the node belongs to an active tree of that NPC.
- **Computing on the server is feasible.** `get_active_dialogue_for_npc` already loads all nodes and options. Walk from the root over options whose conditions hold, and collect those with an applicable `quest_set_stage` (`_effect_applicable`, 5093). Points to watch:
  - trees have loops (every answer returns to the root), so keep a visited set;
  - do not walk *through* effect options, their answers belong to the future state;
  - one `RequirementContext` + `prefetch` for the whole tree; calling the filter per node repeats the queries;
  - `show_locked` options come back as `locked` and must not become buttons;
  - an answer node's action is not executed by walking.
- **When.** `NpcAiReply.actions` is a snapshot saved with the reply. A snapshot of choices goes stale (choice made, another branch taken elsewhere, tree saved, quest failed), so the choices are better computed on read.
- **Privacy.** `ai_reply_marks_for_posts` (`crud.py:16343`) goes to everyone: `GET /{location_id}/posts/` and `/posts/latest` need no login, and `PostCard` hides the row only on the client. **Option texts must not go into that mark.** They need an owner-checked read (like `GET /npcs/{id}/capabilities`, `main.py:3705`) or the viewer branch of `GET /{location_id}/client/details` (1925, `viewer_character_id`). The same applies to the exact text on the author's own post.

### 2.4 Ways to take an NPC's quest; where the single-offer rule must live

| Way | Where | Restriction applies |
|---|---|---|
| `POST /quests/{id}/accept` | `main.py:5409-5435` → `_accept_and_notify` | **yes**. Called by `NpcQuestsModal.tsx:205`; the AI card only opens that window (`AiReplyPanel.tsx:44`) |
| dialogue action `give_quest` | `_action_give_quest`, 3858-3867, calls `crud.accept_quest` directly | **yes**, a second entry point; not used in the exported trees |
| board quest | the same accept route with `board_id` | no |
| item / place quest | `main.py:5577`, 5667-5668 | no |
| GM offer / direct assignment | `main.py:5703`, 5012 (`via='gm'`) | no, even for a quest whose source is an NPC |

- `crud.accept_quest` (10205) is shared by all of them; a check there would also hit boards, items and GM offers. The two marked entry points are the right level (source `npc`, giver = `quest.npc_id`).
- **Accepting an NPC quest checks neither the `npc_dialogue` gate nor the character's location** (documented as unchanged behaviour, pinned by `test_quest_boards_player.py:293`). Hiding cards in the UI is not enough.
- Party quests: only the leader calls accept, so only the leader's offer matters.
- **List:** `GET /npcs/{id}/quests` (5389) → `crud.get_available_quests_for_npc` (9656). The same crud function feeds the AI's own offer list (`npc_ai_context._offerable_quests`, 318) and `npc_capabilities._has_quests` (85). **Restrict in the route, not in the crud function**, otherwise the NPC could never offer a second quest. The route also records hint leads from the full card list. Taken quests are in the same list as `player_status='active'`; turn-ins come from a separate endpoint (5838).
- `npc_capabilities` adds `quests` to `caps.actions`, which is the «Задания» button that section 1 removes next to an offer card.

**Data already recording the offer:** `npc_ai_replies.offered_quest_id` with `character_id`, `npc_id`, `status='done'`, set in `_reply_locked` (`npc_ai.py:411, 422`). The current offer can be derived from the latest rows of the pair. Index `(npc_id, created_at)` exists; there is none on `(character_id, npc_id)`. Gaps:
- A later chat reply has `offered_quest_id = NULL`. Whether it cancels the earlier offer is not defined.
- An offered quest can become unavailable (daily rotation, closed for the world, reputation). Without a re-check the player sees a dead offer and nothing else.
- **"AI is off" is several states:** no key / switched off / fuse → `npc_ai_state.feature_available` (109); the NPC's toggle → `characters.npc_ai_enabled`; a failed reply → latest row `failed` / `skipped`. Rows left `pending` by a restart are expired only when an admin opens the reply log (`expire_stale_pending`, 153). A restart before `_claim`, or an error after commit 1 (2.1), leaves **no row**. "Nobody gets stuck" must cover both.
- `_offerable_quests` stops at `QUESTS_MAX = 8`, ordered by quest id: the 9th available quest of one NPC cannot be offered (max 7 quests per NPC in the exports).

**Untagged offers.** `generate_reply` (`npc_ai.py:296-320`) makes at most 2 attempts, shared by all validation problems; a second failure publishes nothing. A missing tag is accepted silently today. The server cannot tell reliably from free text that a quest was offered: it needs a mandatory tag on every reply (including an explicit "no quest" value) or a text heuristic. `split_quest_tag` (276) reads only the last non-empty line; a number outside the list gives no offer.

### 2.5 `talk_to`

**Where it progresses.** Only in GET dialogue with the owner's token (`main.py:3434-3447`): gate → reputation tier → owner → `_refresh_quests` → `_auto_progress_quest(…, "talk_to", 1, npc_id)` (own session and commit) → `session.commit()` so the following reads see it → deliveries, turn-ins, options.

**Double counting.** Every opening adds +1; only completed objectives are skipped (`is_completed = 0` + conditional `SQL_ADVANCE_PROGRESS`, `crud.py:6695`). So `target_count = 1` is safe, and all 47 exported `talk_to` objectives have 1. The schema allows more: then a post plus opening the window counts twice. A second case is two consecutive stages that both say "talk to the same NPC": the post closes one and opening the window closes the next (none in the exports). The existing receipts (`source_key`, `process_quest_event_batch`, 11706) stop a repeated *post* event, not post + window.

**Emitting it at posting:**
- `_emit_quest_events` runs before the AI task, sequentially. A `talk_to` event added to that batch is committed before `npc_ai_context.build` reads the quests: the needed order already exists.
- It runs after the response, so the page's first refetch may precede it.
- `crud.post_quest_events` (11619) is strict: only chips selected in the post emit events. `talk_to` would be a new, unselected event.
- Repeat what GET checks (this post's gate, reputation tier, `_refresh_quests` first) and add what it does not: the target is an NPC, stands at the post's location, is alive and conscious.
- Several NPCs in one post: one event each, in target order. Stages advance after each event, so one post may pass two stages.
- A choice and `talk_to` in the same post: the choice is applied in commit 1, so `talk_to` already counts for the new stage.

**Quests whose important text lives in the tree.** 47 `talk_to` objectives in 46 quests (45 staged); 44 are the only objective of their stage, so the post itself moves the quest on.
- 17 are followed by a fork, 27 by a normal stage. For the 17, the choice buttons should appear under the reply to that very post.
- For 44 the NPC's tree has options written for that quest. The options seen after the count are the same as today, because GET also counts `talk_to` *before* filtering. 10 option conditions name the talk stage itself; they are hidden already today when `talk_to` is that stage's only objective.
- **What gets lost is the reason to open the window.** The objective closes, the journal moves on, and the clue in the tree is never read. The text stays reachable while the gate is open and the quest is active.
- 33 of 47 targets are **not the quest giver** (2.6).

### 2.6 AI context gaps that affect parts A and C

- `SQL_ACTIVE_FROM_NPC` (`npc_ai_context.py:75-78`) loads only quests **given by** this NPC. For 33 of 47 `talk_to` targets and 111 of 148 fork options the giver is somebody else, so the AI knows nothing of the matter.
- After the event the block shows the *new* stage. Nothing says "he has just talked to you about X"; the context needs the objective / stage completed by this post.
- `_example_lines` (307-315) deliberately gives only the root greeting, so that other branches never reach a public post (`test_npc_ai_pipeline.py:651`). The chosen branch's text is a new, separate input for one reply.
- `handle_post` (462), `_reply_one` and `_schedule_npc_ai` have no parameter for a choice.
- **Pinned lines:** `pin_fact` works for any NPC, with or without AI. But `pinned_facts_for` (`npc_fates.py:147`) reads the **10 oldest** lines (`ORDER BY id LIMIT 10`), so the newest decisions of an old acquaintance would not reach the AI. A line is cut to 300 characters while an option text may have 500; `source` is `VARCHAR(8)`.
- **Ready line without AI or after a failure:** no mechanism exists. `handle_post` returns early without a key and filters to AI-enabled NPCs (`_ai_targets`), so the fallback must live outside that filter. Reusable: `crud.create_post(…, count_as_written=False)` to publish as an NPC, and UNIQUE `(source_post_id, npc_id)` in `npc_ai_replies` as a once-only claim. A skip with reason `post_gone` must not publish the line.

### 2.7 Frontend: the letter pattern and what differs

- **Data flow of the letter:** `LocationPage.tsx:827-849` loads sealed letters → `PostCreateForm.tsx:120-121, 223-234, 447-466` (state, "only what is still offered counts", budget, submit, reset) → `PostActionsPicker.tsx:398-401, 602-625` (removable chip, section) → body field `open_letter_quest_id` → mark in `PostCard.tsx:584-589`.
- **The text is safe on error:** `handleSubmitPost` rethrows, and `PostCreateForm` keeps the text, the selections and the open editor.
- **Different here:** the letter is picked inside the composer, the decision outside it, in the feed (`AiReplyPanel`) and in `NpcDialogueModal`. The chip state must be lifted to `LocationPage` and the composer opened; no such channel exists today.
- The "only what is still offered counts" rule would drop a stale decision silently; section 1 wants a clear error.
- Drafts keep only the text: after a reload the text returns without the chip.
- `NpcQuestsModal.fetchData` (133) needs an "only the offer" mode and an empty state. `NpcProfileModal` opens it from «Задания» and from `initialAction='quests'`.
- «Житель думает» waits only for addressed AI NPCs (`aiNpcIds`, `PostCreateForm.tsx:313-317`); a decision-only post must add its NPC.
- `ConfirmDialog.tsx` exists in the same folder for the confirmation. The touched files are already `.tsx`; no frontend unit tests were found, so checks are `tsc`, build and live.

### 2.8 Database
- Needed: a link post ↔ decision (post, character, NPC, quest, stage, option text) for the mark and for the AI / ready line. The established pattern is a side table keyed by `post_id`, no FK, with one batch reader per feed (`post_npc_purposes`, `post_skill_uses`). Marks are attached at `crud.py:2415-2443`, near `crud.py:3075`, and in both create routes (`_with_letter_marks`).
- Optional: an index `(character_id, npc_id)` on `npc_ai_replies`.
- Next revision is 091, id ≤ 32 characters. No new permissions (player routes only).

### 2.9 Tests that pin the current behaviour

| File | What changes or must stay |
|---|---|
| `test_dialogue_branch_choose.py` 226-285, 313 | a direct `choose` applies the branch (double click no-op, other branch 409, lost claim, unmet conditions): move to the post path. 295-307 must stay |
| `test_dialogue_conditions.py` 329-403 | gate, tier and lock checks of `choose`; 373 (branch not applicable → 409) changes |
| `test_quest_branches.py`, `test_quest_rework_dialogue_qa.py`, `test_quest_party.py`, `test_quest_fail_qa.py`, `test_quest_time_failure.py`, `test_quest_stages.py`, `test_quest_character_conditions.py`, `test_dialogue_actions.py`, `test_law_locations.py`, helper `stage220_helpers.py` | mention or call `choose`; check each one, `quest_fail` cases must stay green |
| `test_quest_letters_post.py` | the model for the new tests (atomicity, budget, both routes); must stay green |
| `test_npc_ai_pipeline.py` 182, 191, 299-316, 651, 723 | offer mapping, retry count, no other branches in the prompt |
| `test_npc_ai_purposes.py` 114-194 | AI task scheduled last, "no gate → no task" |
| `test_npc_capabilities.py` 97, 109, 151, 272 | `quests` purpose, action order, no side effects |
| `test_quest_rework_core.py` 650-663 | `talk_to` emitted by GET for the owner only |
| `test_post_quest_objectives.py`, `test_post_quest_counters.py` | quest events of a post |
| `test_quest_boards_player.py:293`, `test_prison_quests.py`, `test_quest_pools.py` | accepting NPC quests |

The tests run on SQLite. The claim race and the rollback also need a check on MySQL.

### 2.10 Risks

| # | Risk | Mitigation direction |
|---|---|---|
| R1 HIGH | «Письмо Командора» cannot be finished: the letter is given by an action on an answer node the player no longer visits | Support the answer node's action after a choice by post; list all such trees on prod before the deploy |
| R2 HIGH | `apply_dialogue_option` commits / rolls back inside: used in the hook it can lose the post or report success for nothing | A commit-free core; on the post path every "nothing happened" outcome is an error |
| R3 HIGH | Post and choice are committed, then the location / stamina call fails: error shown, no reply, no ready line | Define what a retry answers; consider the call order for in-place posts |
| R4 HIGH | Option texts leak through public marks | Owner-only read; public marks carry only the NPC name |
| R5 MED | Player stuck without quests: missing or pending AI row, dead offer | Time limit, re-check availability, otherwise open the list |
| R6 MED | The AI does not know quests of other givers and denies the matter | Pass the finished `talk_to` objective / chosen branch into the context |
| R7 MED | `talk_to` or a choice counted for an absent or dead NPC | Check the NPC, location, alive and tier first |
| R8 MED | Tabs opened before the deploy still call `choose` for fork options | Clear Russian error: the decision is made in a post |
| R9 MED | Skills in the same post are cast before the claim | Early check before `execute_plan`; heals stay unreverted in a race |
| R10 LOW | The newest pinned decisions never reach the AI | Change the selection |
| R11 LOW | Deleting or editing the post does not undo the choice (same as a letter) | Accept it, state it in the design |

**Rollback:** the schema change is additive; reverting the code restores the direct `choose`, and stages already moved stay valid.

### 2.11 Unrelated findings (reported to PM, not added to `docs/ISSUES.md`)
- `run_dialogue_action` (`main.py:4068`) does not check that the player could reach the node: with an open gate, a direct request can run a gift / teleport / battle node hidden behind unmet conditions or an unmade choice.
- `POST /quests/{id}/accept` for NPC quests checks neither the dialogue gate nor the location (2.4).

---

## 3. Architecture Decision (filled by Architect — in English)

Paths without a prefix are under `services/locations-service/app/`. Decisions here override section 2 where they differ (notably `quest_fail`, which goes through a post by PM decision).

### 3.0 Overview

One new table, two new modules, one migration. No new service-to-service calls, env vars, Nginx or RabbitMQ work, no new permissions.

- `quest_choices.py` (new): tree walk, stable option key, check and application of a decision inside the post commit, automatic gift, ready line, sweep step.
- `npc_offers.py` (new): "may this character take this quest from this NPC now" (single offer).
- `post_quest_choices` (new table): one row per decision post. It is the public mark, the owner's text, the gift outbox and the once-only claim of the NPC reaction.

```
option click (dialogue window / AI panel) -> chip in the composer -> confirm -> POST move_and_post {quest_choice}
  early check (nothing spent) -> skills -> create_post
     before_commit: letter hook -> choice hook (stage claim or fail, pinned fact, post_quest_choices row)   = commit 1
  gates (commit 2) -> talk_to of this post (own session) -> gift (never raises) -> notifications -> response
  background: XP, mobs, stats, quest events -> handle_post(choice, talked):
     AI NPC: reply from the chosen branch;  non-AI or any failure: ready line;  either one claims reaction_state
  quest sweep (60 s): gifts still pending, reactions pending > 5 min
```

### 3.1 Tree walk and option key

`walk_tree(session, npc_id, character_id, start_claim_key=None) -> DialogueWalk | None`

- Loads the active tree once (same tree and root rule as `get_active_dialogue_for_npc`), builds one `RequirementContext`, prefetches the conditions of all options, walks breadth-first with a visited set.
- Passes options whose conditions hold. A `locked` option is neither walked nor offered. **Effect options are never walked through**: each applicable one (`_effect_applicable`) becomes a `Choice`.
- `DialogueWalk`: `nodes` (reachable without a decision), `choices` in walk order, `quest_texts` (quest id -> answer texts of reachable non-effect options whose conditions name that quest positively).
- Node actions are never executed. Read only.

`option_key` = sha1 hex of `"{effect_type}|{quest_id}|{to_stage_id or 0}|{text}"`, text stripped and with whitespace collapsed. It contains no node or option id, so it survives any re-save that keeps the text and target. If two available options give the same key (same words, same effect), the first in walk order is used.

### 3.2 API contracts

All routes are under `/locations`. Auth is JWT. "Owner" = `visibility.require_private_access` (owner or staff) for reads, `verify_character_ownership` for writes.

**A. Publishing: `POST /posts/` and `POST /{dest}/move_and_post`**

Request: new optional field on `PostCreate` and `MovementPostRequest` (ignored by the edit path).
```python
class QuestChoiceIn(BaseModel):
    npc_id: conint(gt=0)
    quest_id: conint(gt=0)          # only used to pick the error text; never trusted
    option_key: constr(regex=r"^[0-9a-f]{40}$")
quest_choice: Optional[QuestChoiceIn] = None      # a single object: one decision per post
```
Response: `PostResponse` gets optional fields.
```python
choice_mark: Optional[ChoiceMark]            # {npc_id, npc_name}: public, also in every feed payload
quest_update: Optional[QuestUpdateNotice]    # existing schema; create response only
choice_gift: Optional[ChoiceGift]            # {message, pending: bool}; create response only
talk_progress: List[TalkProgress] = []       # {npc_id, npc_name, quest_id, quest_title, ai_replies}; create response only
```

**B. `GET /npcs/{npc_id}/talk-state?character_id=`** (new, owner). Runs `_refresh_quests` for the owner's own read. No gate needed: it feeds the buttons and the composer.
```json
{"npc_id": 1509, "npc_name": "…",
 "choices": [{"option_key": "…", "quest_id": 12, "quest_title": "…", "text": "…"}],
 "choices_blocked_reason": null,
 "offer": {"mode": "open|single", "quest_id": null, "quest_title": null, "pending": false, "hint": null}}
```
`choices_blocked_reason` is the Russian reason a decision cannot be posted now (not next to the NPC, prison, NPC tier, NPC dead). Whether an option fails the quest is not revealed.
`choices` is **not** emptied when `choices_blocked_reason` is set: the character still sees what waits for him, the buttons are disabled with the reason. The reason is null when `choices` is empty (nothing to block).

**C. `GET /posts/quest-choices?character_id=&post_ids=1,2`** (new, owner, max 100 ids) -> `[{post_id, quest_title, text}]`, only rows whose `character_id` is that character.

**D. `GET /npcs/{npc_id}/dialogue/after-choice?character_id=`** (new, owner + `_require_npc_gate`) -> `DialogueNodeResponse` of the answer node of the newest decision, see 3.5. 404 «Продолжать нечего — начните разговор заново».

**E. Changed**
- `DialogueOptionResponse` + `by_post: bool = False`, `option_key: Optional[str]`, `quest_id: Optional[int]`, `quest_title: Optional[str]` (all set only for effect options of a per-character response; `quest_choice` needs them). For effect options `next_node_id` is returned as null (after `is_end` is computed), so the client never gets the answer node's id.
- `DialogueNodeResponse` + `after_choice: Optional[{quest_title}]` on GET dialogue (owner only): route D has something to show.
- `POST …/choose`: an option with **any** quest effect -> 409, nothing applied. Plain and conditional answers are unchanged.
- `POST …/action`: the node must be reachable, see 3.5.
- `GET /npcs/{id}/quests`: still a list, filtered in single mode (3.8).
- `POST /quests/{id}/accept`, action `give_quest`: 409 when not offered (3.8).

**Errors of a decision** (`detail` is a plain Russian string, as everywhere):

| Case | Code | Text |
|---|---|---|
| Bad shape | 422 | standard |
| Character is not standing at the post's location, or the NPC is elsewhere | 409 | «Решение можно принять, только когда вы рядом с жителем» |
| NPC dead / unconscious / not an NPC | 409 | «Житель сейчас не может вас выслушать» |
| No open gate and the post does not address the NPC | 403 | «Обратитесь к жителю в этом же посте: отметьте «Диалог с НПС»» |
| NPC reputation tier | 403 | existing text |
| Prisoner, NPC outside the prison | 409 | existing lock text |
| Quest not active (failed, overdue, turned in) | 409 | «Задание не взято» (existing) |
| Quest active, stage left the fork, or claim lost | 409 | «Выбор уже сделан» (existing) |
| Key not found while the quest is still on that stage (tree edited, conditions no longer met) | 409 | «Этот вариант изменился или больше недоступен. Выберите решение заново — текст поста сохранён» |
| Post too short | 400 | existing budget text |
| Direct `choose` | 409 | «Это решение принимают в посте: выберите вариант ещё раз, и он появится в редакторе поста» |

Security: input is bounded (hash regex, id lists); no new rate limiting, since posting has none today and the new reads are the same class as `capabilities`; all SQL uses bound parameters; option text is never written to logs.

### 3.3 A decision commits with the post

`crud.apply_dialogue_option` is replaced by two commit-free functions:
- `check_option_conditions(...)`: raises 403. `choose` uses it for conditional plain answers.
- `apply_option_effect(session, character_id, npc_id, option_text, effect) -> EffectResult(transitions, failures, from_stage_id, to_stage_id, cq_id)`: party rows via `stage_mirror_rows`, `enter_stage`, `advance_stages`, or `fail_rows` for `quest_fail`. It never commits or rolls back. **Every "nothing happened" outcome raises 409**: already on the target, lost claim, partly claimed party.

Order in both routes:
1. If the post has a choice or an `npc_dialogue` gate: `_refresh_quests` first.
2. After `check_sealed`: `quest_choices.check_for_post(...)` runs the checks of the table above, including `check_not_locked_for_quest` with the NPC's location. A choice needs `character location == NPC location == post location`, staff included. The access rule accepts an open gate **or** this post's own `npc_dialogue` target.
3. `_validate_intent_post(..., choice=True)` adds `QUEST_CHOICE_SYMBOL_COST = 300` (300 alone, 800 when the post also opens the dialogue).
4. *(Corrected by Backend Dev: the commit runs right BEFORE `execute_plan`, not after it. `execute_plan` locks the post counter until the post commit; a commit after the cast would drop that lock. The lock is a locking read, so the snapshot is still taken after the cast.)* `session.commit()` ends the read-only transaction, so that the hook does not re-check against an old MySQL snapshot (`expire_on_commit=False`, no writes pending).
5. `before_commit = compose_hooks(letter_opener, choice_applier)`. The choice hook resolves the key again with a new context, applies the effect, pins the fact and inserts the `post_quest_choices` row. Any exception rolls back post, letter and choice together. `_create_written_post` refunds mana and energy as today.
6. After commit 1: `notify_transitions` / `notify_failures`, errors swallowed.

**No failure after the commit.** A decision cannot be combined with a move (step 2), and `move_and_post` **skips `_update_character_location` and `consume_stamina` when the character already stands at the destination**. For such a post both calls do nothing useful: character-service changes state only inside `if moving`, and the stamina amount is 0. The activity lock is still checked at the start of the route. After commit 1 a decision post therefore has no call that is allowed to fail the request: the remaining steps (gates, talk, gift, marks, visit tracking) are caught and logged. In-place posts without a decision gain the same protection.
Unchanged: a post that really moves can still answer 409 / 500 after it was saved. Its text is in the feed, and `talk_to` can still be counted by opening the window.

**A retry after a lost response** meets 409 «Выбор уже сделан». The composer then keeps the text, refetches the feed and marks the chip stale (3.9).

Deleting or editing the post does not undo the decision (same as a letter). The edit path cannot add, change or remove one.

### 3.4 Database: migration `091_post_quest_choices`

Checks-first like 090; downgrade drops the table and the index.
```sql
CREATE TABLE post_quest_choices (
  post_id INT NOT NULL PRIMARY KEY,
  character_id INT NOT NULL, npc_id INT NOT NULL,
  quest_id BIGINT NOT NULL, character_quest_id BIGINT NOT NULL,
  effect VARCHAR(20) NOT NULL, from_stage_id BIGINT NULL, to_stage_id BIGINT NULL,
  option_text VARCHAR(500) NOT NULL,
  answer_text TEXT NULL, answer_claim_key CHAR(36) NULL,          -- snapshot of the answer node
  action_type VARCHAR(30) NULL, action_data JSON NULL,
  action_state VARCHAR(10) NOT NULL,       -- none | pending | manual | done | failed
  action_attempts INT NOT NULL DEFAULT 0, action_next_at DATETIME NULL,
  reaction_state VARCHAR(10) NOT NULL,     -- pending | ai | ready | none
  reaction_post_id INT NULL,
  created_at DATETIME NOT NULL,
  KEY ix_pqc_char_npc (character_id, npc_id, created_at),
  KEY ix_pqc_reaction (reaction_state, created_at),
  KEY ix_pqc_action (action_state, action_next_at)
);
CREATE INDEX ix_nair_char_npc ON npc_ai_replies (character_id, npc_id, id);
```
No foreign keys, as in the other per-post side tables. `answer_claim_key` uses the same column type as `dialogue_nodes.claim_key`. `npc_ai_replies.dialogue_node_id` stays unused.
**Rollback:** revert the code, then downgrade. Stages already moved stay valid. Gifts still `pending` must be delivered before the table is dropped (check `action_state='pending'`).

### 3.5 The action on the answer node, and the rest of the conversation

The hook stores a snapshot of the answer node, so a later tree save cannot lose the gift.

| Action | After a decision |
|---|---|
| `give_item`, `give_gold`, `give_xp` | `pending`: delivered automatically |
| `start_battle`, `teleport`, `heal`, `train_skill`, `give_quest`, `open_shop` | `manual`: never automatic (a post must not start a fight or move the character); the player presses the button in the after-choice node |
| none / misconfigured | `none` / `failed` (logged) |

**Gift delivery** `deliver_gift(post_id)` runs before the response, in its own session, inventory timeout 5 s, and never raises. It uses the existing claim `dialogue_node_claims (character_id, claim_key)` and key `crud.dialogue_gift_key(character, claim_key)`:
- item: claim `pending`, commit, inventory POST with the operation key, then claim and `action_state` = `done` in one commit;
- gold / XP: claim, payment (`add_experience(commit=False)` for XP) and `action_state='done'` in one commit;
- claim already done (taken earlier): `action_state='done'`, nothing given again.

So inline delivery, the sweep and a manual click can overlap and still give one gift.
**Recovery:** on failure the row stays `pending`, `action_attempts` grows, `action_next_at` = now + min(2^attempts, 60) minutes, without a limit on attempts. The sweep retries; the after-choice node also shows the usual gift button, which calls the same function. Only "the item no longer exists" (404) ends as `failed` with an error log. The response carries `choice_gift.pending=true` and «Предмет будет выдан чуть позже»; a later delivery sends a notification.
The gift goes to the author of the post only (as today, where the clicking player gets it). It is also delivered to a prisoner, because it is part of the decision; without it the quest could not be finished.

**The rest of the conversation.** After the post the root shows the options of the new stage as usual. In addition the window shows «Продолжить разговор о решении» (`after_choice`), which opens the answer node through route D, with its exact text, its plain options and its action. Available for the newest decision with this NPC while its quest is active or the decision is under 24 h old, and the dialogue gate is open. If the node is gone from the tree, the stored text is returned without options.

**`run_dialogue_action` reachability** (fixes the unrelated bug of 2.11): the node must be in `walk_tree(...).nodes`, or in a walk that starts from the character's current after-choice node. Otherwise 409 «Разговор изменился — начните его заново». For the after-choice node itself:
- a gift is routed to `deliver_gift`;
- `teleport` and `heal` work once per decision (conditional `manual -> done`, returned to `manual` if the call fails);
- `train_skill` and `give_quest` keep their own guards;
- `start_battle` may be repeated while the quest is active, because a lost fight must be repeatable.

Prisoners keep the FEAT-248 rule for manual actions: only `give_quest`.

### 3.6 NPC reaction

`_schedule_npc_ai` also runs for a post with a choice and no dialogue gate. Targets = the chosen NPC first, then the addressed ones, unique. `handle_post` gets `choice_post_id` and `talked` (3.7). Its early "no key" return and the AI-enabled filter apply per NPC and no longer end the whole task.

**AI reply.** New prompt block `<решение>`, built only from the stored row: quest title, chosen option text, answer text (clipped to 1500), the reached stage's title and description, what was handed over. One new sentence in `RULES`: retell the answer in your own words, keep its facts, do not mention other options. No other branch is read; `_example_lines` stays root-only.

**Exactly one public reaction.** Both writers publish through `crud.create_post(before_commit=claim)`, where `claim` is `UPDATE post_quest_choices SET reaction_state=:s, reaction_post_id=:p WHERE post_id=:id AND reaction_state='pending'`; `rowcount != 1` aborts that NPC post. `reaction_state` is also checked before the model is called.

| Situation | Result |
|---|---|
| AI reply published | `ai` |
| NPC without AI, no key, switched off, fuse, refusal, timeout, validation, any exception | ready line -> `ready` |
| AI row stuck / process restarted | sweep after 5 min -> ready line; a late AI reply loses the claim and is dropped |
| Source post deleted | `none`, nothing published |
| NPC died or left meanwhile | `none`; the author gets the answer text as a personal notification |
| The option has no answer node or its text is empty | AI replies as usual; without AI `none` |

The ready line is a normal NPC post (`count_as_written=False`), text = stored `answer_text` turned into paragraphs with the existing helpers, no AI mark. The author gets the existing `npc_ai_reply` WS event so the page refetches.

**Sweep:** new step `quest_choices.sweep_step` in `quest_failure.sweep_once`, up to 50 gifts and 50 reactions per pass, own commits. If the quest sweep is disabled by its switch, only inline delivery, the manual button and the direct reaction remain (document it).

**Memory.** In the hook: delete this pair's earlier `source='choice'` line for the same quest, then `pin_fact(source='choice', quest_id, stage_id)` with «Решение по делу «{title ≤ 80}»: {option text}», cut to 300 with «…». It works for NPCs without AI too. `pinned_facts_for` changes to: the 5 newest `admin` lines plus the newest others up to `NPC_PINNED_FACTS_PER_PAIR_MAX = 15` in total, returned oldest first.

**Privacy.** The option text is stored in `post_quest_choices`, `character_quest_stages.choice_text` and the pinned fact. It leaves the server only through routes B and C, GET dialogue, the owner's journal and the staff memory page. Feed marks carry `{npc_id, npc_name}` only. `AiReplyMark` is not extended. The ready line shows the NPC's answer, not the option (accepted in section 1).

### 3.7 `talk_to` at posting

- **Candidates are collected before the post is created**, after `_refresh_quests`: for each `npc_dialogue` target that is an NPC, stands at the post's location, is alive and conscious and passes the tier, the open `talk_to` objectives (`cq_id`, `objective_id`, stage) of the current stages.
- **Counted after commit 2**, awaited before the response in its own session (`_count_talks`); in a moving post after the location update. The background events and the AI task therefore see the result, and so does the page's first refetch. Errors are logged; opening the window still counts.
- **Order with a decision:** only objectives that were open *before* the decision count. A new stage "talk to the same NPC" created by this post's decision is not closed by the same post; it needs a new post or opening the window. Likewise one post closes at most one `talk_to` stage per quest and NPC.
- **Exactly once:** one event per objective with `meta.quest_objective_ids=[id]` and receipt `talk:{gate_id}:{cq_id}:{objective_id}`, where `gate_id` is the newest open `npc_dialogue` gate for this NPC. GET dialogue uses the same keys, so post + window, or repeated openings, count once per gate, also when `target_count > 1`. An NPC without a location has no gate and keeps the old call. `_objective_matches` restricts `talk_to` by `quest_objective_ids` when it is present. Party mirroring is unchanged.
- A decision-only post (no `npc_dialogue` gate) does not count `talk_to`. A gate opened later by editing or moderation does not either; opening the window does.

**AI context, block `<дела_скитальца>`:** the character's active quests that concern this NPC although he may not be the giver (max 3): those just counted by this post, plus those whose current stage has a `talk_to` / `deliver` objective aimed at him, plus those in `walk.quest_texts`. For each: title, the stage talked about (title and description, taken *before* counting), the objective, the current stage, up to 2 tree texts (600 characters each). If a decision is waiting, the block says only that the traveller has to decide and that the NPC must not decide for him; option texts are not included. Quests given by the NPC stay in `<задания>`.

**NPCs without AI:** `talk_progress` comes back with the post. The page opens that NPC's dialogue window for the first such NPC and shows a toast for the others («{имя} готов рассказать о деле «…» — откройте разговор»). If an AI reply to a counted talk fails, the author gets the same sentence as a notification. The text also stays readable in the window while the gate is open.

### 3.8 Single offer

`npc_offers.offer_state(session, npc_id, character_id)`:

1. Mode `open` if `feature_available` is false (no key, switched off, fuse), the NPC's AI is off, or the NPC has no location.
2. Take the newest `npc_ai_replies` row of the pair, ignoring `npc_elsewhere`, `npc_unavailable`, `post_gone` (otherwise a badly addressed or deleted post would open the list).
   - `pending` under 5 min: still `single` with the previous offer, `pending: true`. Older: `open`.
   - `failed`, or `skipped` with `no_key` / `disabled` / `fuse` / `npc_off`: `open`.
   - `done` with reason `offer_untagged`: `open`.
3. An `npc_dialogue` gate of the character for this NPC, any status, with a `post_id` newer than the `source_post_id` of the newest row (ignored ones included), older than 5 min: `open`. This covers a restart before the row was written.
4. Otherwise `single`. The offer is `offered_quest_id` of the newest `done` row that has one, if its card is still `available` without `locked_reason`; else none.

So a chat reply keeps the offer; a new offer, taking the quest, or its unavailability ends it. Every `open` caused by a failure ends with the next successful reply. Rows from before the deploy work as they are.

**Enforcement** (`require_offered`, 409): `POST /quests/{id}/accept` for source `npc` (giver = `quest.npc_id`) and `_action_give_quest`. Not in `crud.accept_quest`, so boards, notes, places, world quests taken elsewhere and GM offers are untouched. Party quest: the leader's state counts, since only the leader accepts. Texts: «{npc} предлагает вам другое дело. Спросите о нужной работе в новом посте» / «Сначала спросите жителя о работе в посте».
**List:** the route `GET /npcs/{id}/quests` returns active cards plus the offered one in single mode; hint leads are recorded from the filtered cards only. Turn-ins are unchanged. `crud.get_available_quests_for_npc` stays unfiltered because the AI builds its own list from it.
**Hint** when nothing is offered: «Спросите о работе в посте: цель обращения — «Запрос на задания»», or «Сейчас у жителя нет для вас дел» if nothing is offerable.

**Tag protocol.** When there is something to offer, the last line is mandatory: `[задание N]`, or `[задание 0]` for "offered nothing". The rumour tag is unchanged. The server asks again (the one existing retry, all problems in one message) when:
- the line is missing or N is not in the list;
- the tag is 0 but the text contains the title of an offerable quest;
- the tag is 0 and the purpose is `quests`.

The first body that is valid apart from the tag is kept. If the retry has no usable tag, breaks another rule or fails technically, the kept (or new valid) body is published without an offer card, status `done`, reason `offer_untagged`, and the **full list opens** until the next reply. The server does not attach a quest itself: the card would not match what the NPC said. With no valid body the reply fails as today, and the list opens too.

**Nobody stays without quests:** a request with the purpose «Запрос на задания» ends in a tagged offer, an open list, or "nothing available". With more than 8 offerable quests, `_offerable_quests` puts quests never offered to this character first, so the 9th gets its turn. The prompt also names the current offer, so the NPC repeats it or moves to another on request.

**Buttons:** when a quest is offered, `actions` is saved without `quests`; the client also hides it on old rows.

### 3.9 Frontend

- **State** `pendingChoice {npcId, npcName, questId, questTitle, optionKey, text}` lives in `LocationPage`, one at a time (a new pick replaces it with a toast). It is set from `NpcDialogueModal` and `AiReplyPanel` (`onPickChoice`), which closes the window, opens the composer and scrolls to it.
- **Composer:** removable chip «Решение: <имя>» with the exact text under it (it is the author's own screen); +300 in the budget; if the NPC has no open gate, the «Диалог с НПС» target is added automatically. Submit asks through `ConfirmDialog`: «Точно? Изменить решение будет нельзя».
- **On error** the text, chip and selections stay. `talk-state` is refetched; if the key is gone, the chip turns red: «Вариант больше недоступен — уберите фишку или выберите заново», and submit is blocked with that text. It is **not** dropped silently. The feed is refetched too, so a post saved before a lost response becomes visible.
- **AI panel:** under the *newest* AI reply per NPC addressed to the active character: choice buttons with the note «Возможно, это не единственный путь: другие жители могут предложить иное». «Взять» only while `offer.quest_id` equals the card's quest or the mode is `open`; otherwise «Предложение уже неактуально». `talk-state` is loaded once per such NPC and refetched after a post, an `npc_ai_reply` and `QUEST_UPDATED_EVENT`.
- **Dialogue window:** a `by_post` option creates the chip instead of calling `choose`; «Продолжить разговор о решении» loads route D; `choose` stays for the rest.
- **Quest window:** hint / empty state from `offer`; the list is what the server sends.
- **Feed:** mark «Решение: <имя>» for everyone; the author's own posts also show the exact text from route C.
- After success: toasts for `quest_update` and `choice_gift`, `QUEST_UPDATED_EVENT`, and the `talk_progress` behaviour of 3.7. «Житель думает» also waits for the chosen NPC when he answers by AI.
- Everything at 360px, Tailwind, TypeScript, no `React.FC`, every failed request visible in Russian. New read failures show an inline message with «Повторить», not an empty panel.

### 3.10 Deploy, existing players, checks

- Players already on a fork need no data change: choices are computed on read, open gates stay valid, and the window hands out the chip at once.
- Tabs opened before the deploy get the 409 text of `choose`; the old window already shows `detail` and restarts from the root.
- **Pre-deploy, read-only on prod (PM):** effect options whose answer node has an action (expected «Письмо Командора» and tree 59), effect options without an answer node, `talk_to` with `target_count > 1`, consecutive `talk_to` stages with the same NPC, options conditioned on the `talk_to` stage itself (hidden once it is counted, as today).
- **MySQL check (not SQLite):** two concurrent posts with different choices of one fork, a letter + choice rollback, migration up / down / up.

### 3.11 Limits accepted by this design

1. A decision cannot be posted together with a move: the player comes first, then decides.
2. In single mode locked quests («Нужно: …») of AI NPCs are not listed, as section 1 says "only the offer, taken ones and turn-in".
3. The server cannot prove that free text offers a quest; the mandatory tag, the title check and the open list limit the harm.
4. Healing cast in the same post is not reverted if the choice loses a race (same as the letter).

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Backend tasks 1-5 edit the same files and run strictly in sequence. Task 6 can start after #1 (the contracts are fixed in 3.2). QA task 8 must not run at the same time as backend tasks that edit the tests it touches. Nobody commits or pushes.

Test files are under `services/locations-service/app/tests/`; frontend component paths are under `services/frontend/app-chaldea/src/components/pages/LocationPage/`.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | **Foundation of decisions.** Migration 091 and model; schemas of 3.2; `quest_choices.py`: `walk_tree`, `option_key`, `check_for_post`, `choice_applier`, `compose_hooks`; add commit-free `apply_option_effect` and `check_option_conditions` (the old `apply_dialogue_option` stays until #2 switches the route); decision fact in the hook; new selection in `pinned_facts_for` (3.1, 3.3, 3.4, 3.6 Memory) | Backend Developer | DONE | `alembic/versions/091_post_quest_choices.py`, `models.py`, `schemas.py`, `quest_choices.py` (new), `crud.py`, `npc_fates.py` | — | `py_compile` passes; migration up / down / up on MySQL; no commit or rollback inside `apply_option_effect`; every "nothing happened" path raises 409; the key is unchanged after a tree re-save; the walk ends on looped trees and never enters an effect option |
| 2 | **Decision through a post, end to end without the NPC reaction.** Both publish routes (check, budget, fresh snapshot, composed hooks, notifications, response fields); skip location / stamina calls for in-place posts; close `choose` for both effects and remove `apply_dialogue_option`; `by_post` / `option_key` in options; routes B (choices part), C, D; public `choice_mark` in all feed payloads; `deliver_gift` + sweep step for gifts; reachability in `run_dialogue_action`. **This fixes the bug "run_dialogue_action does not check that the node can be reached"**, so it is not filed in ISSUES.md (3.2, 3.3, 3.5) | Backend Developer | DONE | `main.py`, `crud.py`, `schemas.py`, `quest_choices.py`, `quest_failure.py` | #1 | Post and choice commit or roll back together on both routes; all errors of the 3.2 table; an in-place post makes no `update_location` / `consume_stamina` call, a moving one still does; gift given exactly once with inline + sweep + click; inventory failure leaves `pending` and is recovered; no option text in any public payload; an unreachable gift node answers 409 |
| 3 | **`talk_to` at posting.** Candidates before the post, `_count_talks` after the gates, shared receipts with GET dialogue, `talk_progress` (3.7) | Backend Developer | DONE | `main.py`, `crud.py`, `quest_choices.py`, `schemas.py` | #2 | Counted before the response; post + window = one count, also with `target_count = 2`; absent, dead, unconscious or tier-closed NPC does not count; a stage created by the same post's decision is not closed; party mirror unchanged |
| 4 | **NPC reaction.** `handle_post` with `choice_post_id` / `talked`; `<решение>` and `<дела_скитальца>` blocks; ready line; `reaction_state` claim in both writers; sweep of stuck reactions; notification when a counted talk gets no AI reply (3.6, 3.7) | Backend Developer | DONE | `npc_ai.py`, `npc_ai_context.py`, `npc_ai_prompts.py`, `main.py`, `quest_choices.py`, `quest_failure.py` | #3 | Every row of the 3.6 table; never two reactions, including a late AI reply after the sweep; other branches and unchosen option texts never in the prompt; a post without choice or dialogue gate schedules nothing |
| 5 | **Single offer.** `npc_offers.py`; tag protocol with one retry and `offer_untagged`; enforcement in accept and `give_quest`; list filter; `offer` in talk-state; `actions` without `quests`; rotation above 8 quests; current offer in the prompt. Update `docs/services/locations-service.md` for the whole feature: routes, table, sweep step, switch caveat, limits of 3.11 (3.8) | Backend Developer | DONE | `npc_offers.py` (new), `npc_ai.py`, `npc_ai_context.py`, `npc_ai_prompts.py`, `npc_capabilities.py`, `main.py`, `schemas.py`, `docs/services/locations-service.md` | #4 | Every state of 3.8 gives the described mode; direct accept of a quest not offered -> 409; boards, items, places, GM offers and NPCs without AI unchanged; at most 2 model calls per reply; untagged twice -> post published and full list open |
| 6 | **Composer and feed.** Types and API; `pendingChoice` in `LocationPage`; chip, budget, automatic dialogue target, confirmation, stale state; response toasts; `talk_progress` behaviour; mark in the feed and own text (3.9) | Frontend Developer | DONE | `LocationPage.tsx`, `PostCreateForm.tsx`, `PostActionsPicker/PostActionsPicker.tsx`, `PostCard.tsx`, `types.ts`, `src/types/npcAi.ts`, `src/types/quests.ts`, `src/api/npcAi.ts` | #1 | `npx tsc --noEmit` and `npm run build` pass; the text survives every error; a stale chip is shown, not dropped; one chip at a time; usable at 360px; all errors visible in Russian |
| 7 | **Windows and AI panel.** Choice buttons and offer card under the newest reply; `by_post` options and «Продолжить разговор о решении» in the dialogue; offer mode in the quest window. Update `docs/services/frontend.md` (3.9) | Frontend Developer | DONE | `AiReplyPanel.tsx`, `NpcDialogueModal.tsx`, `NpcQuestsModal.tsx`, `NpcProfileModal.tsx`, `PostCard.tsx`, `LocationPage.tsx`, `docs/services/frontend.md` | #5, #6 | `tsc` and build pass; an option moving a quest never calls `choose`; no «Задания» button next to an offer; empty state with the hint; load errors with «Повторить»; 360px; live check of #6 and #7 against the finished backend |
| 8 | **Tests: decisions, gifts, talk.** Three new files; update the files listed in 2.9. Cover both routes, letter + choice in one post, rollback and mana refund, tree re-save, prisoner inside / outside the prison, party (second member gets 409), `quest_fail`, in-place vs moving calls, reachability of actions, strangers on routes B-D (403) and a payload scan proving the option text is absent from the feeds | QA Test | DONE | `test_quest_choice_post.py`, `test_quest_choice_gift.py`, `test_talk_to_post.py`, existing tests of 2.9 | #5 | pytest of locations-service green for these files; 30 s per-test limit kept; claim race and rollback also run on the dev MySQL, result logged |
| 9 | **Tests: reaction, memory, single offer.** Two new files; update `test_npc_ai_pipeline.py`, `test_npc_ai_purposes.py`, `test_npc_capabilities.py`, `test_npc_fates.py` (selection of pinned lines). Model clients mocked. Cover every row of the 3.6 table and every state of 3.8, late AI after the sweep, no row after a restart, two untagged replies, technical failure of the retry, more than 8 quests, party leader | QA Test | DONE | `test_npc_choice_reaction.py`, `test_npc_single_offer.py`, existing files named here | #8 | Full pytest of locations-service green |
| 10 | **Review.** Checklist, `py_compile`, pytest, `tsc`, build, live check on localhost: fork with an AI NPC and without AI, AI switched off, a «Письмо Командора»-type gift with inventory-service stopped and started again, tree re-saved with the chip in the composer, single offer and direct accept, `talk_to` with both kinds of NPC, 360px, console without errors, FEAT-248 prison, a stranger's view of the feed | Reviewer | DONE | all | #1-#9 | All checks pass; docs updated; no commit or push made |

For PM, outside the code: the pre-deploy queries of 3.10, and the Technobook articles on dialogues and AI NPCs after the deploy.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-21
**Result:** FAIL (incomplete) — no blocking code defect found, but the mandatory live check was not finished, so this is not a PASS.

The live session was stopped when the browser tool's output filter blocked one result; per the task rules it was not worked around. The remaining live items below need another run.

#### Issues Found (none is blocking)
| # | File:line | Description | Severity | Assigned To |
|---|-----------|-------------|----------|-------------|
| 1 | `quest_choices.py:282` | A stage the option leads to was deleted: the text is «Выбор уже сделан» although nothing was chosen. The option is not offered then, only a chip already in the composer meets it; the text and the red chip stay. Acceptable. | LOW | optional |
| 2 | `npc_offers.py:78` | An AI reply dropped as `reaction_taken` opens the full list until the next reply. It gives the player more, never less. Acceptable; add the reason to `IGNORED_REASONS` if unwanted. | LOW | optional |
| 3 | `main.py:4126` | `give_quest` on the answer node after a decision with an AI NPC answers 409 unless the AI offered that quest. No such tree in the exports; check with the pre-deploy query. | LOW | PM (query) |
| 4 | `quest_choices.py:822,843` | A ready line that always fails is retried every sweep without a limit, oldest first, 50 per pass: 50 such rows would block newer ones. | LOW | optional |
| 5 | frontend | After a decision the author sees two equal toasts «новый этап» (response + push). Cosmetic. | LOW | optional |

Known counter deadlock (1213 -> 500, `docs/ISSUES.md`): LOW is right. The loser rolls back completely, and the composer keeps text and chip on any error (the same catch path was seen live with a 409; the 500 itself was not provoked).

#### Automated Check Results
- [x] `npx tsc --noEmit`, `npm run build` — PASS
- [x] `py_compile` — PASS
- [ ] pytest, new and changed files — 1652 passed, 1 skipped, 1 failed: `test_quest_branches.py::test_jump_back_to_retry_and_choose_again` (repeated alone: 3 passed, 1 failed). Probable cause: the local container clock steps back about 1 s (measured twice in 25 s), and stage history is ordered by `entered_at`. It looks like an environment flake, not a defect of the diff; CI has to confirm
- [x] Migration 091 on MySQL, up / down / up — PASS
- [x] `docker compose config`, `git diff --check` — PASS

#### Live Verification Results (http://localhost, character 763, NPC without AI; AI switched off)
- Seen: `talk_to` counted by the post; direct `choose`, a hidden gift node and the answer node before the decision -> 409; short post -> 400; unknown key -> 409; malformed key -> 422; chip, exact words, confirmation; tree text changed with the chip in the composer -> clear error, text kept, red chip, «Проверить снова» works after the text is restored.
- Seen: decision published with inventory-service stopped -> 200, gift `pending`, ready line posted once, fact pinned, mark and own text in the feed. After the service was started, 5 parallel gift clicks were sent; the database shows the gift `done` and exactly one item (9 -> 10). The answers of those clicks were in the blocked result.
- **Not verified live:** a stranger's view of the feed and the 403 of the new routes, a retry / the other branch after the decision, prison, NPC with AI (buttons, single offer, direct accept), 360px, console on the working page. By code reading: public marks carry only the NPC, the routes check ownership.

### Review #2 — 2026-12-21
**Result:** PASS, provided the full pytest run started by the coordinator ends green (not run by the Reviewer).

**Fixes of review #1, read critically**
- Closing after 24 h (`_give_up_reaction`): uses the same conditional claim (`reaction_state='pending'`) as the AI reply and the ready line, so nothing public can follow it and it cannot follow a public answer. One last public try comes first. The claim is committed before the notice: a lost notice is not repeated, the answer stays readable through «Продолжить разговор о решении» while that is available.
- Sweep: failing rows no longer hold back new ones; overdue rows always leave the queue. Gifts are never dropped, each failure moves them back.
- Deleted target stage: accurate text now. No code orders by `entered_at` any more; it is only displayed. "Newest decision" goes by `post_id`. Correction of review #1: the flaky test had a real cause in the code (order by time), now fixed.
- Findings 1, 4 and 5 are fixed. 2 (late AI reply opens the list) is accepted. 3 is closed by the prod query of PM (no `give_quest` there).

#### Issues Found
| # | File:line | Description | Severity | Status |
|---|-----------|-------------|----------|--------|
| 1 | tests environment | While the full pytest ran inside `locations-service`, three GM-offer notifications («Летописец предлагает вам задание «Квест 1»») appeared for local user 5: probably a test publishes to the real local RabbitMQ. Not proven; local only, not part of this feature. | LOW | to check |

#### Automated Check Results
- [x] `tsc`, build, `py_compile` of the three changed backend modules, `git diff --check` — PASS
- [x] Targeted tests (strangers / public payload 4, reaction sweep 5) — PASS
- [ ] Full pytest — run by the coordinator

#### Live Verification Results (http://localhost, character 763; no model call: AI off whenever a post was written)
- NPC with AI, seeded reply: only the offered quest is listed, «Взять» works, no «Задания» button, direct accept of another quest -> 409; after taking it the hint appears; a reply skipped as `disabled` opens the whole list.
- Decision picked under the AI reply and published from prison (NPC in the same place), AI off: one stage toast, item given once (9 -> 10), one ready line. Decision to an NPC outside the prison -> 409.
- Repeating the decision and choosing the other branch, both routes -> 409 «Выбор уже сделан».
- 360px (iframe): buttons and composer with the chip fit, no horizontal overflow. No console errors.
- **Verified by tests and code, not live:** a stranger's view of the feed and the 403 of the new routes. **Not live either:** a real AI reply, the 24 h closing (tests only).

---

## 6. Logging (filled by all agents — in Russian)

[LOG] 2026-12-21 07:40 — PM: владелец утвердил правила; фича создана, запускаю анализ
[LOG] 2026-12-21 07:50 — Analyst: анализ завершён, затронуты locations-service и фронтенд; главный риск — в «Письме Командора» предмет выдаётся сразу после выбора, без доработки задание станет непроходимым

[LOG] 2026-12-21 — PM: анализ принят, решения записаны, запускаю архитектора
[LOG] 2026-12-21 — Architect: спроектировано решение (миграция 091, 3 новых ручки) и 10 задач; баг с прямым запросом скрытых подарков закрывает задача 2, баг со взятием задания без разговора добавлен в ISSUES.md
[LOG] 2026-12-21 — Backend Dev: задача 1 готова — миграция 091 (up/down/up на dev MySQL), quest_choices.py (обход дерева, ключ варианта, хук публикации), применение выбора без коммита; строк памяти жителя теперь до 15
[LOG] 2026-12-21 08:05 — Frontend Dev: задача 6 готова — фишка «Решение: <имя>» в редакторе поста, подтверждение, метка в ленте и текст для автора; tsc и сборка проходят, вживую не проверено (будет с задачей 7)
[LOG] 2026-12-21 — Backend Dev: задача 2 готова: решение публикуется вместе с постом на обоих маршрутах, прямой choose закрыт, подарки выдаются один раз и дожидаются свипа, маршруты talk-state / quest-choices / after-choice
[LOG] 2026-12-21 — Backend Dev: задача 3 готова: разговор (talk_to) засчитывается постом один раз на гейт, окно диалога использует те же квитанции
[LOG] 2026-12-21 — Backend Dev: задача 4 готова: житель отвечает на решение ровно один раз — ИИ или готовой репликой, зависшие ответы добирает свип
[LOG] 2026-12-21 — Backend Dev: задача 5 готова: одно предложение за раз у жителей с ИИ (npc_offers.py), обязательная строка [задание N], документация сервиса обновлена
[LOG] 2026-12-21 — Frontend Dev: задача 7 готова — кнопки решений и карточка предложения под ответом ИИ, решения и «Продолжить разговор» в окне диалога, подсказки в окне заданий; задачи 6 и 7 проверены вживую на localhost (в том числе 360px), тестовые данные удалены
[LOG] 2026-12-21 — QA Test: задача 8 готова: решения постом, подарки и разговоры покрыты тремя новыми файлами; тесты прямого choose переведены на публикацию поста, проверка самого эффекта сохранена
[LOG] 2026-12-21 — QA Test: задача 9 готова: реакция жителя, память и одно предложение покрыты двумя новыми файлами; полный pytest locations-service — 7382 passed, 9 skipped
[LOG] 2026-12-21 — QA Test: проверка на локальном MySQL (по 20 повторов): из двух одновременных постов с разными решениями всегда проходит ровно один, у проигравшего нет ни поста, ни решения, ни вскрытого письма, ни строки памяти; в отряде второй получает 409. Сорвавшееся применение навыка поста не оставляет, проигранная гонка после него возвращает ману и энергию. Тестовые данные удалены
[LOG] 2026-12-21 — QA Test: обнаружен баг, добавлен в ISSUES.md: два одновременных поста ОДНОГО персонажа блокируют друг друга на счётчике постов, проигравший получает 500 вместо 409 (воспроизводится и на обычных постах без решения, данные не портятся)
[LOG] 2026-12-21 — Reviewer: ревью №1: PASS не поставлен — блокирующих ошибок в коде не нашёл, но живая проверка не закончена (фильтр вывода браузера заблокировал результат, обходить не стал); не проверены вживую чужой взгляд на ленту, тюрьма, житель с ИИ и 360px; тестовые данные удалены
[LOG] 2026-12-21 — Backend Dev: замечания ревью: вечные повторы готовой реплики ограничены сутками и не задерживают новые решения (подарки не теряются); удалённый этап даёт точный текст вместо «Выбор уже сделан»; плавающий тест test_jump_back_to_retry_and_choose_again — причина в коде: путь этапов сортировался по времени, а часы хоста отскакивают назад на ~1 с; теперь порядок по id, добавлен тест
[LOG] 2026-12-21 — Reviewer: ревью №2: PASS при условии, что полный pytest у координатора зелёный; вживую проверены житель с ИИ (одно предложение), тюрьма, повтор и замена решения, 360px; чужой взгляд на ленту проверен тестами, не вживую; тестовые данные удалены
[LOG] 2026-12-21 — PM: проверка №2 — PASS, фича закрыта
[LOG] 2026-12-21 — Backend Dev: доработка после выкатки: ИИ-житель знает, по какому чипу задания к нему пришли, и свою часть в чужих квестах (описание, кто передал, пройденные этапы, сдача ему); дела важнее старой заметки, заметка больше не хранит отрицание; тесты с подставной моделью

---

## 7. Completion Summary (filled by PM on close — in Russian)

### Что сделано
- Выбор на развилке (и варианты, проваливающие задание) — через пост с фишкой «Решение: <имя>», +300 символов, с подтверждением; пост и выбор сохраняются вместе. Прямое нажатие в диалоге закрыто на сервере.
- Предмет/деньги на реплике сразу после выбора выдаются автоматически один раз, с повтором при сбое.
- Житель отвечает на решение: ИИ — по выбранной ветке, иначе готовая реплика. Решение закрепляется в памяти жителя; ИИ получает 15 свежих закреплённых строк.
- ИИ-житель предлагает одно задание; список открывается целиком, если ИИ недоступен.
- `talk_to` засчитывается постом с обращением к жителю; у жителя без ИИ окно диалога открывается само.
- Миграция 091 (`post_quest_choices`).

### Что изменилось от первоначального плана
- Решение нельзя опубликовать вместе с переходом на другую локацию.
- Порядок этапов считается по id, а не по времени (нашёл нестабильный тест).

### Оставшиеся риски / follow-up задачи
- Настоящий ответ ИИ на решение проверить на проде после выкатки; следить за строками `offer_untagged` (повторный платный запрос).
- Вид ленты глазами постороннего проверен тестами, не вживую.
- Статьи Технобука о диалогах и ИИ-жителях; одновременные посты одного персонажа → 500 (ISSUES.md).
