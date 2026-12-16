# FEAT-239: Запрет выгодных взаимодействий между персонажами одного аккаунта

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-16 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |
| **Depends on** | FEAT-237 stage 3 (новые точки входа обмена/дуэли/отряда); правило для лечения навыком входит в FEAT-238 |

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
У одного аккаунта может быть сколько угодно персонажей (`MAX_CHARACTERS_PER_USER = 0`). Персонажи одного аккаунта не должны давать выгоду друг другу. Проверка — на сервере (по `characters.user_id`), во всех путях, а не только в интерфейсе.

### Бизнес-правила (решения владельца, 2026-12-16)
Запрещено между персонажами одного аккаунта:
- **Лечение / восстановление навыком через гейт** (FEAT-238, режим «по цели»).
- **Обмен** (предложение и принятие; любые пути передачи вещей/денег — проверить почту, аукцион и т.п. и доложить, что ещё является передачей).
- **Дуэли и нападения** (PvP, лобби, вызовы) — нельзя фармить PvP-очки на себе.
- **Отряд** — нельзя состоять в одном отряде (приглашение, вступление, любые другие пути).

В интерфейсе такие действия показываются выключенными с подсказкой «Нельзя со своим персонажем». Сервер отвечает понятной ошибкой на русском.

### Решение владельца по найденным путям (2026-12-16, утро)
«Запрещаем всё»: аукцион (ставка/выкуп своего лота), банковский перевод, подбор выброшенного своим персонажем, жильцы/наследники/гости домов и покупка дома у своего, билеты на свой корабль и команда своего корабля, залог за своего персонажа (отменяет прежнее разрешение FEAT-198), охрана одного каравана двумя своими, вступление в бой своего персонажа на его стороне. Админы без исключений. Существующие связки одного аккаунта (отряды, жильцы, гости, наследники) удаляются миграцией. Лайки своих постов — можно (Q1–Q6 в разделе 3 — приняты как есть).

### Связанное
- FEAT-240: связанные мультиаккаунты (IP/устройства) — после пометки модератором на них действуют те же запреты.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Verified on the working tree of 2026-12-16 (FEAT-237 stage 3 partially in the tree, uncommitted — line numbers will drift; search by function name). "Same account" = both characters have `is_npc = 0` and the same non-NULL `characters.user_id`.

### 2.1 Who has an account
- Player characters: `characters.user_id = <user>`, `is_npc = 0`.
- NPCs and mobs: created with `user_id = NULL` (`character-service/app/main.py` ~l.3291 «user_id=None» for NPCs, `crud.py` ~l.1897 for mobs). Admins act on NPCs through admin tools / `posts/as-npc`; NPCs are never owned by the admin's `user_id`.
- Unlinked player characters (`/characters/internal/unlink`) have `user_id = NULL` → no account.
- Every service already reads `characters` from the shared DB; most interaction endpoints already load `user_id` of both sides (battle-service `_get_character_info` main.py ~l.5660; party-service `crud.get_character_info` crud.py:47; inventory-service `crud.get_character_user_id` crud.py:923; locations-service `houses.add_resident`/`invite_guest` read `is_npc, user_id`). Cost of the check ≈ 0–1 extra indexed query.

### 2.2 Paths found — item / gold transfer between two characters

| # | Path | Endpoint / function (file:line) | Today | Verdict |
|---|------|------|------|------|
| T1 | Trade propose | inventory `POST /inventory/trade/propose` `trade_propose` main.py:1943 | only `initiator != target`; target must have a user; FEAT-237 `trade` gate | **Block** (before the gate check) |
| T2 | Trade items / confirm (offers created before deploy, or accounts linked later by FEAT-240) | inventory `PUT /trade/{id}/items` main.py:2004, `POST /trade/{id}/confirm` main.py:2055 | no account check | **Block at confirm** (use-time) |
| T3 | Auction bid | inventory `crud.place_bid` crud.py:3085 (check at l.3128 compares only character ids: «Нельзя делать ставку на свой лот») | same character only | **Block same account** |
| T4 | Auction buyout | inventory `crud.execute_buyout` crud.py:3238 (l.3285 same pattern) | same character only | **Block same account** |
| T5 | Bank send (gold by recipient name) | character `POST /characters/economy/bank/npc/{npc}/send` economy_api.py:760 → `economy_bank_crud.send` l.727 → `_recipient` l.714 (rejects only `recipient_id == sender_id`, «Нельзя перевести самому себе») | same character only | **Block same account** in `_recipient` |
| T6 | Location loot drop → pickup | locations `POST /locations/{loc}/loot/drop` main.py:2612, `POST /locations/{loc}/loot/{loot_id}/pickup` main.py:2679; row keeps `dropped_by_character_id` | anyone on the location picks up | **Block pickup by another character of the dropper's account** (the dropper itself may pick its own loot back; mob/NPC drops have no dropper) |
| T7 | House residents (resident gets `can_put/can_take` on the house storage) | locations `houses.add_resident` houses.py:1623; storage use in inventory `house_storage._rights` house_storage.py:62 (put l.170, take l.231) | any player character | **Block adding**; storage `_rights` treats a same-account resident as having no rights (use-time, covers legacy rows and FEAT-240) |
| T8 | House heir (house passes to heir on owner deletion) | locations `houses.set_heir` houses.py:2329 (heir must be a resident) + `character_deleted` houses.py:2425 | — | **Covered by T7** (heir ⊂ residents) + one-time cleanup of legacy heirs |
| T9 | House guests (enter guest rooms, sleep/rest there) | locations `houses.invite_guest` houses.py:3111 | any player character | **Block** (rest benefit; cheap) |
| T10 | House sale to a chosen buyer price (owner sets `sale_price`, buyer pays seller via `crud.transfer_between_characters`) | locations `houses.put_up_for_sale` houses.py:2346, `buy_listed_house` houses.py:2376 (transfer l.2407) | anyone | **Block buy when seller is same account** |
| T11 | Own-ship ticket (owner-set `ticket_price`, paid to owner on arrival: `sea_owner_fare` → `sea_owner_payout`) | character `POST /characters/sea/owned/{ship}/ticket` sea_owned_api.py:241 → `sea_owned.buy_owned_ticket` sea_owned.py:793 | anyone | **Block** (gold transfer at a free price) |
| T12 | Law bail for another prisoner (gold into treasury, frees the prisoner) | character `POST /characters/law/bail` law_api.py:136 → `law_crud.bail_other` law_crud.py:1261 — docstring: «Own alts may pay» (FEAT-198 user decision 6) | explicitly allowed | **Block by default — conflicts with an older owner decision, see Q1** |
| T13 | Dungeon «give» / loot distribution | dungeon `gameplay.give_item` l.4338, `distribute_loot` l.4410 | members of one run only | **Covered by the party rule** (runs are built from the squad) |
| T14 | Admin item grant | inventory `POST /inventory/{cid}/items` main.py:828 (`items:update`) | admin tool | Not blocked (admin power, not a player path) |

