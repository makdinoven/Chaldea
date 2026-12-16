# FEAT-238: Гейт «Навык» — применение навыков в РП-постах

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-16 |
| **Author** | PM (Orchestrator) |
| **Priority** | MEDIUM |
| **Depends on** | FEAT-237 stage 3 (оба трогают композер постов — делать после) |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Игрок может отметить в посте применение своих боевых навыков. Это чисто РП-отметка: для отыгрыша с ГМ-ом или РП-боя постами между игроками. На мир и других персонажей навык не действует.

### Бизнес-правила (решения владельца, 2026-12-16)
- Новый тип гейта «Навык», стоимость **300 символов** за каждый применённый навык (складывается с остальными гейтами и фишками заданий).
- В одном посте можно применить **несколько разных навыков**; каждый навык — не больше одного раза за пост.
- Только навыки, которые есть у персонажа (купленные), с учётом уровня/перков (финальные статы через resolver skills-service).
- **Механической цели нет.** В гейте цель не выбирается и навык ни на кого не действует (ни на игроков, ни на мобов/НПС). Куда направлен навык (в себя, в окружение, во врага) — описывает текст поста; ГМ или другие игроки реагируют на это в отыгрыше.
- **Ресурсы списываются** как в бою: мана и энергия (финальные cost_mana / cost_energy). Не хватает ресурса — пост с этим навыком не публикуется (понятная ошибка). Ресурсы потом восстанавливаются обычным восстановлением в покое.
- **Перезарядка считается в постах персонажа:** навык с перезарядкой N ходов недоступен в N следующих постах персонажа (любые локации), доступен с N+1-го. Перезарядка 0 — можно в каждом посте.
- На посте показывается карточка навыка: иконка, название, уровень (и, возможно, перки).
- Недоступные навыки (перезарядка / нет ресурса) видны в выборе выключенными с подсказкой («ещё 2 поста», «не хватает маны»).

### Режим «по цели» (добавлено владельцем 2026-12-16)
- Для навыков с «мирным» эффектом: лечение HP, восстановление маны/энергии/выносливости.
- Цель: сам персонаж или персонаж на этой же локации (не в бою). Согласие цели не нужно.
- Эффект срабатывает при публикации поста; сила — по боевой формуле (уровень, перки, статы), **без ослабления вне боя**; не выше максимума, мёртвых не лечит.
- Цель не может быть персонажем того же аккаунта (FEAT-239).
- Урон по цели через этот гейт нельзя — только через гейт нападения. Баффы «до следующего боя» — позже.

### Вне рамок (решено не делать сейчас)
- Урон по цели, баффы до следующего боя, «первый удар» навыком при нападении, задания «примени навык».

### Связанные планы
- Отдельная статья Технобука «Написание постов» со всем функционалом гейтов — после выкатки FEAT-237 этап 3 и FEAT-238.
- После этого — расширение поля ввода поста (форматирование, цвета и т.п.), отдельной фичей.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Verified 2026-12-16 against `main` + the uncommitted FEAT-237 stage-3 working tree.

### Affected Services
| Service | Type of Changes | Files |
|---|---|---|
| locations-service | skills in post create / move_and_post, options endpoint, post counter, skill-use rows, feed `skill_marks`, account helper, house posts counter | `app/main.py`, `app/crud.py`, `app/schemas.py`, `app/models.py`, NEW `app/post_skills.py`, NEW `app/account_links.py`, `app/houses.py`, `app/alembic/versions/080_post_skill_uses.py` |
| skills-service | NEW internal bulk resolver of a character's owned skills | `app/main.py`, `app/crud.py` (reuse `resolve_character_skill`), `app/schemas.py` |
| character-attributes-service | NEW internal atomic «spend + restore» endpoint | `app/main.py`, `app/crud.py` (or `regen.py` neighbour), `app/schemas.py` |
| frontend | «Навыки» section in `PostActionsPicker`, target picker, budget, skill card on `PostCard`, locked chips in edit modal | `PostActionsPicker/PostActionsPicker.tsx`, NEW `PostActionsPicker/skillChips.ts`, `PostCreateForm.tsx`, `PostEditModal.tsx`, `PostCard.tsx`, `LocationPage.tsx`, `gateConstants.ts`, `LocationPage/types.ts` |

