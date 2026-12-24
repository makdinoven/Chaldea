# FEAT-267 — Консультант (ИИ-помощник по сайту)

Status: DONE

## 1. Feature Brief (RU)
Владелец (2026-12-24): кнопка «Консультант» нужна — ИИ-модель, которая отвечает игрокам по сайту, по вопросам из Архива, Технобука и т.п.

Решения владельца:
- Лимит — 3 вопроса в день (на аккаунт; день по Киеву, как у рулетки).
- Ответ — пересказ своими словами, кратко, со ссылками на статьи-источники («Подробнее: Архив → …, Технобук → …»); короткая цитата в одну строку — только когда важна точная формулировка (правило, название, дата).

Решения PM (дефолты):
- Источники: статьи Архива (только чтение — Архив территория лорадмина) и статьи Технобука/руководства. Ничего не выдумывать: если в источниках нет ответа — честно сказать и подсказать, где искать / написать в поддержку (тикет).
- Модель и ключ — та же связка OpenRouter/DeepSeek, что у ИИ-жителей (FEAT-246/247), с жёсткими лимитами токенов; расходы видны в логах так же, как у жителей.
- Страница `/consultant` в стиле сайта: чат-история последних вопросов игрока (свои), счётчик «Осталось вопросов сегодня: N из 3», ответы со ссылками.
- Вопросы — только про игру/сайт; prompt-injection и офтоп — вежливый отказ.
- Мир — Эйдонэя (никогда «Халдея»), деньги — марки.

## 2. Analysis
- The AI stack (FEAT-246/247) lives in locations-service: `npc_ai._create` (OpenRouter / Anthropic dispatch, error normalisation to `_Fail`), `npc_ai_state` (model, key booleans, monthly fuse `npc_ai_spend`). Archive (`archive_articles`) and Guide/Технобук (`game_rules`, sections site/roleplay/technobook, routes `/guide/:section/:id`) are also locations-service tables → the consultant goes there: no new service, no cross-service calls.
- Local data: 95 archive articles (~620 KB HTML), 7 guide articles. Prod is a few MB → an in-process index is enough.

## 3. Design
- `consultant_search.py`: HTML → text → ~700-char passages; RU tokenizer (stop words, suffix stripping, 7-char prefix); BM25 over articles (title ×3 + title bonus); top ≤4 within 35 % of the best; best passages per article; total ≤7000 chars. Index cached, rebuilt when count/max(updated_at) of either table changes. Read-only.
- `consultant.py`: routes + prompt + limit. Same model/key/dispatch as residents, cost added to the shared `npc_ai_spend` (fuse covers both) and to the row. max_tokens 700 (+1500 OpenRouter reasoning headroom), 40 s timeout, semaphore 3.
- Limit: `consultant_usage(user_id, day)`; slot reserved by one conditional `UPDATE … WHERE used < limit` before the call; released on any failure. Kyiv day via zoneinfo.
- Nothing relevant found → honest answer without a model call, not counted.
- Admin: `/admin/consultant` (read `npcs:read`, write strict admin) — no new permission needed (same rule as `/admin/npc-ai`).
- Migration `095_consultant`: `consultant_settings` (seeded 1/on/3), `consultant_usage`, `consultant_questions`.

## 4. Tasks
- [x] Backend: models, migration 095, `consultant_search.py`, `consultant.py`, router include in `main.py`.
- [x] Frontend: `api/consultant.ts`, `/consultant` page (`ConsultantPage`, `ConsultantAnswerCard`), `/admin/consultant` page + admin tile, home bento tile (SOON strip hidden while empty).
- [x] QA: `tests/test_consultant.py` (34 tests).
- [x] Docs: `docs/services/locations-service.md` section «Консультант».

## 5. Verification
- pytest `test_consultant.py`: 34 passed; related suites (npc_ai admin/pipeline, archive, rules, endpoint/admin/internal auth): 313 passed.
- py_compile OK; `npx tsc --noEmit` OK; `npm run build` OK.
- Live (localhost): real answer came back (local model is `claude-haiku-5-5` via the Anthropic key, so the OpenRouter 401 did not apply), source chip «Технобук → Снаряжение и его улучшение», counter, loading state, admin toggle → «Консультант отдыхает» → back on; home tile in the bento, SOON strip hidden; no console errors. Failure path (401/timeout → slot kept, RU 502) covered by tests.

## 6. Logging
[LOG] 2026-12-24 — PM: задача создана, запущен full-stack агент.
[LOG] 2026-12-24 — Full-stack: бэкенд в locations-service (поиск по статьям, лимит по Киеву, миграция 095, эндпоинты, админка), страница /consultant, плитка на главной.
[LOG] 2026-12-24 — Full-stack: 34 теста консультанта + 313 смежных зелёные; tsc и build прошли; живая проверка на localhost пройдена.
[LOG] 2026-12-24 — Full-stack: по указанию владельца Эйдонэя не упоминается в общих текстах (одна из граней мира).
[LOG] 2026-12-24 — PM: ревью пройдено (PASS), задача закрыта и закоммичена.
