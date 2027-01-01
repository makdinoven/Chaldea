# battle-pass-service (port 8012)

Seasons of the battle pass: levels with free/premium rewards, weekly missions, player progress.
Async SQLAlchemy (aiomysql), Alembic (auto-migration at start). Code: `services/battle-pass-service/app/`.

## Tables (owned)
`bp_seasons`, `bp_levels`, `bp_rewards`, `bp_missions`, `bp_user_progress`, `bp_user_rewards`
(unique `uq_user_level_track` = one claim per user/level/track), `bp_user_mission_progress`,
`bp_location_visits`, `bp_user_snapshots`.
FEAT-265: `act_calendar_slots` (unique `uq_calendar_month_slot`), `act_calendar_claims` (unique
`uq_calendar_user_day` and `uq_calendar_user_month_slot`) — migration `0003_daily_activities`;
`act_tarot_cards` (id 0..21, not autoincrement), `act_tarot_rewards`, `act_tarot_settings` (row id=1),
`act_tarot_draws` (unique `uq_tarot_user_day`) — migration `0004_tarot_cards`, which also dropped the
roulette tables of 0003. Migration `0005_calendar_milestones`: `act_calendar_slots.is_milestone`,
`act_calendar_themes` (PK `month_key`).
FEAT-263: `site_themes`, `site_theme_gift_claims` (unique `uq_theme_gift_character`) — migration `0006_site_themes`.

## Tables read (owned by other services, raw SQL)
`characters`, `character_cumulative_stats`, `posts`, `items` (FEAT-265: prize name / image / rarity / type), `titles` (FEAT-263: gift title name),
`character_attributes` (FEAT-265: the Tarot **writes** `active_experience` directly — see below), and the world-economy ledger of character-service
(`econ_accounts`, `econ_operations`, `econ_postings`, migration 027 — see `character-service.md` → «Economy ledger»).

## Endpoints (summary)
- Public/auth: `GET /battle-pass/seasons/current`, `GET /battle-pass/me/progress`, `GET /battle-pass/me/missions`,
  mission complete, `POST /battle-pass/me/rewards/claim`, `POST /battle-pass/me/premium/activate`.
- Admin (`/battle-pass/admin/...`): seasons CRUD, levels/rewards bulk PUT, missions bulk PUT.

## Reward delivery (outgoing HTTP, `X-Internal-Token`)
| Reward type | Call |
|---|---|
| `gold`, `xp` | character-service `POST /characters/{id}/add_rewards` |
| `item` | inventory-service `POST /inventory/internal/characters/{id}/items` |
| `diamonds` | user-service `POST /users/internal/{uid}/diamonds/add` |
| `frame`, `chat_background` | user-service `POST /users/internal/{uid}/cosmetics/unlock` |

### Gold/XP rewards and the economy ledger (FEAT-181)
`_deliver_gold_xp` sends `{xp, gold, xp_source: "character_xp_pass_bonus", gold_op_type: "battle_pass_reward",
payer: "world", idempotency_key}`. Gold is paid by the world account «Казна Скитальцев» (a season reward has no
natural location). The key is `battle_pass_reward:u:{user_id}:l:{level_id}:{track}` (`crud.reward_idempotency_key`)
— the same identity as the claim's unique constraint, so a retried or concurrent double claim pays once:
character-service answers `duplicate=true` and adds **neither XP nor gold**. Delivery happens before the
`bp_user_rewards` row is committed; on HTTP failure the error is raised and no claim is recorded.

## Mission progress
`kill_mobs` (cumulative stats delta vs snapshot), `write_posts`, `level_up` (delta vs snapshot), `visit_locations`,
`earn_gold`, `spend_gold`, `quest_complete`; `dungeon_run`, `resource_gather` are stubs (always 0).

**Quest missions (FEAT-218):** `quest_complete` = `COUNT(*)` of `character_quests` rows (locations-service table,
read by raw SQL like `posts`) with `character_id` ∈ the user's characters, `status='completed'` and
`completed_at >= season.start_date`. Since locations-service migration 063 completed rows are never deleted and a
repeatable / daily quest keeps one completed row per completion, so every repeat counts; active/abandoned rows don't.

**Gold missions (FEAT-181):** read the ledger, not `gold_transactions` (frozen):
- `earn_gold` = `SUM(econ_postings.amount)` where `to_account_id` is an `econ_accounts` row with
  `kind='character'` and `ref_id` ∈ the user's characters;
- `spend_gold` = same with `from_account_id`;
- both: `econ_postings.created_at >= season.start_date` and `econ_operations.op_type <> 'genesis'`.
- FEAT-191: `mint_player` (a player mints ore at a «Монетчик», `emission → character`) is deliberately **not**
  excluded — minting counts as earned gold. `mint_court` / `season_quota` never touch a character account.
