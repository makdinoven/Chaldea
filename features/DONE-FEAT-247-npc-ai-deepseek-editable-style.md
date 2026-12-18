# FEAT-247: ИИ-жители — DeepSeek через OpenRouter и стиль, редактируемый в админке

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-18 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |
| **Builds on** | DONE-FEAT-246 (ИИ-ответы НПС) |

---

## 1. Feature Brief (PM, на русском)

Владелец сравнил модели на реальных постах (Шрам ↔ Саймон, бар «Три Галки»): DeepSeek V4.1 Flash пишет просто и живо, почти как Sonnet, по цене Haiku. Решения владельца:

1. Добавить DeepSeek V4.1 Flash (через OpenRouter) как третью модель в выборе на странице «ИИ-жители». Haiku и Sonnet остаются — переключение одним выбором.
2. Траты DeepSeek идут в тот же месячный лимит (стоимость берём из ответа OpenRouter).
3. Ключ на прод — GitHub-секрет `OPENROUTER_API_KEY`, деплой сам пишет его в `.env` на сервере (как `ANTHROPIC_API_KEY`).
4. Владелец хочет сам «помучиться с настройками»: **правила стиля** и **эталонные ответы жителей** редактируются в админке, без деплоя; у каждого поля «Вернуть по умолчанию».
5. Посты игроков уйдут через OpenRouter к DeepSeek — владелец принял это. Провайдеров, которые обучаются на данных, отключаем.

---

## 3. Architecture (PM, English)

### 3.1 Provider dispatch
- Model ids: `claude-haiku-5-5`, `claude-sonnet-5-5` (Anthropic SDK, unchanged) and `deepseek/deepseek-v4.1-flash` (OpenRouter). Rule: an id containing `/` is an OpenRouter model. Keep the allowed list in one constant (admin select is built from it).
- `npc_ai._create(model, max_tokens, system_blocks, messages)` dispatches. OpenRouter path: `httpx.AsyncClient` POST `https://openrouter.ai/api/v1/chat/completions`, Bearer `OPENROUTER_API_KEY`, body: `model`, `messages` = one `system` message (system blocks joined with blank lines) + the conversation (assistant/user turns of the retry kept), `max_tokens` (reasoning tokens count against it: use a separate larger cap, e.g. 3000), `reasoning: {"effort": "low", "exclude": true}`, `usage: {"include": true}`, `provider: {"data_collection": "deny"}`. Same deadline as now (`NPC_AI_CALL_DEADLINE_S`). No user/character identifiers in headers or body beyond the prompt itself.
- Normalise the response to what the pipeline already consumes: text, `stop_reason` (`stop`→`end_turn`, `length`→`max_tokens`, `content_filter`→`refusal`), usage (input/output tokens; cache fields 0) and an exact `cost_usd` from `usage.cost` when present (fallback: price table in `npc_ai_prompts.PRICES`, add the DeepSeek row). `_account` must use the provided cost when there is one. Memory rewrite goes through the same dispatch.
- HTTP errors / timeouts / bad JSON → the existing failure path (row `failed`, reason short, never re-raised, nothing posted). Never log the key or the response body with player text.
- `npc_ai_state.api_key_configured()` becomes per-model: Anthropic key for `claude-*`, OpenRouter key for `/` models; `AiStatus.available` uses the key of the selected model. Admin settings GET exposes which keys are configured.

### 3.2 Editable style
- Migration `085_npc_ai_custom_style` (≤32 chars id): `npc_ai_settings` + `style_text TEXT NULL`, `reply_examples TEXT NULL`. NULL = default.
- Defaults: `style_text` default = the current style rules (the `STYLE_TEMPLATE` rules part, without the player-fragment examples); examples default = none, and then the player fragments (`npc_ai_style_examples.STYLE_EXAMPLES`) are used as today. When `reply_examples` is set, it is shown to the model as «Эталонные ответы жителей — пиши так же» (it replaces the player fragments).
- The system prompt (`build_system`) gets the effective style from settings (read per reply — it is already loaded for eligibility). RULES stay in code (not editable: they carry the safety/mechanics rules).
- Admin `GET/PUT /locations/admin/npc-ai/settings`: GET adds `style_text` (effective), `style_is_default`, `reply_examples` (effective or empty), `examples_is_default`, `default_style_text`, `models` (allowed list), `keys: {anthropic: bool, openrouter: bool}`. PUT accepts `style_text` / `reply_examples` (string, stripped; max 6000 / 12000 chars; `<`/`>` replaced like `neutralize`) and `reset_style` / `reset_examples` booleans (set NULL). Admin only (as today). Model must be in the allowed list.