### Existing patterns / facts
- **Gates** (`locations crud.py`): `GATED_POST_TYPES`, `GATE_SYMBOL_COST`, `normalize_gates` (drops unknown types), `required_symbols_for_post(gate_list, quest_min_chars)` = `max(300, Σgates + quest_min_chars)`, `create_action_gates` → `action_gates` rows that **unlock a later action** (checked/consumed by other services). A skill unlocks nothing later and needs a second dimension (target character) → it does NOT fit `action_gates` (see 3.1).
- **Post paths** (`main.py`): `create_new_post` (l.1282) and `move_and_post` (l.1665, the one the UI uses). Order today: ownership → locks → length → `normalize_gates` → `_select_post_quests` → `_validate_intent_post(char_count, gates, quest_min_chars)` → `validate_caravan_targets` → `validate_character_gate_targets` (stage 3) → `crud.create_post` (**commits by itself**) → gates → `record_post_quest_objectives` → background XP / quest events. `move_and_post` spends stamina via `consume_stamina` **after** the post (non-atomic, existing).
- `crud.create_post` is also called by auto-posts: gathering start (`crud.py` ~l.14669), `quick_move` (main l.2103), NPC posts `posts/as-npc` (l.2242). These are not "written posts".
- Posts are **hard-deleted** (`review_deletion_request`, `review_report` → `delete(Post)`), so counting rows in `posts` is not a stable post counter.
- **Per-character post counter:** only `character_cumulative_stats.total_posts` (character-attributes-service), incremented by a fire-and-forget background HTTP call, includes house posts, never decremented, not transactional with the post → **unusable** as a cooldown anchor. New counter needed in locations-service.
- **Feed fill pattern:** `quest_marks_for_posts` batch (crud l.11191) used in `get_posts_by_location` (l.2270) and the client feed (l.2907); `_with_quest_marks` for the just-created post response.
- **Stage-1b char share:** `post_char_counter_share(char_count, gates, selected)` subtracts Σgates + rp minimums + 300×post-counter chips; skills must be subtracted too.
- **Skills resolver** (skills-service): `GET /skills/{id}/resolved?character_id=` (JWT owner/admin or `X-Internal-Token`), `crud.resolve_character_skill` → `{level, selected_perk_ids, skill_type, cost_energy, cost_mana, cooldown, effects[], damage_entries[]}`; 409 when the character does not own the skill. No bulk resolver for a character; `GET /skills/characters/{id}/skills` lists owned skills (summary only). Resolved values do not scale with `level` beyond perks — battle uses them as-is.
- **Battle semantics to mirror** (battle-service):
  - Costs: `_pay_skill_costs` sums `cost_energy` / `cost_mana` over the action's skills, 400 `«Недостаточно {маны|энергии}: нужно X, есть Y»`. Battle additionally applies subclass passives (Caster −10 % mana `passives.mana_cost`, Necromancer blood price).
  - Cooldown: `set_cooldown(state, pid, skill_id, cd)` after use, `decrement_cooldowns` each turn → unavailable for `cd` next turns.
  - Resource effects (`buffs.py`): a row is a resource row when its normalised attribute (`attribute_key` canonicalised, or derived from `effect_name`) ∈ `RESOURCE_ATTRS = (hp, mana, energy, stamina)`. Flat `magnitude` per dose, first dose instantly, then one dose per caster turn, `duration` doses total; `_change_resource` clamps to `0..max`. Rows on `self` / `ally` / `all_allies` are **not** chance-rolled (only enemy rows are). `self` rows → caster; `ally` rows → chosen living teammate (self allowed); `all_allies` → every living teammate. A target with `hp <= 0` is never an ally target; HoT ticks skip `hp <= 0`.
  - Admin editor (`skillConstants.ts STAT_MODIFIERS`) offers `hp`, `mana`, `energy` (no `stamina`, but the engine supports it).
- **character-attributes-service:** `regen.lock_attributes` (SELECT FOR UPDATE), `regen.settle_regen(db, attr)` (lazy regen + satiety expiry → `reconcile_perks_after_expiry` after commit). Existing internal endpoints: `/{id}/recover` (adds, clamps, heals even at 0 HP — not suitable for heals), `/{id}/consume_stamina` (lock+settle+check+spend), `/internal/storm-damage`, `/internal/{id}/satiety` (multi-resource in one tx). No mana/energy spend endpoint → new endpoint required.
- **Activity locks** (`locations activity_lock.py`): `unconscious`, `dungeon`, `jail`, `asleep`, `reading`, … ; `check_not_in_battle` SQL helper (main l.448).
- **Account:** `characters.user_id`; `verify_character_ownership` (main l.269). No shared «same account» helper anywhere yet (FEAT-239 will need it in locations, inventory, battle, party).
- **Nginx:** `/skills/internal/`, `/attributes/internal/`, `/locations/internal/` already blocked externally → no nginx change.
- `settings.SKILLS_SERVICE_URL` and `ATTRIBUTES_SERVICE_URL` already exist in locations-service config → no compose change.
- Locations Alembic head after FEAT-237 = `079_post_quest_objectives` (stage 3 adds no migration).

### Overlap with FEAT-237 stage 3 (in progress — rebase on it)
Same files, different hunks: locations `main.py` (both post paths — stage 3 inserts `validate_character_gate_targets` right where the skill planning goes), `crud.py` (gate constants block, `edit_post`), `schemas.py` (`PostCreate`, `MovementPostRequest`, `PostResponse`); frontend `gateConstants.ts`, `LocationPage.tsx`, `PostCard.tsx`, `PostActionsPicker.tsx`, `PostCreateForm.tsx`, `PostEditModal.tsx`. **FEAT-238 must start only after stage 3 is committed** (as the brief says) — no parallel edits.