- FEAT-193: `guild_order` (a player fills a region's guild order, `population_purse` / `region_treasury → character`)
  is deliberately **not** excluded either — guild hand-ins count as earned gold (user decision).

Type-agnostic like before (trades, auction refunds count as earned; bids, purchases as spent). Old
`gold_transactions` rows are not merged — progress of these two mission types in the season running at the FEAT-181
deploy restarted from zero (accepted, Q6).

## Daily activities (FEAT-265, `app/activities.py`)
The «Активности» page (`/events`) hosts, beside the battle pass, «Карты Таро» (a daily draw; it replaced the daily roulette) and a login calendar.
- **Account-wide limits, character-bound rewards.** Limits are per `user_id`; the reward goes to the account's
  active character (`/users/me` → `current_character_id`, same as the battle pass). No active character → 400.
- **Day = calendar day in Europe/Kyiv** (`zoneinfo`, DST-aware), reset at 00:00 Kyiv; month = its `YYYY-MM`.
- **«Карты Таро»:** 22 major arcana (ids 0..21 = arcana number), each with a name, an integer `weight`, a face
  image and a reward set of up to 10 lines `kind` ∈ `item` (item_id × amount ≤ 99) / `active_xp` / `marks` /
  `donate_coins` (fixed amounts; `kind` is extensible). A card is *eligible* when weight > 0 and it has a reward.
  On the account's first GET of a Kyiv day the server deals six DISTINCT eligible cards (weighted sampling
  without replacement, `SystemRandom`) into `act_tarot_draws.card_ids` in fixed position order — reloads never
  reshuffle; fewer than 6 eligible → 409 «Карты Таро ещё не настроены». Until the pick the API returns only
  `positions` (6) and the card back; after the pick only the chosen card + rewards; the five burned ones never.
  The pick snapshots the reward set (`rewards_json`) and the active character, via a conditional UPDATE
  `status drawn→pending` (a second tab's pick loses and gets the first tab's card re-delivered).
- **Calendar:** 20 slots per month (item × quantity and/or marks, marks 0–1000). Each claim opens the next slot
  (`count(claims in month) + 1`); a skipped day skips nothing; max 20; the 1st of a month starts at slot 1.
- **Calendar milestones and theme:** every slot has `is_milestone` (omitted in the PUT → defaults 5/10/15/20);
  «copy previous month» keeps the flags but not the theme. A month may have a theme (title ≤ 64, flavour ≤ 200,
  image URL only from `/calendar_images/`, uploaded via photo-service `POST /photo/upload_calendar_image`);
  all empty = removed. The player status returns `theme` (or null) and the flag per slot.
- **Home hints:** `GET /battle-pass/activities/daily-hints` → `calendar_available`, `tarot_available`,
  `battle_pass_claimable` in one call. Read-only (never deals the Tarot six, never enrols in the battle pass);
  no active character → all false; each part fails safe to false (logged). Battle pass = a reached level's
  reward on an available track not yet claimed (active or grace season), or an open-week mission whose fresh
  progress reached the target but is not completed (active season).
- **Exactly-once delivery.** The claim row (with the picked / copied reward) is committed first with
  `status=pending`; the unique constraints make a double click or a second tab lose the race (409). Delivery
  then calls inventory `POST /inventory/internal/characters/{id}/items` with `operation_key` and
  character-service `add_rewards` (op type `battle_pass_reward`, payer world) with `idempotency_key`, both built
  from the constraint identity: `activity_tarot:u:{uid}:d:{YYYY-MM-DD}:r:{line}:{kind}`,
  `activity_calendar:u:{uid}:m:{YYYY-MM}:s:{slot}:item|marks`. Tarot donate coins go to user-service
  `POST /users/internal/{user_id}/donate-coins/credit` (ledger `donate_coin_ledger`, same key, repeat = no-op).
  Tarot **active XP** is a raw `UPDATE character_attributes SET active_experience = active_experience + :x`
  committed in the same transaction as `act_tarot_draws.xp_done = 1`, after the HTTP parts succeeded
  (character-service `add_rewards` XP would also add passive XP, FEAT-241). On failure the row stays `pending`
  (`attempts`, `last_error`), the player gets 502 and the next pick/claim re-delivers the *stored* reward to the
  *stored* character with the same keys — never a re-roll, never twice. Older pending rows of the account are
  retried (best effort) at the start of every pick/claim.