### 3.3 Deploy wiring
- `config.py` `OPENROUTER_API_KEY`; `docker-compose.yml` and `docker-compose.prod.yml` env for locations-service; `.env.example` empty line with comment.
- CI deploy step «Sync the Anthropic API key» generalised to sync both `ANTHROPIC_API_KEY` and `OPENROUTER_API_KEY` from secrets (each skipped when its secret is empty; key only via SSH stdin; same rewrite of `~/rpgroll/.env`).

### 3.4 Frontend (`Admin/NpcAiAdminPage`)
- Model select gets «DeepSeek V4.1 Flash» (labels: Haiku 5.5 — дёшево; Sonnet 5.5 — лучше, дороже; DeepSeek V4.1 Flash — дёшево, через OpenRouter). Warn in the UI when the selected model's key is not configured.
- Section «Стиль ответов»: textarea «Правила стиля» and textarea «Эталонные ответы жителей» (placeholder explains: несколько ответов, каждый — короткая сцена с репликами через «—»; разделяйте пустой строкой), char counters, «Сохранить», «Вернуть по умолчанию» per field (confirm via existing modal pattern, not `window.confirm`). Tailwind, design system, 360px, no React.FC, every API error shown in Russian.

### 3.5 Tests (QA)
- Dispatch: claude ids → Anthropic client; `/` ids → OpenRouter (mock httpx); request body has the system message, `data_collection: deny`, no identifiers; stop-reason mapping; cost from `usage.cost` goes to spend; HTTP 4xx/5xx/timeout → failed row, nothing posted; retry turn shape.
- Keys: availability per selected model.
- Style: default vs custom style/examples in the built system prompt; reset → NULL → defaults; limits and `<>` handling; admin auth (401/403), unknown model 422.
- Migration single head 085 (re-pin head-pinned tests if any).

---

## 4. Tasks

| # | Task | Agent | Status |
|---|------|-------|--------|
| 1 | Backend 3.1–3.3 | Backend | DONE |
| 2 | Frontend 3.4 | Frontend | DONE |
| 3 | Tests 3.5 | QA | DONE |
| 4 | Review + live check | Reviewer | DONE |

---

## 5. Review (Reviewer, English)

**Verdict: PASS** (2026-12-18). No defects requiring changes; nothing edited by the reviewer.

Checked:
- **Dispatch** (`npc_ai._create`): `/` ids → `_openrouter_create`, others → Anthropic SDK; both under the same `asyncio.wait_for` deadline. Response normalised to the SDK shape (`content`/`stop_reason`/`usage`), `stop→end_turn`, `length→max_tokens`, `content_filter→refusal`, `finish_reason=error` → fail. Cache fields 0; `usage.cost` → `quantize_cost` (negative/NaN/bool/garbage → None → price-table fallback); `_account` uses the reported Decimal when present. Retry keeps the assistant + user turns (plain-string content → valid chat messages). Memory rewrite goes through the same dispatch. HTTP ≥400 / transport errors / timeout / bad JSON / `error` object → `_Fail` with a short reason (status code or exception class only, never the body or key) → row failed, nothing posted.
- **Keys**: `api_key_configured(model)` per provider; `AiStatus` uses the selected model's key; the cheap `feature_available` pre-check passes with any key and then reads the status. Admin GET returns only booleans for keys.
- **Privacy**: body is exactly `model, messages, max_tokens, reasoning, usage, provider` with `provider.data_collection = "deny"`; headers only Authorization + Content-Type; no `user` field. Asserted in tests.
- **Style**: migration `085_npc_ai_custom_style` (23 chars), down_revision 084, idempotent up/down, single head confirmed in container. Defaults byte-identical: verified `build_style() == STYLE == old STYLE` against HEAD's module. Limits 6000/12000 (schema `constr`, strip), `<>` → `‹›` (same length), empty or equal-to-default → NULL, `reset_*` → NULL. PUT stays `get_strict_admin_user`; unknown model → 422.
- **Validator**: feminine forms added; spot-checked no false positives on «гость», «гостям», «гостей», «гостиница», «гостить», «странный», «странник», «странице», «скиталец», «приятели»; positives on «гостья/гостью/странница/скиталица/приятельница». Note: it also rejects third-person mentions of a female guest — same accepted trade-off as «девушка»; the reply is retried once.
- **CI**: one step syncs both keys via `sync_key`; empty secret → skip; value only on SSH stdin; `$name` is a static literal; nothing but the name is echoed. Shell snippet passes `bash -n`; YAML structure unchanged (indentation consistent; no PyYAML available locally to parse).
- **Frontend**: TS, no `React.FC`, Tailwind + design-system classes (`gray-bg`, `gold-text`, `btn-blue`, `site-link`, `textarea-bordered`, `rounded-card`), reset via existing `ConfirmDialog`, errors via toast with Russian fallback, hooks before the early return, key warning follows the selected (unsaved) model.