### Risks
- **Cross-service non-atomicity:** resources live in character-attributes-service, the post in locations-service. Mitigation: spend is the last fallible step before the post insert, post + counter + use rows in ONE commit, compensating refund if that commit fails (3.6).
- **Concurrency:** two posts of one character in parallel could both pass the cooldown check → per-character row lock on `character_post_counters` held across the cast call (3.4).
- **Heal economy:** a skill heals other players out of combat with no turn limit except the post-based cooldown and mana; cooldown 0 heals each post. Accepted by owner (RP-gated, 300 chars per skill).
- Stage-1b `write_chars` share changes slightly (skills' 300 are reserved) — consistent with gates.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Where the «Навык» gate lives
- Not an `action_gates` type. A new **post field** `skill_uses` handled by a new module `locations-service/app/post_skills.py`, priced into the same budget as gates and quest chips. In the UI it is one more section («Навыки») of `PostActionsPicker`, labelled like a gate. Reasons: it unlocks nothing later (no consumer), needs (skill, optional target) pairs, must stay out of `normalize_gates`/`create_action_gates`/edit-moderation paths, and its state (cooldown) is per character, not per location.
- Constants (`post_skills.py`): `SKILL_GATE_SYMBOL_COST = 300`, `POST_SKILLS_MAX = 10` (each skill once → ≤ 3000 chars), `PEACEFUL_RESOURCES = ("hp","mana","energy","stamina")`, `PEACEFUL_SIDES_SELF = {"self"}`, `PEACEFUL_SIDES_TARGET = {"ally","all_allies"}`.
- Budget: `_validate_intent_post(char_count, gate_list, quest_min_chars, skill_count=0)` → `required_symbols_for_post(gate_list, quest_min_chars + SKILL_GATE_SYMBOL_COST * skill_count)`; wording unchanged («Для выбранных действий[ и заданий] нужно минимум N символов (сейчас: M)» — skills are «действия»). Stage-1b `post_char_counter_share` / `post_quest_events` gain `reserved_chars: int = 0` (= 300 × skills) subtracted from the free characters.

### 3.2 DB (locations-service, migration `080_post_skill_uses`, revision id = file stem, 19 chars)
```sql
CREATE TABLE character_post_counters (
  character_id INT NOT NULL PRIMARY KEY,
  post_seq     INT NOT NULL DEFAULT 0,          -- monotonic: +1 per WRITTEN post, never decremented
  updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);
CREATE TABLE post_skill_uses (
  id                  BIGINT AUTO_INCREMENT PRIMARY KEY,
  post_id             INT NOT NULL,            -- posts.id; no FK (posts are hard-deleted; rows stay for cooldown/audit)
  character_id        INT NOT NULL,
  skill_id            INT NOT NULL,
  post_seq            INT NOT NULL,            -- the author's counter value OF THIS post
  cooldown            INT NOT NULL DEFAULT 0,  -- resolved cooldown at use time
  skill_name          VARCHAR(255) NOT NULL,   -- snapshot for the card (public feed needs no skills-service call)
  skill_image         VARCHAR(512) NULL,
  skill_level         INT NOT NULL DEFAULT 0,
  perk_names          JSON NULL,               -- ["Перк 1", ...] snapshot
  cost_mana           INT NOT NULL DEFAULT 0,
  cost_energy         INT NOT NULL DEFAULT 0,
  target_character_id INT NULL,                -- NULL = untargeted (pure RP mark)
  target_name         VARCHAR(255) NULL,       -- snapshot
  applied             JSON NULL,               -- [{"character_id":1,"resource":"hp","amount":37}, ...] REAL applied amounts
  created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_psu_post_skill (post_id, skill_id),
  KEY ix_psu_char_skill_seq (character_id, skill_id, post_seq)
);
```
- Column types: match `posts.id` (Integer), `characters.id` (Integer), `skills.id` — Backend Dev verifies before writing (same rule as 079). Length of `skill_name`/`skill_image` = the `skills` columns.
- Idempotent (inspect → create if missing), downgrade drops both tables. No FKs, no ENUMs, no ALTER of existing tables → prod-safe. No backfill: the counter starts at 0 for everyone; cooldown is relative.
- ORM models `CharacterPostCounter`, `PostSkillUse` in `models.py`.

### 3.3 Post counter («посты персонажа»)
- `post_seq` is bumped **in the same commit as the post** for written posts only: `create_new_post`, `move_and_post`, and house posts (`houses.create_post`; «любые локации» — default D3). Auto-posts (gathering start, `quick_move`, `posts/as-npc`) do NOT bump. Implementation: `crud.create_post(session, post_data, *, count_as_written=False, skill_rows=None)` — `session.add(post)`, `flush()` (id), if `count_as_written`: `INSERT INTO character_post_counters (character_id, post_seq) VALUES (:c, 1) ON DUPLICATE KEY UPDATE post_seq = post_seq + 1` then read the new value, attach `post_id`/`post_seq` to `skill_rows` and add them, **one commit**. Default kwargs keep every other caller unchanged. Houses: a small `post_skills.bump_post_counter(session, character_id)` in the house-post transaction (no skills in houses).
- **Cooldown rule:** last use row per (character, skill) = max `post_seq`. Remaining posts `r = max(0, last.post_seq + last.cooldown − current_seq)`. The skill is usable in the next post iff `r == 0`. (Used in post #10 with cd 2 → posts 11, 12 unavailable — «ещё 2 поста», «ещё 1 пост» — usable in post 13.) Cooldown 0 → always usable. The cooldown stored at use time counts (later perk changes do not shorten a running cooldown).
- Delete / edit: counter never decremented, `post_skill_uses` rows kept → deleting the post neither refunds resources nor resets the cooldown nor reverts heals (default D5). Skills are chosen only at publication: `PostEditRequest` gets no skill field; the edit modal shows them as locked chips.

### 3.4 Request contract (both `POST /locations/posts/` and `POST /locations/{dest}/move_and_post`)
```json
{ "skill_uses": [ { "skill_id": 12, "target_character_id": null }, { "skill_id": 31, "target_character_id": 761 } ] }
```
`skill_uses: conlist(PostSkillUseIn, max_items=POST_SKILLS_MAX) = []`, `PostSkillUseIn {skill_id: conint(gt=0), target_character_id: Optional[conint(gt=0)] = None}`. Old clients omit it → `[]` → unchanged behaviour (counter still bumps).

**Order of operations** (inserted after the stage-3 `validate_character_gate_targets` call, before `crud.create_post`; for `move_and_post` the location is the **destination**):
1. Shape: duplicate `skill_id` → 400 «Навык можно применить в посте только один раз».
2. Budget: `_validate_intent_post(..., skill_count=len(skill_uses))` (already-existing step, extended).
3. **Plan** (`post_skills.plan_skill_uses(session, character_id, location_id, skill_uses, author_user_id)`), no side effects:
   - one internal call `GET {SKILLS}/skills/internal/characters/{cid}/resolved-skills` (3.7); a skill not in the list → 400 «У персонажа нет этого навыка» (no name — the id may be any skill); skills-service down → 503 «Не удалось проверить навыки, попробуйте ещё раз».
   - cooldown via `post_skills.cooldowns(session, cid)` (unlocked read) → 400 «Навык «{name}» перезаряжается: ещё {r} {пост|поста|постов}».
   - target (only if `target_character_id` set):
     - skill must have peaceful rows (3.5) → else 400 «Навык «{name}» нельзя направить на цель — у него нет лечения или восстановления»;
     - target ≠ caster requires ≥1 `ally`/`all_allies` peaceful row → else 400 «Навык «{name}» действует только на самого персонажа»;
     - target ≠ caster: `characters` row exists, `is_npc = 0`, `current_location_id = location_id` → else 400 «Цель не находится на этой локации»; `account_links.characters_share_account(session, caster, target)` → 403 «Нельзя со своим персонажем»; in battle (same SQL as `check_not_in_battle`) → 400 «Цель сейчас в бою»; activity lock `unconscious` or `character_attributes.current_health <= 0` → 400 «Цель без сознания — навык на неё не подействует».
   - totals: `cost_mana = Σ resolved.cost_mana`, `cost_energy = Σ resolved.cost_energy` (default D1: resolver values, no subclass passives); restores list per (character, resource) summed over all skills (3.5).
4. If the plan is non-empty: `post_seq = await post_skills.lock_post_counter(session, cid)` (`INSERT IGNORE` row + `SELECT post_seq … FOR UPDATE`), re-check cooldowns against the locked value (race guard), then **cast**: `POST {ATTRS}/attributes/internal/skill-cast` (3.6), timeout 5 s.
   - 400/409 from the cast → `session.rollback()` (releases the lock), re-raise the same status + detail (Russian). Any other failure → rollback, 503 «Не удалось применить навык, попробуйте ещё раз». **No post is created.**
5. `crud.create_post(session, post_in, count_as_written=True, skill_rows=plan_rows_with_cast_result)` — post + counter + `post_skill_uses` in one commit (the counter row lock from step 4 is released by this commit). If this commit raises and a cast happened → rollback, compensating `POST {ATTRS}/attributes/{cid}/recover {"mana_recovery": spent_mana, "energy_recovery": spent_energy}` (existing internal endpoint; heals on targets are not reverted — logged as error), then 500 «Не удалось опубликовать пост».
6. Rest unchanged (gates, quest rows, XP, quest events with `reserved_chars = 300 × skills`, stamina for move). Response gets `skill_marks` of the just-created post (`_with_skill_marks`, like `_with_quest_marks`).
Without `skill_uses`: steps 3–4 skipped; step 5 just bumps the counter (no lock, atomic increment).

### 3.5 Peaceful effects & heal amount (`post_skills.peaceful_rows(effects)`)
- A resolved effect row is peaceful when its normalised attribute is in `PEACEFUL_RESOURCES` (same normalisation as `battle buffs._normalize_effect`: `attribute_key` with aliases, else `effect_name` lower-cased with `_`), `magnitude > 0`, `target_side ∈ {self, ally, all_allies}`. Negative resource rows, enemy rows, buffs, damage entries are ignored (pure RP).
- Application, mirroring battle: `self` rows → the caster; `ally`/`all_allies` rows → the chosen target (self allowed; `all_allies` hits only the one chosen target — no groups in a post, default D4). Only applied when a target is chosen; an untargeted use applies nothing (owner: «механической цели нет»).
- Amount per row = `magnitude × max(1, duration)` (all battle doses at once, no off-combat reduction — default D2), rounded half-up to int; summed per (character, resource) across all skills of the post; capped at max by character-attributes-service. `hp` ↔ `current_health/max_health`.
- Chance is not rolled (battle never rolls self/ally rows).

### 3.6 character-attributes-service — `POST /attributes/internal/skill-cast` (NEW)
- Auth: `Depends(verify_internal_token)` (`X-Internal-Token`), path under `/attributes/internal/` (Nginx 403 outside). Caller: locations-service only.
- Request `SkillCastRequest`:
  ```json
  { "caster_id": 761, "cost_mana": 30, "cost_energy": 10,
    "restores": [ { "character_id": 770, "resource": "hp", "amount": 45 },
                  { "character_id": 761, "resource": "mana", "amount": 15 } ] }
  ```
  `caster_id: conint(gt=0)`, costs `conint(ge=0, le=100000)`, `restores: conlist(SkillCastRestore, max_items=40)`, `resource` ∈ `hp|mana|energy|stamina` (validator), `amount: conint(gt=0, le=1000000)`.
- Logic (`crud.apply_skill_cast`, sync, one transaction): lock all involved rows via `regen.lock_attributes` in **ascending character_id order** (deadlock-safe) → `settle_regen` each → caster missing → 404 «Атрибуты персонажа не найдены»; `current_mana < cost_mana` → 400 «Не хватает маны: нужно X, есть Y»; same for energy «Не хватает энергии…»; any restore target missing → 404; any restore target with `current_health <= 0` → 409 «Цель без сознания — навык на неё не подействует». On any error: commit the settle results only (same pattern as `consume_stamina`), then raise. Otherwise: spend costs, then apply restores clamped `min(max, current + amount)` (caster's own mana restore applies AFTER the spend), commit; `reconcile_perks_after_expiry` for characters whose satiety expired.
- Response 200 `SkillCastResponse`:
  ```json
  { "caster": {"mana_before": 80, "mana_after": 50, "energy_before": 40, "energy_after": 30},
    "applied": [ {"character_id": 770, "resource": "hp", "requested": 45, "applied": 20} ] }
  ```
- Not idempotent by key (one call per request; a compensating refund via `/recover` exists). Logged at INFO without personal data.

### 3.7 skills-service — `GET /skills/internal/characters/{character_id}/resolved-skills` (NEW)
- Auth: `Depends(verify_internal_token)`; registered BEFORE `/{skill_id}` routes (like `/internal/characters/{id}/subclass`). Path under `/skills/internal/` (Nginx 403 outside).
- Response `List[OwnedResolvedSkill]`: `{skill_id, name, skill_image, skill_type, level, selected_perk_ids, perk_names: [str], cost_mana, cost_energy, cooldown, effects: [EffectEntryRead]}` for every `character_skills` row of the character (empty list for none / unknown character). Built from `resolve_character_skill` per owned skill (same numbers as battle) + perk names from `get_skill_with_perks`. Ordered by skill name.

### 3.8 locations-service — `GET /locations/{location_id}/post-skill-options?character_id=` (NEW)
- Auth: `get_optional_user` + `visibility.require_private_access(session, character_id, current_user)` (owner/admin), same as `post-quest-options`.
- Server: settle regen (`POST {ATTRS}/attributes/internal/settle-regen`) then `GET {ATTRS}/attributes/internal/{cid}` for current mana/energy; resolved skills (3.7); cooldowns; candidate targets = player characters on `location_id` (incl. self) with flags.
- Response:
  ```json
  {
    "current_mana": 50, "current_energy": 30,
    "skills": [{
      "skill_id": 31, "name": "Исцеляющий свет", "skill_image": "https://…", "skill_type": "support",
      "level": 2, "perk_names": ["Тёплый свет"], "cost_mana": 30, "cost_energy": 0, "cooldown": 2,
      "cooldown_remaining": 0,                 // posts
      "unavailable_reason": null,              // «ещё 2 поста» | «не хватает маны» | «не хватает энергии»
      "targeting": "any",                      // "none" | "self" | "any"
      "peaceful": {"self": [{"resource":"mana","amount":10}], "target": [{"resource":"hp","amount":45}]}
    }],
    "targets": [{"character_id": 770, "name": "Ариэль", "avatar": "…", "is_self": false,
                 "disabled_reason": null}]  // «Нельзя со своим персонажем» | «В бою» | «Без сознания»
  }
  ```
  `unavailable_reason` resource check uses the single skill's cost against current values (the server re-checks the sum at publication). Skills-service / attributes failure → 503 «Не удалось загрузить навыки» (frontend shows it inline + retry).

### 3.9 Feed: `skill_marks`
- `PostResponse` / `ClientPost` get `skill_marks: List[SkillMark] = []` filled by one batch `post_skill_marks_for_posts(session, post_ids)` next to `quest_marks_for_posts` (both feeds). `SkillMark {skill_id, name, image, level, perk_names, target_character_id, target_name, applied: [{character_id, resource, amount}]}` — from the snapshot columns only (no cross-service call). Public like the post. Best-effort (failure → no marks, warning).

### 3.10 Shared account helper (FEAT-239)
- NEW `locations-service/app/account_links.py`: `async def characters_share_account(session, a: int, b: int) -> bool` (both rows' `user_id` non-NULL and equal; `a == b` → False — self is not "another character of the account") and `async def same_account_character_ids(session, character_id, candidate_ids) -> set[int]` (batch, for the options endpoint). Message constant `SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"`. FEAT-239 reuses this module in locations-service and mirrors the same function name/semantics in inventory/battle/party; FEAT-240 later extends it with moderator-marked linked accounts (single choke point).

### 3.11 Frontend
- `LocationPage.tsx`: fetch `GET /locations/{id}/post-skill-options?character_id=` on mount / after a successful post / on character change (same lifecycle as quest options); error → inline message «Не удалось загрузить навыки» + «Повторить» and a toast; pass to the composer.
- NEW `PostActionsPicker/skillChips.ts` (pure helpers: label, hint, pluralised «ещё N пост/поста/постов», effect summary «+45 HP»). `PostActionsPicker.tsx` new optional props `skillOptions`, `skillTargets`, `selectedSkills: {skill_id, target_character_id|null}[]`, `onToggleSkill`, `onSetSkillTarget`, `skillOptionsError`, `onRetrySkillOptions`, `lockedSkillMarks` (edit mode). Section «Навыки» (after «Задания», before gate types): chip `✨ {name} · ур. {level} — 300 симв.`; disabled chips with hint («ещё 2 поста», «не хватает маны», «не хватает энергии»); selected chip with `targeting !== "none"` shows a compact target select «Без цели / На себя / {players…}» (`targeting === "self"` → only «Без цели / На себя»; targets with `disabled_reason` shown disabled with that hint). Summary row chips `✨ Исцеляющий свет → Ариэль ✕`.
- Client-side sum check: selecting several skills whose summed mana/energy exceed `current_mana/energy` shows the hint «не хватает маны на все выбранные навыки» and blocks publishing (server is authoritative).
- `gateConstants.ts`: `SKILL_GATE_COST = 300`; budget = `requiredSymbolsForPost(gates, questMinChars + SKILL_GATE_COST × skills)`.
- `PostCreateForm.tsx`: `onSubmit(content, gates, questObjectiveIds, skillUses)`; `LocationPage.handleSubmitPost` sends `skill_uses`; on server 4xx keep the text, toast the Russian detail, refetch options. NPC mode: no skills section.
- `PostCard.tsx`: render `skill_marks` as a small card per skill — icon (`skill_image`, fallback ✨), name, «ур. N», perk names (muted, truncated); targeted: «{name} → {target_name}: +45 HP, +10 маны» (resource labels: HP, маны, энергии, выносливости; amount = applied; 0 applied → «уже на максимуме»).
- `PostEditModal.tsx`: skills as locked 🔒 chips (from `skill_marks`); not editable.
- Types (`LocationPage/types.ts`): `PostSkillOption`, `PostSkillTarget`, `PostSkillOptionsResponse`, `SkillMark`, `PostSkillUse`, `Post.skill_marks`.
- Tailwind only, design-system classes (`chip-outline`, `btn-line`, `gold-text`…), no `React.FC`, 360px (target select full-width under the chip on mobile).

### 3.12 Security
- New player endpoint (options) — owner/admin only; post endpoints already authenticate + `verify_character_ownership`; the skill list is resolved server-side for the author → cannot use another character's skill or inflated costs (client sends only ids).
- Two new internal endpoints — `X-Internal-Token`, under Nginx-blocked `/…/internal/` prefixes.
- Input limits: ≤ 10 skills, positive ids, no duplicates; target must be a player on the same location, not in battle, conscious, not the same account (server-side, FEAT-239 rule).
- Rate limiting: post endpoints' existing Nginx zones; options endpoint is read-only (default zone).
- Atomicity: per-character counter row lock across the cast; attributes row locks in ascending id order; resources only spent when the post will be written; compensating refund on the rare post-commit failure.
- Errors in Russian, no internal ids/stack traces.

### 3.13 Data flow
```
Composer → GET /locations/{loc}/post-skill-options?character_id   (locations → skills internal resolved-skills, attrs settle+read)
Publish  → POST /locations/{dest}/move_and_post {content, gates, quest_objective_ids, skill_uses}
  locations: validate (existing) → budget (+300×skills) → plan (resolved skills, cooldown, targets, totals)
          → lock character_post_counters row → POST attrs /internal/skill-cast (lock rows, settle, check, spend, restore)
          → create_post: post + post_seq+1 + post_skill_uses (one commit)   [commit fails → /recover refund]
          → gates, quest rows, XP, quest events (reserved_chars), move/stamina
Feed     → posts with skill_marks (snapshot) → PostCard skill card «Навык → цель: +N HP»
```

### 3.14 Defaults taken (owner asleep — revisit if wrong)
- **D1** Costs = resolver `cost_mana`/`cost_energy` only; battle subclass passives (Caster −10 % mana, Necromancer blood price) are NOT applied out of combat.
- **D2** Heal/restore = all battle doses at once (`magnitude × duration`), no reduction.
- **D3** House posts count toward the skill cooldown counter (they are written posts); auto-posts (gathering, quick move, NPC posts) do not.
- **D4** `all_allies` rows hit only the one chosen target; NPCs/mobs are never targets.
- **D5** Deleting a post refunds nothing and does not reset cooldowns or revert heals; skills cannot be added/removed on edit.
- **D6** A targeted-capable skill may still be used without a target (pure RP mark, costs still spent).
- **D7** Max 10 skills per post.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Start after FEAT-237 stage 3 is reviewed and committed (shared files). ∥ = may run in parallel.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|---|---|---|---|---|---|
| 1 ∥ | skills-service: `GET /skills/internal/characters/{id}/resolved-skills` (3.7), schema `OwnedResolvedSkill`, route before `/{skill_id}`; docs `docs/services/skills-service.md`. | Backend Developer | DONE | `skills-service/app/main.py`, `app/crud.py`, `app/schemas.py` | FEAT-237 st.3 done | 403 without token; numbers equal `/{id}/resolved` per skill; perk names present; empty list for no skills; py_compile OK. |
| 2 ∥ | character-attributes-service: `POST /attributes/internal/skill-cast` (3.6), schemas, `crud.apply_skill_cast` (ordered locks, settle, checks, spend, clamp restores, perk reconcile); docs `character-attributes-service.md`. | Backend Developer | DONE | `character-attributes-service/app/main.py`, `app/crud.py`, `app/schemas.py` | — | Insufficient mana/energy → 400 Russian, nothing spent (settle kept); target at 0 HP → 409; restores capped at max; caster self-mana restore after spend; 403 without token. |
| 3 | locations-service: migration `080_post_skill_uses` + models; `account_links.py` (3.10); `post_skills.py` (constants, peaceful rows, cooldowns, plan, counter lock, cast call, marks batch); `crud.create_post(count_as_written, skill_rows)`; house posts bump; `_validate_intent_post(skill_count)`; `post_char_counter_share`/`post_quest_events` `reserved_chars`; both post paths per 3.4 order; `skill_uses` on `PostCreate`/`MovementPostRequest`; `skill_marks` on `PostResponse`/`ClientPost` + both feeds; `GET /locations/{id}/post-skill-options` (3.8); docs `locations-service.md`. | Backend Developer | DONE | `locations-service/app/{main,crud,schemas,models,houses}.py`, NEW `post_skills.py`, NEW `account_links.py`, `alembic/versions/080_post_skill_uses.py` | #1, #2 (contracts) | upgrade/downgrade/upgrade clean in container; old payload 200 and bumps counter; auto-posts don't bump; all 3.4 errors exact; cast failure → no post; post-commit failure → refund call; py_compile OK. |
| 4 | Frontend (3.11): options fetch + errors, «Навыки» section with disabled hints and target select, budget, `skill_uses` in submit, `skill_marks` card on `PostCard`, locked chips in edit modal, types. Read `docs/DESIGN-SYSTEM.md` first. | Frontend Developer | DONE | `LocationPage.tsx`, `PostActionsPicker/PostActionsPicker.tsx`, NEW `PostActionsPicker/skillChips.ts`, `PostCreateForm.tsx`, `PostEditModal.tsx`, `PostCard.tsx`, `gateConstants.ts`, `LocationPage/types.ts` | #3 contract (can start from spec) | `npx tsc --noEmit` + `npm run build` pass; counter = server minimum; disabled chips show «ещё N поста» / «не хватает маны»; same-account targets disabled «Нельзя со своим персонажем»; 360px no horizontal scroll; every API error toasted in Russian; no `React.FC`, no SCSS. |
| 5 | Tests. skills: internal resolved-skills (auth, perk deltas, empty). attrs: skill-cast (auth, insufficient mana/energy incl. sum, settle-before-check, cap at max, 0-HP target 409, lock order with caster==target, self mana restore after spend). locations: peaceful-row detection (attribute_key/alias/name, negative, enemy side), heal amount `magnitude×duration` rounding, cooldown math (cd 0/2, boundary N/N+1, stored cooldown), counter bumps (create/move/house yes; gathering/quick_move/as-npc no; one commit with post), plan errors (dup, not owned, cooldown, no peaceful, self-only, other location, NPC target, same account 403, in battle, unconscious), budget +300×skills, `reserved_chars` share, cast 400 → no post & no counter bump, cast network error → 503, post-commit failure → `/recover` refund, options endpoint auth (owner/admin/anon 403) + flags, `skill_marks` in both feeds and create response, edit ignores skills. Security: foreign character id, SQL-ish strings rejected by schema. | QA Test | DONE | `skills-service/app/tests/test_internal_resolved_skills.py`, `character-attributes-service/app/tests/test_skill_cast.py`, `locations-service/app/tests/test_post_skills.py` (+ `test_account_links.py`), adjust migration-head tests | #1–#3 | pytest green in all three services (in containers). |
| 6 | Review + live: on dev, character with a heal skill (cooldown 2) + second account character on the same location + own second character: untargeted use spends mana and shows card; targeted heal on the other player shows «→ Имя: +N HP» and HP rises (capped); own second character disabled «Нельзя со своим персонажем»; next 2 posts the skill is disabled «ещё 2/1 пост(а)», 3rd post usable; not enough mana → server 400, text kept, no post, mana unchanged; 360px; console clean. | Reviewer | DONE | all | #1–#5 | PASS with automated checks + live verification. |

Technobook article «Написание постов» — PM after deploy (not a task here).

---

## 6. Logging
[LOG] 2026-12-16 — PM: фича создана по решениям владельца; старт после FEAT-237 этап 3.
[LOG] 2026-12-16 — Architect: анализ и архитектура готовы — навык не гейт в action_gates, а отдельное поле поста `skill_uses` (300 симв. за навык); новые эндпоинты: skills-service internal resolved-skills, attributes internal skill-cast (атомарное списание + лечение), locations post-skill-options; миграция 080_post_skill_uses (счётчик постов персонажа + записи применений); общий помощник account_links для FEAT-239; 6 задач, 7 решений по умолчанию (D1–D7) ждут подтверждения владельца; пересечение файлов с FEAT-237 этап 3 — начинать после его коммита.
[LOG] 2026-12-16 — Backend Dev: skills-service — внутренний эндпоинт resolved-skills (все навыки персонажа с перками и цифрами как в бою), 10 тестов.
[LOG] 2026-12-16 — Backend Dev: character-attributes-service — internal skill-cast (блокировки по возрастанию id, досчёт восстановления, «Не хватает маны/энергии», лечение с потолком), 27 тестов.
[LOG] 2026-12-16 — Backend Dev: locations-service — миграция 080_post_skill_uses (счётчик постов персонажа + записи применений), post_skills.py, account_links.py, skill_uses в обоих путях постов, post-skill-options, skill_marks в лентах, счётчик в постах домов; 73 теста + поправлены фикстуры/головы миграций в старых тестах.
[LOG] 2026-12-16 — Backend Dev: отклонение — цели без аккаунта (user_id NULL, не НПС) не предлагаются и отклоняются как «Цель не находится на этой локации» (на локалке такой «Маг» стоял на Холме Эха).
[LOG] 2026-12-16 — Frontend Dev: секция «Навыки» в PostActionsPicker (выключенные с подсказкой, выбор цели, своя/в бою/без сознания выключены), +300 к минимуму, проверка суммы маны/энергии, карточка навыка на посте, замки в правке; tsc и build чистые.
[LOG] 2026-12-16 — Backend Dev: живая проверка на локалке (Аэлис, Холм Эха, временный навык 294): пост без цели — мана 125→95 и карточка; перезарядка «ещё 2 поста» → «ещё 1 пост» → доступен; лечение Эргеэ +23 HP до максимума; свой персонаж — 403 «Нельзя со своим персонажем»; мана 10 — 400 «Не хватает маны: нужно 30, есть 10», мана не изменилась; 360px без горизонтальной прокрутки; ошибок в консоли нет. Временные данные удалены.
[LOG] 2026-12-16 — Reviewer: ревью кода — атомарность и порядок, внутренние эндпоинты, проверки владельца/цели, формула лечения, перезарядка, миграция, бюджет, фронтенд — замечаний-блокеров нет.
[LOG] 2026-12-16 — Reviewer: автоматические проверки — py_compile OK; pytest skills 406 passed, attributes 1053 passed (12 skipped, 1 xpassed), locations полный прогон 5662 passed (9 skipped), отдельно test_post_skills 73 passed; tsc и сборка чистые; docker compose config OK.
[LOG] 2026-12-16 — Reviewer: живая проверка на локалке (Аэлис, Холм Эха, временный навык 295) — всё по спецификации; временные данные удалены (посты, записи навыков, счётчик, навык, мана/энергия/HP возвращены), заодно удалены 5 черновиков «Проверка навыка в посте», оставшихся от проверки Backend Dev.
[LOG] 2026-12-16 — Reviewer: вердикт PASS.

---

## Review (Reviewer — 2026-12-16)

**Verdict: PASS**

### Scope checked
- **Atomicity / ordering.** Both post paths: shape → budget (+300 × skills) → existing gate validations → `plan_skill_uses` (no side effects) → `execute_plan` (counter row `INSERT IGNORE` + `SELECT … FOR UPDATE`, compare with planned seq → 409, then cast; cast 4xx/other → rollback, no post) → `_create_written_post` (post + `post_seq` bump + `post_skill_uses` in one commit; commit failure after a cast → `/recover` refund + 500). Nothing commits between the lock and `create_post`. Double submit verified live: two parallel heal posts → one 200, one 409 «Персонаж уже публикует другой пост», mana spent once (95 → 65), one post.
- **Internal endpoints.** `/attributes/internal/skill-cast` and `/skills/internal/characters/{id}/resolved-skills` use `verify_internal_token`; nginx.conf and nginx.prod.conf block `/attributes/internal/` and `/skills/internal/` (no regex location overrides them). Live: both 403 from outside.
- **Ownership / targets.** `verify_character_ownership` before planning (foreign character 403); skills resolved server-side (not owned → 400); NPC / no-account / other location → 400; same account → 403 «Нельзя со своим персонажем»; in battle / unconscious / 0 HP → 400 (attributes re-checks 0 HP under lock → 409); `move_and_post` checks the destination.
- **Heal math.** Mirrors battle `buffs.py`: same normalisation, resource attrs hp/mana/energy/stamina, flat magnitude per dose × `max(1, duration)` (D2), self rows → caster, ally/all_allies → the one target (D4), clamp to max, no chance roll. Live: magnitude 15 × duration 2 → +30 HP (700 → 730); at max → «HP уже на максимуме».
- **Cooldown.** `remaining = last_seq + cd − current_seq`; live: «ещё 2 поста» → «ещё 1 пост» → available on the 3rd post (cd 2), cd 3 counted the same way.
- **Migration 080.** revision id 19 chars, `down_revision = 079_post_quest_objectives` (= head on main), idempotent, no FKs / ENUMs / ALTERs, downgrade drops both tables.
- **Budget.** `required_symbols_for_post(gates, quest_min + 300 × skills)`; `reserved_chars` passed to quest events for `write_chars*`.
- **Frontend.** Tailwind only, no `React.FC`, no new SCSS, TS; errors toasted in Russian (options load + publish); 360px — no horizontal overflow (composer «Навыки» section and post skill cards checked in a 360px frame); zero console errors.

#### Automated Check Results
- [x] `npx tsc --noEmit` — PASS
- [x] `npm run build` (vite build to a temp outDir) — PASS
- [x] `py_compile` (all modified/new files of 3 services + migration) — PASS
- [x] `pytest` — skills 406 passed; character-attributes 1053 passed, 12 skipped, 1 xpassed; locations FULL suite 5662 passed, 9 skipped (37.6 min locally, partly in parallel with another run); `test_post_skills.py` 73 passed
- [x] `docker compose config` — PASS
- [x] Live verification (Chrome, localhost) — PASS

#### Live verification (Аэлис 761, Холм Эха 197, temp skill 295 «Ревью-исцеление»: 30 маны, cd 2, ally hp 15×2)
- UI post with heal → Эргеэ (another account) + «Защитная стойка» without target: minimum 600, published; mana 125 → 95, energy 150 → 140; cards on the post; counter 1.
- Options: «ещё 2 поста» / «ещё 3 поста»; own characters disabled «Нельзя со своим персонажем».
- API refusals: cooldown 400; same account 403; no-account «Маг» 400 «Цель не находится на этой локации»; not owned 400; duplicate 400; skill without peaceful rows + target 400; foreign character 403; anon options 403.
- Insufficient energy through the UI (options stale, energy lowered to 3 in DB): toast «Не хватает энергии: нужно 10, есть 3», text kept, no post; after the refetch the chip shows «не хватает энергии» and publishing is blocked with «Не хватает энергии на все выбранные навыки».
- Cleanup: posts 990242–990245, `post_skill_uses`, counter row, skill 295 (+ effect, character_skills), resources restored; drafts 308–314 (incl. 5 left over from the Backend Dev live check) deleted. Not reverted: `character_cumulative_stats.total_posts`/post XP from 4 test posts (fire-and-forget, harmless).

### Non-blocking notes (no fix needed now)
1. Editing a post can shorten it below the skills' 300 × N (edit checks only gates — same pre-existing behaviour as quest chips in FEAT-237).
2. Cast is not idempotent: if attributes commits but the HTTP reply is lost (5 s timeout), the player gets 503 with resources spent and no post (documented in the architecture; rare).
3. Two simultaneous FIRST posts of a character without a counter row could deadlock on `INSERT IGNORE` → 500 (very rare; retry works).
4. locations full suite took 37.6 min locally under load vs CI `timeout-minutes: 35` — previous pushes passed, but watch the CI run time.

### Prod deploy notes
- Migration: locations-service `080_post_skill_uses` (auto on container start; two new tables, no data changes).
- No new env vars (uses existing `INTERNAL_SERVICE_TOKEN`, `SKILLS_SERVICE_URL`, `ATTRIBUTES_SERVICE_URL`); no nginx / compose changes.
- Rebuild/restart: locations-service, skills-service, character-attributes-service, frontend (api-gateway prod image builds the frontend).