| Endpoint | Auth | Notes |
|---|---|---|
| `GET /battle-pass/activities/tarot` | user | deals today's six on first call; positions, back image, can_pick, reason (RU), `picked` (after the pick), `seconds_until_reset` |
| `POST /battle-pass/activities/tarot/pick` `{position 0..5}` | user | 200 card + rewards · 400 no character / bad position · 409 not configured / already · 502 delivery failed (retry with any position re-delivers the same card) |
| `GET /battle-pass/activities/calendar` | user | this month's slots with `state` claimed/pending/available/upcoming, claimed_count, can_claim |
| `POST /battle-pass/activities/calendar/claim` | user | 400 no character · 404 not configured · 409 already · 502 delivery failed |
| `GET /battle-pass/admin/activities/tarot` | `activities:read` | 22 cards with rewards, back image, eligible_count |
| `PUT /battle-pass/admin/activities/tarot/cards/{0..21}` | `activities:update` | replace name, weight, image_url (only `…/tarot_images/…` URLs), reward set |
| `PUT /battle-pass/admin/activities/tarot/back` | `activities:update` | card back image (or null) |
| `GET/PUT /battle-pass/admin/activities/calendar/{YYYY-MM}` | `activities:read` / `activities:update` | PUT replaces all 20 slots (exactly 1..20) |
| `PUT /battle-pass/admin/activities/calendar/{YYYY-MM}/theme` | `activities:update` | title / flavor / image_url (all optional; empty = remove) |
| `GET /battle-pass/activities/daily-hints` | user | three booleans for the /home hero |
| `POST /battle-pass/admin/activities/calendar/{YYYY-MM}/copy-previous` | `activities:update` | overwrite with the previous month's slots; 404 if it has none |

Permissions `activities:read/update` — user-service migration `0042`, Admin only (no role grants).
Images: photo-service `POST /photo/upload_tarot_image` (`kind=face|back`, `card_id`; `activities:update`;
S3 `tarot_images/`). Nginx rate-limits `^/battle-pass/activities/[a-z]+/(spin|pick|claim)$`.
Frontend: `/events/tarot` (`/events/roulette` redirects), `/events/calendar`, admin `/admin/activities`
(section «Карты Таро и календарь»).

## Seasonal site themes (FEAT-263, `app/site_themes.py`)
- `site_themes`: slug (`winter` for now — `schemas.SITE_THEME_SLUGS` / `site_themes.KNOWN_THEMES`), name, enabled,
  `starts_at`/`ends_at` (naive UTC; the admin API takes/returns Kyiv wall-clock `*_kyiv`, DST-aware), gift
  (`gift_title_id`, `gift_item_id` × `gift_item_quantity` ≤ 99, `gift_marks` ≤ 100 000). Live while enabled and
  `starts_at <= now < ends_at`; enabled windows may not overlap (409). Migration 0006 seeds «Новый год» DISABLED,
  2026-12-24 00:00 → 2027-01-14 23:59 Kyiv, no gift.
- `GET /battle-pass/site-theme/active` — public, no auth, `Cache-Control: public, max-age=60` →
  `{theme, starts_at, ends_at}` (ISO UTC). The frontend puts `theme-<slug>` on `<html>` (`hooks/useSiteTheme.ts`;
  preview `?theme=winter|none|auto`, sessionStorage, open to everyone — cosmetic).
- «Зимний свёрток»: `GET /battle-pass/activities/gift` (status for the active character), `POST
  /battle-pass/activities/gift/claim` — once per (theme, CHARACTER). Claim row with a contents snapshot is committed
  first (pending), then title → character-service `POST /characters/internal/titles/grant` (idempotent,
  `already_had`), item → inventory `operation_key = site_theme_gift:t:{theme}:c:{char}:item`, marks →
  `add_rewards` `idempotency_key = …:marks`; failure → 502 + row stays pending, the next click retries with the same
  keys. 404 outside a live theme or with empty contents; 409 when already granted. The claim route fits the Nginx
  `^/battle-pass/activities/[a-z]+/(spin|pick|claim)$` rate limit.
- Admin `GET/POST /battle-pass/admin/site-themes`, `PUT/DELETE /battle-pass/admin/site-themes/{id}` —
  `themes:manage` (user-service migration `0044`, granted to no role → Admin only). Delete is refused (409) once
  any gift was claimed. Frontend: `/admin/site-themes` («Оформление сайта», group «Система»).

## Тираж (FEAT-277)

`crud._deliver_item` шлёт `check_copies: true`. При 409 `copies_exhausted` награда считается выданной, а игрок
получает `price × COPIES_COMPENSATION_MULTIPLIER (2) × quantity` марок через `_deliver_gold_xp` (мир → персонаж),
ключ `copies:<operation_key | ключ получения награды>` — повторное получение не платит дважды.