Automated checks:
- pytest (10 listed files, `--asyncio-mode=auto`): **707 passed**.
- `py_compile` on all changed Python files: OK. `alembic heads`: `085_npc_ai_custom_style (head)` (single).
- Frontend container: `npx tsc --noEmit` — no errors; `npm run build` — OK.

Live check (localhost, Chrome, own tab, closed afterwards):
- /admin/npc-ai: model select shows three labelled models; selected `claude-haiku-5-5`; no key warning.
- «Стиль ответов» renders the default rules (1345 chars), examples empty; badges «По умолчанию».
- Saved custom examples containing `<b>` → stored as `‹b›`, badge «Изменено»; reset via ConfirmDialog → empty / «По умолчанию». Same save + reset cycle for the style rules. Final state: haiku, both default. No AI calls triggered.
- Zero console errors. At 360px (iframe probe): document width 345px, no element overflowing the viewport.

---

## 6. Logging (на русском)

[LOG] 2026-12-18 — PM: владелец выбрал DeepSeek V4.1 Flash после сравнения на постах Шрама; стиль и эталонные ответы — редактируемые в админке. Файл фичи создан.
[LOG] 2026-12-18 14:10 — Agent: бэкенд — диспетчер моделей (claude-* → Anthropic SDK, id со «/» → OpenRouter через httpx, data_collection deny, reasoning low/exclude, точная стоимость из usage.cost), ключ на выбранную модель, миграция 085 (style_text / reply_examples), админ GET/PUT настроек со стилем и сбросом.
[LOG] 2026-12-18 14:40 — Agent: деплой — OPENROUTER_API_KEY в config, обоих compose, .env.example; шаг CI теперь синхронизирует оба ключа (каждый пропускается без секрета).
[LOG] 2026-12-18 15:10 — Agent: фронтенд — подписи моделей, предупреждение о ключе выбранной модели, раздел «Стиль ответов» (NpcAiStyleSection: два поля, счётчики, «Вернуть по умолчанию» через ConfirmDialog).
[LOG] 2026-12-18 15:40 — Agent: тесты — OpenRouter (тело запроса, маппинг stop, стоимость, ошибки HTTP/таймаут/плохой JSON, форма ретрая), ключи по модели, редактируемый стиль, миграция 085; тесты, привязанные к голове, перепривязаны на 085. 706 тестов зелёные (asyncio-mode=auto), tsc и build проходят, alembic upgrade/downgrade/upgrade ок.
[LOG] 2026-12-18 16:00 — Agent: живая проверка на локалке — Петя (id 33) ответил через DeepSeek: status done, $0.001623 за ответ+память; модель возвращена на claude-haiku-5-5. Замечание: в ответе «оглядывает гостью» — валидатор не ловит родовые формы вроде «гостью».
[LOG] 2026-12-18 16:40 — Reviewer: ревью PASS — 707 тестов зелёные, py_compile, одна голова 085, tsc и build ок; живая проверка админки (три модели, стиль по умолчанию, сохранение и сброс, 360px, ноль ошибок в консоли); настройки оставлены как были (Haiku, стиль по умолчанию).

---

## 7. Completion Summary (на русском)

На проде с 18.12 (6bd8edf + 997cdb5). В «ИИ-жителях» три модели: Haiku, Sonnet, DeepSeek V4.1 Flash (через OpenRouter, без провайдеров, обучающихся на данных; точная стоимость идёт в общий месячный лимит). Правила стиля и эталонные ответы жителей редактируются в админке, у каждого поля «Вернуть по умолчанию». Деплой синхронизирует оба ключа (ANTHROPIC_API_KEY, OPENROUTER_API_KEY) из GitHub-секретов. Проверка ответа ловит женские формы обращения («гостью», «странница»…). Первый CI упал на пропущенном тесте головы миграций (test_quest_shadow) — поправлено вторым коммитом.