Not transfer paths (checked): auction storage deposit/claim (`auction_storage.character_id`, own character only); NPC shop buy/sell/fence (NPC counterparty; player-sold rows re-enter merchant stock, see §2.6); faction donate / quartermaster (faction treasury); caravan dispatch/freight (NPC economy); dungeon/battle rewards (system); quests (NPC/GM-issued; courier deliveries go to NPCs); battle-pass (per user, `delivered_to_character_id` = own choice). No mail / gift / guild-storage system exists in the code (searched `mail|gift|подар|почт`, ledger op types in `econ_core.py`: the only character→character legs are `trade`, `auction_*`, `bank_transfer` (send), `house_resale`, `sea_owner_*`).

### 2.3 Paths found — fighting each other (PvP points, faction kills, loot)

| # | Path | file:line | Verdict |
|---|------|------|------|
| B1 | Duel invite (training/death) | battle `send_pvp_invitation` main.py:5699; FEAT-237 consumes `duel` gate | **Block initiator↔target** before the gate is consumed |
| B2 | Duel accept — **expands both sides to their co-located squads** | `respond` main.py:5871, accept branch ~l.5940, `_pvp_side_roster` l.5856, then `crud.create_battle` directly (not `_assemble_battle`) | Re-check initiator↔target (old invitations / FEAT-240); squadmates conflicting with the other side are **skipped** |
| B3 | «Напасть» → admin queue → admin approves | `pvp_forced_request` main.py:1740 (consumes `pvp` gate), `admin_approve_pvp_request` l.1794 | **Block** at request (before consume) + re-check at approval |
| B4 | Group-battle lobby | `create_party` l.8002, `invite_to_party` l.8070 (consumes `duel` gate), `respond_to_party` l.8126, `start_party_battle` l.8247 | **Block** a second character of an account already in the lobby on **any** team (opposite = PvP farm, same = party) — invite (before consume), accept, start |
| B5 | Join an ongoing battle | `create_join_request` main.py:7031, `admin_approve_join_request` l.6802 | **Block** when a participant on **either** team is the same account (opposite = PvP, same = co-op like a party) |
| B6 | Direct battle creation | `POST /battles/` l.1169 (FEAT-237: `battles:manage` only) | Covered by the battle invariant (B9) |
| B7 | Caravan raid (raiders team 0 vs mob guards + **player escorts** team 1) | character `caravan_raid_crud.begin_raid` l.278, `spawn_guards` l.324 → battle `/internal/caravan-raid` main.py:2127 | Leader same account as an active escort → **refuse**; leader's squadmates conflicting with an escort → **skipped** |
| B8 | Customs/patrol fight (officer + squad vs mobs + escorts) | battle `/internal/customs-fight` main.py:2227 | Officer vs escort same account → refuse; squadmates → skipped |
| B9 | Sea boarding (attacker ship party vs victim deck defenders) | character `sea_boarding.begin_boarding` l.316 (`target_refusal` l.221), battle `/internal/sea-boarding` main.py:2552 | Victim ship owner same account as attacker → refuse; attacker-side members conflicting with defenders → skipped |
| B10 | Sea monster raid (all deck players team 0 vs monsters) | battle `/internal/sea-raid` main.py:2443 | Same team only, forced by the server → **not blocked** (see §2.6) |
| B11 | Mob / pack / NPC attacks, dungeon, guard (law), dialogue battles | `/mob-attack` l.1316, `/npc-attack` l.1353, `/party/*` l.1470/1598, `/internal/dungeon` l.1839, `/internal/guard` l.1953, `/internal/dialogue-battle` l.1894 | Opponents are NPCs (`user_id NULL`); party variants covered by the party rule |
| B12 | Single choke point | battle `crud.create_battle` crud.py:16 — called by `_assemble_battle` main.py:1064 (all creators) **and** directly by the duel accept (l.5967) | **Invariant here**: no two same-account player characters on opposite teams |
| P | PvP points | `_track_cumulative_stats` main.py:~887/937 (`pvp_wins` only for `pvp_training/pvp_death`); faction PvP kills `character-service/app/faction_kills.py` | Follow from battles; with B1–B12 closed no stats change is needed |

### 2.4 Paths found — sharing a party / co-op

| # | Path | file:line | Verdict |
|---|------|------|------|
| S1 | Squad invite | party `invite_member` main.py:335 (FEAT-237 `party_invite` gate check) | **Block** if any committed member (invited/accepted) of the party has the target's account — before the gate check |
| S2 | Squad accept | party `respond_invite` main.py:400 | **Re-check** on accept (another alt may have joined meanwhile) |
| S3 | Squad create | party `create_party` main.py:125 | No other members — nothing to check |
| S4 | Squad-derived rosters: dungeon party run (`gameplay.start_run` l.1025 via `get_party_active_members`), party mob/pack attack, raid/customs groups, duel squad expansion, party XP bonus (`/party/internal/xp-bonus` main.py:155) | Covered by S1/S2; **legacy squads** need cleanup (Task 5) and dungeon `start_run` refuses a run whose members share an account (it already fetches each member's profile with `user_id`) |
| S5 | Caravan escorts (two escorts of one caravan fight together in a raid, each paid) | character `caravan_escort_crud.hire` l.495 | **Block** a second escort of the same account on the same caravan |
| S6 | Own-ship crew (crew count enables departure) | character `sea_owned.join_crew` sea_owned.py:837 | **Block** joining the crew of a ship owned by the same account |
| S7 | Battle lobby / join request | B4 / B5 | Blocked there |
| S8 | Episodes (`episodes.py` members/roles/requests) | keyed by `user_id`, RP organisation only | Not a party — not blocked |

### 2.5 Skill gate (FEAT-238, mode «по цели»)
Not in the tree yet. The target is a character on the same location; the post is created by locations-service (`POST /locations/{dest}/move_and_post` main.py:1665 / `POST /locations/posts/` main.py:1282). The check belongs to the FEAT-238 target validation; FEAT-239 only provides the helper.

### 2.6 Paths recommended NOT to block (and why)
- **Viewing** profiles, inventories shown publicly, location player lists, posts — no benefit.
- **Chat / messenger / mentions (`tag-player`)** — communication, no game effect; blocking reveals nothing useful and annoys.
- **Post likes** (`POST /locations/posts/{id}/like` main.py:1441 — per character, an alt can like an alt) — cosmetic, no reward found (no title/quest/XP reads likes). Optional; recommend leave.
- **NPC shops / fence**: an item sold to a living merchant re-enters its stock and anyone (incl. an alt) can buy it back — a lossy, public, interceptable path through the NPC spread; provenance tracking would be heavy. Leave.
- **Auction listing** itself (only bid/buyout are blocked) and **auction storage**.
- **Faction**: joining the same faction, donations to the treasury — faction is not a party; benefits are collective and capped by faction rules.
- **Sea monster raid** (B10), **sea passengers on an NPC ship**, **being on the same location / in the same episode** — server-forced or non-cooperative.
- **Admin tools** (item grants, admin battle creation, admin approvals of *their own* decisions) — the invariant in `create_battle` still applies; admin panels are not player benefit paths.
- **Bank deposit/transfer between own regions**, **mint**, **guild hand-in** — one character's own money.

### Risks
- Legacy rows: existing squads, house residents/guests/heirs, active escorts, crews, pending trades/invitations/lobbies made of one account. Use-time checks (trade confirm, lobby start, duel accept, storage `_rights`, dungeon start) + a one-time cleanup migration cover them.
- FEAT-240 links accounts **after** interactions exist → the same use-time checks matter even more; FEAT-240 will re-run the cleanup for a linked group.
- Silent skipping of squadmates in auto-built rosters changes battle size without a message — acceptable (existing escorts/defenders are already skipped silently), but the attacking leader must still see a clear refusal when *he* is the conflicting one.
- Gate consumption: every account check must run **before** `_consume_action_gate` / `_consume_pvp_gate`, otherwise the player loses the post's gate on a refusal.

---

## 3. Architecture Decision (filled by Architect — in English)

### 3.1 Rule
Two characters are **the same account** iff both are player characters (`is_npc = 0`) and their **account keys** are equal and not NULL. FEAT-239: key = `characters.user_id`. FEAT-240 will widen the key to the moderator-linked account group — only the key function changes, no call site.

- NPCs, mobs, unlinked characters: key = NULL → never "same account" → every NPC/mob path keeps working untouched.
- Admin / moderator **player** characters follow the rule like everyone (no exemption). Admin tools that are not player interactions are not touched; `crud.create_battle` invariant applies even to `POST /battles/` (`battles:manage`) — see Q3.
- The same character (`a == b`) is not "same account" for this helper — existing self-checks («Нельзя … самому себе») stay first and keep their texts.

### 3.2 Shared helper — one contract, mirrored per service (the `activity_lock.py` pattern)
Services do not share Python code; the established pattern is a small mirrored module reading the shared DB (`activity_lock.py` exists in battle/character/inventory/locations). **FEAT-238 §3.10 already fixes the name and the locations-service version**: `locations-service/app/account_links.py` with `characters_share_account(session, a, b)`, `same_account_character_ids(session, character_id, candidate_ids)` and `SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"`. FEAT-239 **reuses it** (if FEAT-238 has not landed yet, task 1 creates it with exactly that contract) and mirrors it as `account_links.py` in battle-service (async), inventory-service, character-service, party-service (sync). dungeon-service needs no module (it already has each member's `user_id` from the character profile).

Contract (sync shown; async = same names with `await session.execute`). The two FEAT-238 functions + three additions:
```python
SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"       # generic / UI text (FEAT-238)

def account_key(user_id, is_npc) -> Optional[int]:        # pure; the FEAT-240 seam
    return int(user_id) if user_id is not None and not is_npc else None

def account_keys(db, character_ids) -> Dict[int, Optional[int]]:
    # ONE query: SELECT id, user_id, is_npc FROM characters WHERE id IN :ids (expanding bindparam); missing -> None

def characters_share_account(db, a: int, b: int) -> bool              # FEAT-238: a != b, keys equal, not None
def same_account_character_ids(db, character_id, candidate_ids) -> Set[int]   # FEAT-238: batch

def drop_conflicting(db, candidates: List[int], against: List[int]) -> List[int]
    # keeps order; removes candidates whose key is among `against`'s keys or repeats an earlier candidate's key
```
FEAT-238's `characters_share_account` checks only `user_id`; task 1 adds the `is_npc = 0` condition via `account_key` (NPCs have NULL `user_id` anyway — no behaviour change, but the rule is explicit). Call sites that already hold `user_id` + `is_npc` call `account_key(...)` directly instead of re-querying (keeps the FEAT-240 seam). Module header: "FEAT-239; FEAT-240 will make `account_keys` map user_id → link group with one extra query".

**HTTP status:** FEAT-238 tests expect **403** for a same-account target. For consistency every FEAT-239 refusal in 3.3 is **403** (forbidden by rule; FEAT-237 gate refusals are 403 too), except the `create_battle` safety net and the admin approvals (409, a state conflict). Existing self-checks keep their 400s.

### 3.3 Error texts (Russian, HTTP 403 unless noted — see 3.2; constants in each service)
| Context | Text |
|---|---|
| Trade propose / confirm | «Нельзя обмениваться со своим персонажем» |
| Auction bid / buyout | «Нельзя покупать лот своего персонажа» |
| Bank send | «Нельзя переводить деньги своему персонажу» |
| Loot pickup | «Нельзя подобрать вещь, оставленную своим персонажем» |
| House resident / guest | «Нельзя поселить или пригласить своего персонажа» |
| House buy | «Нельзя купить дом у своего персонажа» |
| Own-ship ticket / crew | «Нельзя плыть на корабле своего персонажа» |
| Law bail (if Q1 = block) | «Нельзя вносить залог за своего персонажа» |
| Duel / lobby / attack / join battle / raid / customs / boarding | «Нельзя сражаться со своим персонажем» (join battle on the same team: «Нельзя вступить в бой, где участвует ваш персонаж») |
| Squad invite / accept / dungeon run / escort | «Нельзя быть в одном отряде со своим персонажем» (escort: «Этот караван уже охраняет ваш персонаж») |
| Gate target (composer) for trade/duel/pvp/party_invite | «Нельзя выбрать своего персонажа» |
| Skill gate heal target (FEAT-238) | «Нельзя лечить и восстанавливать своего персонажа» |
| `create_battle` safety net (should be unreachable) | 409 «Нельзя сражаться со своим персонажем» |

### 3.4 Per service

**locations-service** (`account_links.py`, async — FEAT-238)
- `crud.validate_character_gate_targets` (crud.py:224): add `user_id` to the existing single query and pass the author's key; a player-type target (trade/duel/pvp/party_invite) of the author's account → 403 «Нельзя выбрать своего персонажа». Runs in both post paths and the edit/new-gates branch — so own alts can never get a gate in the first place.
- Export `account_links.characters_share_account` — FEAT-238 calls it for the heal/restore target.
- Loot pickup (main.py:2679): if `dropped_by_character_id` is set, ≠ picker and same account → 403.
- Houses: `add_resident` (1623) and `invite_guest` (3111) — they already read `is_npc, user_id` of the target; compare with the owner's key → 403. `buy_listed_house` (2376): buyer vs `owner_character_id` → 403 before the transfer.
- Migration (next free number at implementation time, `080` is taken by FEAT-238 `080_post_skill_uses` → likely `081_same_account_cleanup`, revision id ≤ 32 chars, idempotent, no-op downgrade): delete `house_residents` / `house_guests` rows whose character has the house owner's `user_id`; NULL `houses.heir_character_id` when the heir has the owner's `user_id`.

**inventory-service** (`account_links.py`, sync)
- `trade_propose`: after the self check and target lookup, **before** `_has_action_gate` → 403. `trade_confirm`: re-check initiator↔target → 403 and cancel the offer (status `cancelled`, items/gold untouched since nothing moved yet).
- `place_bid` / `execute_buyout`: next to the existing `seller_character_id == data.character_id` checks → same account → 403.
- `house_storage._rights`: when the character is a resident (not the owner) and is the owner's account → `can_put = can_take = False` (use-time guard for legacy/FEAT-240).

**battle-service** (`account_links.py`, async)
- `crud.create_battle`: compute keys of all `player_ids`; any key present on two different teams → raise `SameAccountConflict` (new exception in crud); `_assemble_battle` callers and the duel accept map it to 409 with the safety-net text. Same-team duplicates are **not** rejected here (sea monster raid etc. are server-forced).
- `send_pvp_invitation`: initiator↔target before the duplicate check / gate consume → 403. Accept branch: re-check → 403 and mark the invitation `cancelled`. `_pvp_side_roster`: team 1 roster built after team 0; drop team-1 squadmates whose key is in team 0, then drop team-0 squadmates whose key is in team 1 (initiator/target themselves never dropped — they were checked).
- `pvp_forced_request`: before `_consume_pvp_gate` → 403; `admin_approve_pvp_request`: re-check → 409 «Нельзя сражаться со своим персонажем» (the request is rejected).
- Lobby: `invite_to_party` — target key equal to any non-declined member's key → 403 **before** consuming the gate; `respond_to_party` accept → re-check (excluding self) → 403; `start_party_battle` — accepted members' keys unique → else 403.
- `create_join_request`: any participant of the battle (either team) with the requester's key → 403; `admin_approve_join_request` → re-check → 409 and reject the request.
- `/internal/caravan-raid`, `/internal/customs-fight`, `/internal/sea-boarding`: before assembling, `drop_conflicting(attacker-side auto-pulled members, against=defender side)`; if the **leader** conflicts → 409 «Нельзя сражаться со своим персонажем» (character-service maps it, see below).

**character-service** (`account_links.py`, sync)
- `economy_bank_crud._recipient` (l.714): after the self check → `EconomyApiError(403, …)`.
- `caravan_escort_crud.hire` (l.495): another active escort of this caravan with the hirer's key → 409 «Этот караван уже охраняет ваш персонаж».
- `caravan_raid_crud.begin_raid` (l.278): raid leader's key equals any active escort's key → refuse before spawning guards (no leftovers). (Squadmates are dropped in battle-service.) Customs officer inspect/fight: same leader check where the caravan's escorts are known (`customs_crud`), else rely on battle-service 409.
- `sea_owned.buy_owned_ticket` (793) and `join_crew` (837): character key == ship owner's key → SeaError 403.
- `sea_boarding.target_refusal` (l.221) / `begin_boarding`: victim ship owner same account as the attacker → refusal text «Нельзя сражаться со своим персонажем».
- `law_crud.bail_other` (l.1261): per Q1 default — prisoner same account as payer → 403; update the docstring (supersedes FEAT-198 decision 6).

**party-service** (`account_links.py`, sync)
- `invite_member`: target key equals any committed member's key → 403 **before** `_has_action_gate`. `respond_invite` (accept): re-check against accepted members → 403 and delete the invite.
- Migration `002_same_account_cleanup` (party-service; revision id ≤ 32 chars): for each party, keep the leader / earliest accepted row per `user_id`, delete the other rows of the same `user_id` (invited rows first). Idempotent; no-op downgrade. (Pre-beta: data loss acceptable per owner policy.)

**dungeon-service**
- `gameplay.start_run` (l.1025), party branch: member profiles are already fetched — duplicate `user_id` among members → 409 «Нельзя быть в одном отряде со своим персонажем».

### 3.5 Frontend
- New `src/utils/sameAccount.ts`: `isOwnAccount(targetUserId: number | null | undefined, myUserId: number | null): boolean` (false when either is null).
- `PlayerActionsMenu.tsx`: when the target `Player.user_id === user.id`, every interaction item (Обмен, Вызов на бой ×2, Напасть, Пригласить в отряд) is rendered disabled with the hint «Нельзя со своим персонажем» (takes precedence over the FEAT-237 gate hint). Profile / message items stay active.
- `LocationPage.tsx` `gateOptions` → `PostActionsPicker`: own-account players stay in the target lists of trade/duel/pvp/party_invite but disabled with the same hint (and later FEAT-238's heal target list). Requires a `disabled`/`hint` field on picker targets.
- `PartyLobbyModal.tsx`, `PartyTab.tsx` (if they list candidates): own-account candidates disabled with the hint.
- Everything else (auction detail, bank send by name, house residents/guests/buy, loot pickup, own ship ticket/crew, escort hire, bail): show the server's 400/409 text in the existing toast — verify each surfaces `detail`. Auction detail may additionally disable bid/buyout when `seller_character_id` equals the active character (already) — no extra data available for other own characters; server text is enough.
- Tailwind only, TS, no `React.FC`, 360px — only touched components.

### 3.6 Security / consistency
- Server is authoritative; UI states are hints only.
- All checks are read-only selects on indexed `characters.id`; no new endpoints, no new permissions, no nginx changes.
- Order rule: account checks run before any gate consumption, gold movement or stock take.
- No information leak: the refusals only ever concern the caller's own characters (FEAT-240 may choose a neutral text for linked accounts — the key function can return the reason later).

### 3.7 DB changes
- locations-service: data-only cleanup migration (residents/guests/heirs).
- party-service: data-only cleanup migration (`002_…`).
- No schema changes.

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Start after FEAT-237 stage 3 is merged (its gate checks are the anchor points). Tasks 1–6 are independent (∥).

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 ∥ | locations-service: `account_links.py` (async, contract 3.2; reuse FEAT-238 module, add `account_key`/`account_keys`/`drop_conflicting`); gate target own-account rejection in `validate_character_gate_targets`; loot pickup; houses resident/guest/buy; cleanup migration (next free number). | Backend Developer | DONE | `locations-service/app/account_links.py` (reuse from FEAT-238 or create), `app/crud.py`, `app/main.py`, `app/houses.py`, `app/alembic/versions/0NN_same_account_cleanup.py` | FEAT-237 st.3 | Post with `trade→own alt` → 403; alt cannot pick up dropper's loot, dropper can; resident/guest/buy of own alt → 403; migration upgrade/downgrade clean; py_compile. |
| 2 ∥ | inventory-service: `account_links.py` (sync); trade propose (before gate) + confirm; auction bid/buyout; `house_storage._rights` use-time guard. | Backend Developer | DONE | `inventory-service/app/account_links.py`, `app/main.py`, `app/crud.py`, `app/house_storage.py` | FEAT-237 st.3 | 403 texts per 3.3; gate not queried on refusal; a legacy same-account resident cannot put/take. |
| 3 ∥ | battle-service: `account_links.py`; `create_battle` invariant + 409 mapping; duel invite/accept + roster drop; forced-request + approval; lobby invite/accept/start; join-request + approval; internal raid/customs/boarding attacker-side drop + leader refusal. | Backend Developer | DONE | `battle-service/app/account_links.py`, `app/crud.py`, `app/main.py` | FEAT-237 st.3 | Gates not consumed on refusal; NPC/mob battles unaffected; squadmate conflicts silently dropped; sea monster raid with two alts on deck still starts. |
| 4 ∥ | character-service: `account_links.py`; bank send; escort hire; raid leader vs escorts; customs leader check; own-ship ticket + crew; boarding target owner; law bail (Q1 default). | Backend Developer | DONE | `character-service/app/account_links.py`, `economy_bank_crud.py`, `caravan_escort_crud.py`, `caravan_raid_crud.py`, `customs_crud.py`, `sea_owned.py`, `sea_boarding.py`, `law_crud.py` | — | Each path → 403 (409 where 3.3 says) with the 3.3 text; no ledger row, no spawned guards left on refusal. |
| 5 ∥ | party-service: `account_links.py`; invite (before gate) + accept; cleanup migration `002_same_account_cleanup`. dungeon-service: `start_run` duplicate-account refusal. | Backend Developer | DONE | `party-service/app/account_links.py`, `app/main.py`, `app/alembic/versions/002_same_account_cleanup.py`, `dungeon-service/app/gameplay.py` | FEAT-237 st.3 | Invite/accept own alt → 403; legacy duplicates removed (leader kept); party run with legacy duplicates → 409. |
| 6 ∥ | Frontend: `utils/sameAccount.ts`; disabled + hint in `PlayerActionsMenu`, `PostActionsPicker` targets (via `LocationPage` gateOptions), `PartyLobbyModal`/`PartyTab` candidates; verify server `detail` is toasted in auction, bank send, houses, loot, ship, escort, bail UIs. | Frontend Developer | DONE | `utils/sameAccount.ts` (new), `PlayerActionsMenu.tsx`, `LocationPage.tsx`, `PostActionsPicker/PostActionsPicker.tsx`, `PartyLobbyModal.tsx`, `ProfilePage/PartyTab/PartyTab.tsx` (+ any toast fix) | contracts 3.3 | tsc + build pass; own alt shows disabled items with «Нельзя со своим персонажем»; 360px OK. |
| 7 | QA: pure tests for `account_key`/`characters_share_account`/`drop_conflicting` (each service copy); per-path tests: same account refused, different accounts OK, NPC/mob (user_id NULL) never refused, unlinked character not refused, gate NOT consumed on refusal (battle/party/inventory), legacy-row use-time guards (trade confirm, storage rights, lobby start, duel accept, dungeon run), migrations idempotent. Security: foreign character id, target = self keeps old text. | QA Test | DONE | `*/tests/test_account_links*.py` (locations: extend FEAT-238 `test_account_links.py`) in locations, inventory, battle, character, party, dungeon (+ updates of tests whose fixtures put two characters of one user against each other) | 1–5 | pytest green in all six services. |
| 8 | Docs: `docs/services/*.md` sections for the rule; `docs/ISSUES.md` untouched unless bugs found. | Backend Developer | DONE | `docs/services/{locations,inventory,battle,character,party,dungeon}-service.md` | 1–5 | Each touched service documents the rule and texts. |
| 9 | Review + live: two characters of one test account + one of another account on one location: trade/duel/attack/lobby/squad/join battle/loot/house/bank send/auction blocked with Russian text and disabled UI; same flows between different accounts still work; mob/NPC attacks unaffected. | Reviewer | DONE | all | 1–8 | PASS with automated checks + live verification. |

### 4.1 Implementation notes (Backend + Frontend Developer, 2026-12-16)
- `account_links.py` with the 3.2 contract in locations (async, extended FEAT-238 module — `characters_share_account` now goes through `account_key`, i.e. `is_npc = 0`), battle (async), inventory / character / party (sync). dungeon-service: `gameplay._account_key(profile)`.
- Paths covered exactly as 3.4 (trade propose/confirm, auction bid/buyout, storage rights, gate targets, loot pickup, house resident/guest/buy, bank send, escort hire, raid leader, customs officer, own-ship ticket/crew, boarding target, bail, duel invite/accept + roster drop, forced request + approval, lobby invite/accept/start, join request + approval, internal raid/customs leader refusal + squadmate drop, boarding attacker drop, `create_battle` invariant, squad invite/accept, dungeon party run).
- `crud.SameAccountConflict` is an `HTTPException(409)` subclass, so every `_assemble_battle` caller (and the duel accept) maps it without extra code.
- Migrations: locations `081_same_account_cleanup` (residents + their rooms, guests, heirs), party `002_same_account_cleanup` (keeps leader, else earliest accepted). Both data-only, idempotent, no-op downgrade; applied + downgrade/upgrade checked on the local MySQL.
- Frontend: `utils/sameAccount.ts`; post picker (`GateOption.disabledHint`, own-account players greyed «Нельзя со своим персонажем»), `PartyLobbyModal`, ProfilePage `InviteFromLocationPanel` (disabled + hint). `PlayerActionsMenu` was already not rendered for own-account players (PlayersSection / PostCard compare `user_id`). Other refusals show the server `detail` in the existing toasts.

### Open questions for the owner (defaults applied if no answer)
- **Q1. Залог за своего персонажа.** FEAT-198 (решение 6) прямо разрешил платить залог за своих. Новое правило «без выгоды» его отменяет? → **По умолчанию: запретить.**
- **Q2. Совместный бой против мобов** (вступить в бой своего персонажа на его стороне, два своих персонажа охраняют один караван, свой персонаж в команде своего корабля). → **По умолчанию: запретить** (это то же «быть в одном отряде»). Морской бой с чудищами, куда сервер сам ставит всех на палубе, — не трогаем.
- **Q3. Админы/модераторы.** Их игровые персонажи подчиняются правилу; даже админское создание боя не ставит двух персонажей одного аккаунта друг против друга. → **По умолчанию: без исключений.**
- **Q4. Гости дома и покупка дома у своего персонажа** — тоже запрещаем? → **По умолчанию: да** (и жильцы, и гости, и наследник, и покупка).
- **Q5. Чистка старых данных** (отряды, жильцы/гости/наследники из персонажей одного аккаунта) — удалить миграцией? → **По умолчанию: да** (до беты потеря таких связей допустима).
- **Q6. Лайки постов своего персонажа** — не трогаем (ни на что не влияют). → **По умолчанию: не запрещать.**

---

## 5. Review (filled by Reviewer — in English)

**Verdict: PASS** (2026-12-16, with two small fixes applied by the Reviewer).

### Scope checked
- Owner list «запрещаем всё» vs code: trade propose/confirm, auction bid/buyout, bank send, loot pickup, house resident/guest/buy (+ heir via residents, storage `_rights` use-time), own-ship ticket/crew, bail, escort hire, raid leader / customs officer vs escorts, boarding target owner + attacker drop, duel invite/accept + squad roster drop, forced attack request/approval, lobby invite/accept/start, join request/approval, `create_battle` cross-team invariant, squad invite/accept, dungeon party run, gate targets in posts (trade/duel/pvp/party_invite). Skill-gate heal = FEAT-238 (live). All present.
- Extra path hunt: no mail / gift / guild storage / player-to-player caravan contracts exist (ledger op types: only trade, auction_*, bank_transfer, house_resale, sea_owner_* move gold between characters — all covered). Guild orders and caravans are NPC economy. Party-service has no other add-member path (create = leader only). Dungeon: only `party-run` assembles several characters. Battle internal endpoints dungeon/dialogue/guard/sea-raid have NPC opponents or same-team only.
- Correctness: NPC/mob/unlinked → key None everywhere (`account_key` checks `is_npc`); same-team duplicates allowed in `create_battle` (sea raid); every refusal sits before gate consumption / money movement (trade before `_has_action_gate`, duel/forced before `_consume_*`, lobby before consume, raid/customs before gate/spawn, house buy before transfer, bank in `_recipient`); use-time re-checks cancel/reject rows with valid enum values (`cancelled` trade/pvp invite, `rejected` join request); 403 for rule refusals, 409 for `create_battle` safety net, admin approvals, escort, raid/customs/dungeon — matches 3.3. No admin exemption.
- Migrations: locations `081_same_account_cleanup` (down 080_post_skill_uses), party `002_same_account_cleanup` (down 001_initial_party); ids 24 chars; single heads (`alembic heads`), applied locally; data-only, idempotent (derived tables for MySQL self-reference), no-op downgrade.
- Frontend: TS only, Tailwind only, no React.FC, server `detail` surfaces in existing toasts; `user_id` really comes from `/characters/by_location` and `location.players`.

### Fixes by Reviewer
1. `InviteFromLocationPanel.tsx`: at 360px the hint «Нельзя со своим персонажем» sat in the narrow name column with `break-words` and broke mid-word into 5 lines. Moved to a full-width line under the row (`flex-wrap` + `basis-full`). Re-checked live at 360px (no horizontal scroll, one line).
2. Battle test collection-order coupling: `test_same_account_feat239.py` must sort after `test_redis_state.py` (importing the `test_gated_interactions` harness earlier swaps `motor`/`aioredis`/`tasks` in `sys.modules` — verified: a copy named `test_aa_*.py` makes 28 tests in test_battle_fixes / test_join_requests / test_pvp_* / test_redis_state fail). Root cause is pre-existing in the harness, not cheap to fix now → documented in the test docstring and added to `docs/ISSUES.md` (LOW) with the proper fix (monkeypatch-scoped module stubs).

### Automated Check Results
- [x] `py_compile` (all changed .py) — PASS
- [x] pytest (in containers, `INTERNAL_SERVICE_TOKEN` unset like CI): battle 2503 passed/10 skipped; character 11607 passed/2 skipped (no flaky failure this run); inventory 2759 passed/1 skipped; locations 5680 passed/9 skipped; party 94 passed; dungeon 952 tests, 0 failures, 1 skipped (junit; the suite ends with `os._exit`, so no summary line) — PASS
- [x] CI matrix contains party-service and dungeon-service — yes
- [x] `npx tsc --noEmit` — PASS (0 errors, re-run after the fix)
- [x] `npm run build` (vite build) — PASS
- [x] `docker compose config` — PASS
- [x] Live (Chrome, localhost, admin account chars 761/763/764 + other accounts 14/27 on location 197) — PASS

### Live verification
- Own account: trade propose → 403 «Нельзя обмениваться со своим персонажем»; duel invite → 403 «Нельзя сражаться со своим персонажем»; forced attack → 403 same; post with «Обмен»/«Пригласить в отряд» gate on own char → 403 «Нельзя выбрать своего персонажа»; squad invite → 403 «Нельзя быть в одном отряде со своим персонажем»; lobby invite own team → 403 «…в одном отряде…», other team → 403 «Нельзя сражаться…».
- Other account: the same calls pass the account check and stop at the FEAT-237 gate («Нужен пост с действием …») — i.e. not blocked by FEAT-239.
- UI: post picker «Обмен» lists own chars greyed with «· Нельзя со своим персонажем» (disabled, title); profile → Отряд → «Пригласить с локации»: own chars' «Позвать» disabled with hint; zero console errors.
- Cleanup: test squad 9404 disbanded, lobby 6 left and its rows deleted; no posts/trades/invitations created.

### Notes / risks for deploy
- Prod migrations will delete: `house_residents` (+ their `house_resident_rooms`) and `house_guests` rows where the member is another player character of the house owner's account; NULL `houses.heir_character_id` pointing at the owner's own account; in `party_members` every extra row of one account in one squad (leader kept, else earliest accepted, else earliest invited). Count is unknown without prod access (local DB is already migrated).
- Not cleaned by migration (use-time only): legacy duplicate escorts of one account on one caravan, own-ship crew/tickets already bought, pending duel invitations / lobbies / join requests (all re-checked at accept/start/approve).
- Escort hire check is read-then-insert (two simultaneous hires by two own chars could both pass) — negligible.
- PartyLobbyModal own-account greying verified by code only (lobby invitable list hidden on this location without battles); server refusal verified live.

## 6. Logging
[LOG] 2026-12-16 — PM: фича создана по решениям владельца; старт после FEAT-237 этап 3.
[LOG] 2026-12-16 — Analyst/Architect: проанализированы все пути передачи вещей/денег, боёв и отрядов между персонажами одного аккаунта (6 сервисов + фронт); найдено 12 путей передачи (обмен, аукцион, банковский перевод, лут на локации, жильцы/гости/наследник/продажа дома, билет на свой корабль, залог), 12 боевых и 8 «отрядных»; общий модуль account_links.py (контракт из FEAT-238, зеркала в battle/inventory/character/party по образцу activity_lock), 9 задач, 6 вопросов владельцу с решениями по умолчанию; почты, подарков и гильдейских складов в коде нет
[LOG] 2026-12-16 — Backend/Frontend Developer: account_links.py в 5 сервисах, все пути из раздела 3.4 закрыты (403/409 с русскими текстами, проверки до списания гейтов и денег); миграции locations 081 и party 002 (чистка жильцов/гостей/наследников и дублей в отрядах) применены локально; фронт — свои персонажи серые с подсказкой в выборе целей поста, лобби и приглашении в отряд
[LOG] 2026-12-16 — Backend/Frontend Developer: тесты FEAT-239 во всех 6 сервисах, подогнаны старые фикстуры (is_npc в SQLite, моки create_battle); живая проверка на localhost: обмен/дуэль/нападение/отряд со своим — отказ, с чужим — проходит до гейта, обмен с чужим по посту — создан (201) и отменён; пост с гейтом «Обмен» на своего — 403; банковский перевод проверен функцией на живой БД (банкира локально нет); тестовые данные удалены. Статус REVIEW
[LOG] 2026-12-16 — Reviewer: проверены все пути из решения «запрещаем всё» и поиск пропущенных (почты/подарков/гильдейских складов нет); миграции locations 081 и party 002 — одна голова, id ≤ 32, только данные
[LOG] 2026-12-16 — Reviewer: тесты без INTERNAL_SERVICE_TOKEN (как в CI): battle 2503, character 11607, inventory 2759, locations 5680, party 94, dungeon 952 — всё зелёное; tsc и сборка фронта — ок
[LOG] 2026-12-16 — Reviewer: живая проверка на localhost — обмен/дуэль/нападение/пост с гейтом/отряд/лобби со своим персонажем отклоняются с русским текстом, с чужим доходят до проверки гейта; свои персонажи серые в выборе целей и в «Пригласить с локации»; ошибок в консоли нет; тестовые отряд и лобби удалены
[LOG] 2026-12-16 — Reviewer: исправлено — подсказка «Нельзя со своим персонажем» в «Пригласить с локации» ломалась по буквам на 360px (вынесена отдельной строкой); зависимость тестов battle-service от порядка сбора задокументирована, добавлена в ISSUES.md (LOW)
[LOG] 2026-12-16 — Reviewer: вердикт PASS
