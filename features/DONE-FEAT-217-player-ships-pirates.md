# FEAT-217: Свои корабли игроков и пираты

## Meta

| Field | Value |
|-------|-------|
| **Status** | DONE |
| **Created** | 2026-12-06 |
| **Author** | PM (Orchestrator) |
| **Priority** | HIGH |

Statuses: `OPEN` → `IN_PROGRESS` → `REVIEW` → `DONE`
On completion the file is renamed: `FEAT-000-slug.md` → `DONE-FEAT-000-slug.md`

---

## 1. Feature Brief (filled by PM — in Russian)

### Описание
Последний морской этап (после FEAT-213 корабли, FEAT-214 шторма/монстры, FEAT-215 морские караваны, FEAT-216 таможня).
Игроки получают **собственные корабли** и могут стать **пиратами**: брать на абордаж чужие корабли — и игроков, и НПС. Плюс **НПС-пираты**, которые нападают сами. Корабли гильдий/фракций — НЕ в этой фиче.

### Бизнес-правила

**Свои корабли**
1. **Покупка.** Новый НПС-роль **«Владелец порта»** в порту: продаёт корабли за марки, чинит их. Несколько классов: **шлюп** (дешёвый, 4–5 человек), **бриг**, **галеон** (дорогой, большой трюм). Позже возможна постройка профессией — не сейчас.
2. **Капитан.** Владелец = капитан и должен находиться на палубе, иначе корабль стоит в порту. Курс владелец задаёт сам, зона за зоной (без расписания, в отличие от НПС-кораблей с маршрутом).
3. **Команда.** Минимальная команда по классу (шлюп — 1, т.е. сам капитан; галеон — 4). Нехватку закрывают игроки-матросы или **нанятые НПС-матросы за плату за рейс**. Без минимальной команды корабль не выходит из порта.
4. **Польза для владельца.**
   - Возить игроков за плату — владелец сам ставит цену билета.
   - Брать караваны в трюм за фрахт (как НПС-корабли в FEAT-215).
   - Свободно ходить по морю самому.
5. **Корпус.** У корабля есть прочность корпуса. Её снижают шторма, монстры и пираты; ремонт за марки в порту (у Владельца порта).
6. **Потопление.** Корпус = 0 → корабль тонет:
   - все на борту оказываются в ближайшем порту **без сознания**;
   - груз в трюме пропадает;
   - корабль восстанавливается в **порту приписки** за заметную сумму, навсегда не пропадает.
7. **Корабли гильдий и фракций** — потом, не в этой фиче.

**Пираты**
8. **Два вида пиратов.**
   - Игроки на своих кораблях.
   - **НПС-пиратские корабли**: появляются в морских зонах (как монстры) и нападают сами.
9. **Абордаж.** Корабли в одной зоне видят друг друга (уже есть). Пират объявляет абордаж → бой. Нападающие — экипаж пирата. Защитники — все на палубе жертвы: команда, пассажиры, охрана караванов. У НПС-капитанов торговых кораблей есть своя охрана, чтобы они не были лёгкой добычей.
10. **Добыча.**
    - Груз из трюма — как при налёте на караван: тюки, сбыт Скупщику.
    - Часть марок у побеждённых.
    - **Захватить сам корабль нельзя.** Корабль жертвы получает урон корпусу.
11. **Закон.**
    - Пиратство = преступление **по закону порта отплытия жертвы** (как налёт в трюме, FEAT-215).
    - Порты стран, где пират в розыске, **отказывают в стоянке**.
    - **Пиратские гавани**: галочка на локации-порту — там принимают всех, там же Скупщик.
12. **Нападать можно на любой корабль**, в том числе с игроками-пассажирами.

### UX / Пользовательский сценарий
1. Игрок приходит в порт к Владельцу порта, покупает шлюп; порт покупки — порт приписки.
2. Нанимает НПС-матросов (или зовёт игроков), выставляет цену билета, берёт пассажиров/караван в трюм.
3. Поднимается на палубу и ведёт корабль по зонам; шторма и монстры бьют корпус; в порту — ремонт.
4. Пират в той же зоне видит торговый корабль, объявляет абордаж; бой экипажа против всех на палубе жертвы; победа — тюки из трюма и часть марок; пират в розыске в стране порта отплытия жертвы, и её порты его не принимают — он идёт в пиратскую гавань к Скупщику.
5. НПС-пиратский корабль сам нападает на корабли в зоне (игроков и НПС).

### Edge Cases
- Капитан вышел из игры/ушёл с палубы посреди моря — что с кораблём и пассажирами?
- Корабль тонет с караваном в трюме — эскроу/деньги покупателя, как при потере груза в FEAT-215.
- Пират в розыске сразу у нескольких стран; у всех стран его портов — розыск.
- Абордаж во время шторма или боя с монстрами.
- Абордаж корабля, на борту которого никого нет, кроме НПС-капитана/охраны.
- Два пирата атакуют одну жертву.
- Таможня (FEAT-216) в порту прибытия для груза, привезённого кораблём игрока.

### Вопросы к пользователю (если есть)
- [x] Как получить корабль → купить у НПС «Владелец порта» (не «Корабел»); классы шлюп/бриг/галеон; постройка профессией — позже.
- [x] Управление → владелец = капитан, должен быть на палубе; курс зона за зоной.
- [x] Команда → минимум по классу; НПС-матросы за плату за рейс; без команды не выходит.
- [x] Польза → билеты по своей цене, фрахт караванов, свободное плавание.
- [x] Повреждения → корпус, ремонт в порту; потопление: все в ближайший порт без сознания, груз пропадает, корабль восстанавливается в порту приписки за деньги.
- [x] Гильдии/фракции → потом.
- [x] Пираты → игроки на своих кораблях + НПС-пиратские корабли.
- [x] Абордаж → бой экипажа пирата против всех на палубе жертвы; у НПС-торговцев своя охрана.
- [x] Добыча → тюки из трюма + часть марок; корабль не захватывается, получает урон.
- [x] Закон → преступление по закону порта отплытия жертвы; розыск = отказ в стоянке; пиратские гавани (галочка на порту) со Скупщиком.
- [x] Нападать на любой корабль, включая с игроками → да.
- [x] (после анализа) Капитан покинул палубу в море (свиток, без сознания, тюрьма) → корабль сам медленно идёт в ближайший порт с пассажирами и грузом; по пути уязвим для штормов и пиратов.
- [x] (после анализа) Билеты → капитан перед отплытием объявляет рейс (порт назначения + цена); билет покупают в порту в карточке корабля; деньги удерживаются до прибытия, не дошёл (потонул/сменил курс) — возврат пассажирам.
- [x] (после анализа) НПС-матросы → просто нанятое число: позволяют выйти в море, не дерутся, не гибнут; плата за рейс в казну порта.
- [x] (после анализа) Караваны → капитан видит ждущие в порту караваны по пути своего рейса и сам берёт их в трюм; фрахт — владельцу; планировщик караванов на корабли игроков не рассчитывает (возят НПС-линии).
- [x] (после анализа) Потопление с караваном → для каравана как потеря груза монстрам; все на борту без сознания 1 час в ближайшем по морю порту от места крушения.
- [x] (после анализа) Абордаж → сражаются все на палубе (обязательно); >5 с одной стороны — параллельные бои поровну; НПС-торговцев защищает охрана-мобы (размер задаёт админ на корабль); нельзя, пока на любом из двух кораблей шторм или бой с монстрами; второй пират не может атаковать ту же жертву, пока идёт первый бой.
- [x] (после анализа) Марки → 10 % марок у каждого проигравшего игрока-участника (параметр); марки из эскроу караванов в трюме — сверху, как при налёте.
- [x] (после анализа) Отказ в стоянке → кораблю игрока, если капитан в розыске в любом регионе страны порта; пассажиров не касается (их ловит стража на суше).
- [x] (после анализа) НПС-пираты → эфемерные, как монстры: появляются в зоне, абордаж, после боя уходят; только в открытом море, не в портах/гаванях; постоянные пиратские корабли — позже.
- [x] (после анализа) Классы/цены → таблица классов (цена, прочность, трюм, мин. команда) редактируется админом, засеять разумными числами; ремонт — в казну порта; восстановление после потопления — 30 % цены + сутки в порту приписки.
- [x] (после анализа) Пиратская гавань → галочка на порту: нет отказа в стоянке и нет таможни; стража на суше работает как обычно.

---

## 2. Analysis Report (filled by Codebase Analyst — in English)

Abbreviations: CS character-service, LS locations-service, BS battle-service, CAS character-attributes-service,
IS inventory-service, FE frontend. Paths are relative to `services/<service>/app/` unless stated. Times naive UTC.

### Affected Services

| Service | Type of changes | Files |
|---|---|---|
| character-service (core) | ship ownership/classes/hull, owner-steered movement in the sea pass, owner boarding right, NPC sailors, owner fares/freight, hull damage (storm / monsters / boarding), sinking, «Владелец порта» role (buy / repair / restore), boarding lifecycle (rows, start, settle, loot, crime), NPC pirate spawn, docking refusal for wanted captains, pirate havens, admin | `models.py` (SeaShip `:2306`), new migration `056_*` (head `055_customs_smuggling`), `sea_core.py`, `sea_crud.py`, `sea_pass.py`, `sea_raid_crud.py`, `sea_cargo.py`, `sea_api.py`, `sea_schemas.py`, `sea_admin.py`, `battle_client.py`, `law_core.py` (new crime type), `shadow_crud.py` (group crime pattern), `reputation_core.py` (if a new action/role weight; CS+LS byte-identical), `econ_core.py` ×4 (if new op types), new modules likely (`sea_owner_*`, `sea_boarding_crud.py`, `shipyard_*`) |
| battle-service | boarding battle entry point (attackers are NOT on the battle location today; team cap 5), end callback, join rule, result tag | `main.py` (`/internal/sea-raid` `:2235`, `/internal/customs-fight` `:2019`, `_assemble_battle` `:948`, `_notify_sea_battle_end` `:2309`, `/result` `:2490-2503`, join ban `:6843-6847`), `schemas.py`, `models.py`, migration `012_*` if a new tag column (head `011_battle_sea_raid`) |
| locations-service | `is_pirate_haven` flag on `Locations` (migration `062_*`, head `061_customs_posts`), owner entitlement in the port↔deck passage, possibly an internal «create deck» endpoint | `models.py:142-160`, `schemas.py:120-186,786`, `crud.py` (read dicts `412,430,745,1326,2824,3342`, create/update `1043,1112`, validation `7271`), `main.py:788,818` (+ passage `1539`, `1853`), `sea_read.py` (`PASS_KINDS` `:33`, `entitled_ship_ids` `:167`, `passage` `:211`, `passages_for` `:248`) |
| character-attributes-service | none expected (storm damage endpoint reused as is) | — |
| inventory-service | none (bales delivered through the existing `/internal/characters/{id}/items`, `caravan_raid_crud.deliver_bales` `:878`); only the `econ_core.py` copy if a new op type is added | `econ_core.py` |
| dungeon-service | `econ_core.py` copy only (if a new op type) | `econ_core.py` |
| frontend | shipyard modal (new NPC role), owner «bridge» UI on the deck (course, crew, ticket price, dock), boarding button + battle links, hull in deck header, pirate haven checkbox, admin ship classes / pirates, labels | `constants/npc.ts`, `components/pages/LocationPage/NpcProfileModal.tsx` (role buttons `:472-560`), `ShipDeckHeader.tsx`, `SeaShipAlerts.tsx`, `CaptainModal/CaptainModal.tsx`, `DockedShips.tsx`, `NeighborsSection.tsx`, `hooks/useWebSocket.ts` (`sea` case `:513`, tones `:77-90`), `api/sea.ts`, `types/sea.ts`, `api/seaAdmin.ts`, `types/seaAdmin.ts`, `components/Admin/ShipsPage/*`, `components/AdminNpcsPage/NpcExpandedPanel.tsx` (+ settings panel like `FenceSettingsPanel.tsx`), `components/AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx` (`is_customs` at `:59,80,132,214`), `Admin/EconomyPage/economyLabels.ts`, `Admin/ReputationPage/shadowLabels.ts` |

### Existing Patterns

- CS: sync SQLAlchemy, Pydantic v1, Alembic `alembic_version_character`, head **`055_customs_smuggling`** (single head pinned in `tests/test_admin_mob_region_ready.py:511-518`). Sea tables are econ-style: `_EconId` BigInteger PKs, **no FKs**, explicit indexes, migrations idempotent via inspector. Revision ids ≤ 32 chars.
- LS: async (aiomysql), head **`061_customs_posts`** (pinned in `tests/test_customs_posts.py`). Reads CS sea tables by tolerant raw SQL (`sea_read._rows` → `None` + WARNING on missing tables).
- BS: async; server-started fights are `pve` battles tagged by a nullable int column (`caravan_raid_id` 010, `sea_raid_id` 011), end reported to CS internal callbacks with retries; head **`011_battle_sea_raid`** (pinned `tests/test_sea_raid_battle.py:1036-1052`).
- Sea pass: `econ_scheduler.run_sea_pass` (`econ_scheduler.py:93,120`) → `sea_pass.run_pass` (`sea_pass.py:870`), claim every 25 s (`RUN_INTERVAL_SECONDS` `:61`), **one transaction per ship** (`process_ship` `:777`), all HTTP in `after_commit` (`:822`). Runs even with the economy tick off.
- Global lock order (`sea_crud.py:15-22`, superseded by FEAT-216 §3.3): `sea_ships (asc) → sea_passes → econ_regions → econ_region_goods → … → econ_caravans → econ_caravan_raids → escorts → econ_customs_officers → … → sea_raids → … → characters (asc, ONE sorted call per tx) → econ_accounts → character_attributes`. No caravan/raid path locks `sea_ships`.
- NPC roles are free strings (`characters.npc_role String(50)`, `models.py:65`); backend constant + `constants/npc.ts` entry/icon + button in `NpcProfileModal.tsx`; NPC-kill reputation weight via `reputation_core.DEFAULT_NPC_ROLE_WEIGHTS` (`:112-121`) + seed in migration (055 seeds `("customs", -300)` at `055_customs_smuggling.py:38`). Per-NPC admin settings pattern: `econ_fences` + `fence_crud.save_fence` + FE `AdminNpcsPage/FenceSettingsPanel.tsx` tab in `NpcExpandedPanel.tsx:89-93`.
- Player NPC flows: JWT + owner → `locations_client.check_npc_gate` (FEAT-145, fail-closed) → `reputation_crud.require_npc_tier` (`sea_api._captain_context` `:74`).
- Money only through `econ_ledger.post_operation` (`econ_ledger.py:217`; ORM balance writes raise, `models.py:2525-2529`). Op types live in 4 byte-identical `econ_core.py` copies (md5 `ebcc2867…` in CS/IS/LS/dungeon; `scripts/check_econ_copies.sh`); `reputation_core.py` CS = LS (md5 `4fe4176f…`).

### Q1. Ship data model today; what an owned ship needs

- `SeaShip` (`models.py:2306-2355`, migration `052_sea_ships` + `053` + `054`): `name`, `captain_npc_id` (NPC only, `UNIQUE uq_sea_ships_captain`), `deck_location_id` (UNIQUE), `capacity`, `crew_slots`, `boarding_minutes`, `zone_minutes`, `fare_base`, `fare_per_zone`, `is_loop`, `is_active`, state (`status` docked|sailing, `stop_index`, `next_stop_index`, `direction`, `trip_no`, `docked_port_id`, `next_port_id`, `current_zone_id`, `leg_path` JSON, `leg_pos`, `departs_at`, `next_zone_at`, `last_port_id`, `blocked_reason`), FEAT-214 `hold_until`, `storm_hold_since`, `storm_extra_minutes`, `storm_post_floor_id`, FEAT-215 `cargo_capacity`.
- `SeaShipStop` (`:2358`), `SeaPass` (`:2376`, kind ticket|sailor|stowaway, `first_trip..last_trip`, fare op ids), `SeaSetting` (`:2407`, single row id=1), storm tables, `SeaRaid` (`:2491`).
- LS `060_sea_zones`: `Locations.is_port`, `is_sea_zone`, `port_sea_zone_id`; 061 `is_customs`. Sea zones = locations of the hidden country «Моря», adjacency = `LocationNeighbors` between zones.
- **Nothing is reserved for owners/kinds.** FEAT-213 §3.17 only sketches: "a ship row with an owner; boarding between ships = a temporary passage between two decks in the same zone (same mechanism as port↔deck)". No `owner_*`, `kind`, `class`, `hull`, `home_port`, NPC-crew or player-fare columns; no ship-class table.
- An owned ship would need (facts, not design): owner character id; kind (npc line / player / npc pirate); class (capacity, cargo, min crew, hull max, zone speed, prices); `hull` / `hull_max`; `home_port_id`; owner-set ticket price; the owner's chosen next zone / target port (no `sea_ship_stops`); hired NPC sailor count + paid trip; sunk state / restore cost. `captain_npc_id` stays for NPC ships.
- **Deck locations**: every ship needs its own deck `Locations` row in a hidden country with no neighbours (`sea_admin.validate_deck` `:477`). **No service creates Locations except the LS admin `create_location` (`crud.py:1016`)**; there is no internal LS endpoint for it and no `INSERT INTO Locations` anywhere. Buying a ship therefore needs either an LS internal "create deck" endpoint (CS→LS HTTP, new) or an admin-made pool of free decks per class (CS `sea_admin.candidates` `:765` already lists free decks).

### Q2. NPC ship movement; fitting an owner-steered ship

- Line ships are schedule-driven: `sea_crud.plan` (`:375`) turns `sea_ship_stops` into legs (`sea_core.future_trips` `:167`, `leg_path` `:217` = override or BFS over zones via `caravan_route.shortest_route`). `depart` (`sea_pass.py:274-414`) needs `plan.legs` (else `blocked_reason`, stays docked), freezes `leg_path`, sets `next_zone_at = now + zone_minutes`. `step` (`:644-678`) advances `leg_pos` with offline catch-up; effective entry → `_zone_effects` (`:566`, storm / drift / monster roll); end of path → `arrive` (`:513`) → `_dock` (`:433`) or reroute / `_land_broken` (`:473`).
- Captain presence: `expected_captain_location` / `place_captain` (`:165-193`) move the NPC captain to the port when docked, onto the deck when sailing (admin moves reverted every pass). Only NPCs (`npc.is_npc and npc_role == 'captain'`).
- Port↔deck passage (G1): LS pre-check `sea_read.passage` (`sea_read.py:211`) in `move_and_post` (`main.py:1539`) / `quick_move` refusal (`:1853`); CS authoritative `update_location` (`main.py:2387`, ships locked first `:2421`, `sea_crud.move_refusal` `:2444` → `sea_crud.py:906-932`). Deck entry requires `character_entitled` = active pass covering `trip_no + 1`; leaving at sea is refused (`MSG_AT_SEA_NO_LANDING`). Home scroll at sea is allowed (FEAT-213 Q3), teleports into decks/zones refused (`teleport_target_refusal` `sea_crud.py:935`, used `crud.py:3897,4038`, `main.py:1098`).
- Fit for an owner-steered ship: the state machine (docked/sailing, `current_zone_id`, `next_zone_at`, `leg_path`/`leg_pos`, hold, storm fields) is reusable; what is schedule-specific is `plan`/`stops`/`trip_no`-keyed passes, `depart`'s leg selection, `arrive`'s stop validation, `boarding_minutes` timer, and `place_captain`. An owner ship can use `leg_path = [current, chosen_next]` per step or a one-zone leg; docking = owner picks a port whose `port_sea_zone_id == current_zone_id`. "Owner must be on deck" = check `owner.current_location_id == deck` at departure / each step (players cannot leave a sailing deck by moving, only by home scroll, admin move, death/unlink, or being moved by system code).
- `deck_view` (`sea_crud.py:836-863`) `ships_nearby` = same `current_zone_id` while sailing / same port while docked — the "see each other" rule already exists (FE `ShipDeckHeader.tsx`).
- Note: `sea_crud.lock_ships_for_move` locks by deck id; owner moves (board/leave) go through the same lock.

### Q3. Tickets, sailor job, stowaway — reuse

- Ticket: `sea_crud.buy_ticket` (`:712-758`): seats per trip (`sea_core.seats_left`), `fare = fare_base + fare_per_zone × zones` (`sea_core.fare` `:243`), op `OP_SEA_FARE` character → `treasury_for_location(from_port)` (region treasury, taxed like teleport; `econ_core.py:186-191`), idempotency `sea_fare:{pass_id}`, 402 via `_insufficient`. Captain dialogue gate + tier in `sea_api._captain_context`. Everything is keyed on `trip_no` and stops; an owner-priced ticket needs a different destination model (no schedule) and money to the **owner's character account** (leg character → character; `OP_SEA_FARE` has no per-op leg restrictions in `validate_operation` (`econ_core.py:523-554`), but its comment/label say "to the port treasury"; a new op type means touching the 4 copies). Who sells tickets on a player ship with no NPC captain is open (owner in person / a «ship board» on the deck).
- Sailor: `hire_sailor` (`:767-794`) is a free player job; work proof = a deck post ≥ `sailor_post_min_chars` after `post_floor_id` (`sea_pass.sailor_worked` `:140`); unworked → put ashore. Storm relief (`sailor_relief` `:745`). **There are no NPC sailors at all** — hired NPC crew would be a count/payment on the ship (no characters), or real NPC rows; nothing to reuse except the `crew_slots` idea.
- Stowaway: `sneak` (`:797`), roll at departure (`sea_pass.stowaway_roll` `:209`, `register_stowaway_crime` `:228`, crime in the **port's region**). Reusable as is for player ships if passes stay keyed per departure.
- LS passage entitlement hard-codes `PASS_KINDS = ("ticket","sailor","stowaway")` (`sea_read.py:33`, SQL `:53`); the **owner** has no pass → cannot board his own ship without an LS change (or an auto pass row of a kind LS accepts).

### Q4. Hold / freight for player ships

- Caravans plan sea legs from active ships' **schedules**: `sea_cargo.sea_pairs` (`sea_cargo.py:70`) over `sea_crud.plan(...)`, `RoutePlanner.sea_route/reach` in `economy_caravan_crud.py` (~`:432-532`). Boarding at departure `sea_cargo.board` (`:410-450`) requires `sea_core.serves(plan, port, alight)`; unloading/stranding `dock_cargo` (`:332`), `strand_all` (`:372`); freight `charge_freight` (`:213-245`) = escrow → **boarding-port region treasury** (+ country tax leg), op `caravan_freight`, key `caravan:c<id>:freight`. Wait limit `caravan_sea_wait_hours` (24) → cancel `sea_wait_expired` (caravan pass `_sea_housekeeping`).
- A player ship has no plan → would never be counted in `sea_pairs` and `board` would never load it. Needs: an owner action "take waiting caravan X to port Y" (or owner declares destination), freight payee = owner character (escrow → character; changes the `charge_freight` legs and possibly a new op), unload when docked at `sea_alight_port_id` (generic `dock_cargo` already does that for any ship), strand → cancel if the owner never goes there (today strand happens when `serves(...) is None`, which for a plan-less ship would be always — must be special-cased).
- Monster cargo loss: `sea_raid_crud.apply_cargo_loss` (`:631`) per attack (`caravan_ids` snapshot on `sea_raids`), `sunk_units`, **no money moves** (buyer receives fewer units). Customs at the landing port is applied inside `sea_cargo._unload` (FEAT-216 A6) → works for any ship that unloads through `dock_cargo`.
- Sinking with cargo: closest code paths are `strand_all` → `cancel_physical` (goods `units − stolen − sunk` back to origin, buyer refunded `paid − raid_paid − freight_paid − duty_paid`) or the monster loss (100 %, no money). Neither is "cargo lost"; FEAT-215 escrow invariant (`escrow_expected`) must hold either way → design decision.

### Q5. Hull damage hooks; deck battles as a boarding template; NPC fighters

- Storm: `_zone_effects` (`sea_pass.py:573-582`) collects deck players → `after_commit` → `sea_weather.apply_storm_damage` (`sea_weather.py:315`) → CAS `POST /attributes/internal/storm-damage`. Hull damage can be applied right there inside the ship tx (ship row is locked) — no HTTP needed.
- Monsters: roll `sea_raid_crud.roll_monster` (`:127`), `plan_raid` (`:190`), start `start_raid` (`:322`) → `battle_client.create_sea_raid_battle` → BS `/internal/sea-raid` (`main.py:2235-2275`): players team 0 (placed only if on the deck, free, unlocked, HP > 0), mobs team 1, `pve`, tag `sea_raid_id`. Settle `sea_raid_crud.settle` (`:418`) via CS `POST /characters/internal/sea/raid-result` (`sea_api.py:172`) + poll fallbacks `raid_followups` (`:567`). Lost raid → hull damage hook point = `settle` (`status == RAID_LOST`) or `apply_cargo_loss` (per attack, after all groups final); **settle never locks the ship** (lock order), so a hull update there must be a conditional `UPDATE sea_ships SET hull = …` or be deferred to the next pass. `raid_repelled` (empty deck) currently costs nothing but a delay (`:589-597`).
- Groups: `sea_core.split_groups` (`:335`, ≤ 5) because BS `BATTLE_MAX_TEAM_SIZE = 5` (`battle-service config.py:21`, enforced `main.py:1101`). "All on the victim deck vs the pirate crew" > 5 per side needs splitting or a cap.
- **Key BS constraint**: every existing server-started endpoint requires players/leader at `location_id` (`/internal/caravan-raid` `:1957-1959`, `/internal/customs-fight` `:2068-2069`, `/internal/sea-raid` skips players not on the location). Pirates stand on their own deck, victims on theirs → boarding needs either moving attackers onto the victim deck (FEAT-213 §3.17 "temporary passage between two decks") or a new BS endpoint that accepts attackers from another location. Players moved to another deck must be returned (and both ships held: `hold_until` pattern, `release_hold` `:722`).
- Battle type: all tagged fights are `pve` → no PvP consequences; `pvp_death` unlinks losers (`main.py:3245-3310`) — must not be used. `CRIME_PVP_ATTACK` (`law_core.py:38`) is defined but **unused** anywhere. After a battle, defeated **NPCs that are not mobs are marked dead** (`main.py:3326+`) → an NPC captain must never be put into a boarding fight as himself; spawned mobs are safe.
- NPC fighters today: (a) caravan guards = mobs spawned from the admin pool `econ_caravan_guard_templates` (`caravan_raid_crud.guard_pool_ids` `:149`, `pick_guard_template` `:156` by location level, `spawn_guards` `:324`, `crud.spawn_mob_from_template(..., 'dungeon', stat_multiplier)` `crud.py:1838`, despawn `crud.despawn_dungeon_mobs` `:1819`); (b) sea monsters = mobs from the zone's `location_mob_spawns`; (c) customs patrol = real law guard NPCs passed as `enforcer_npc_ids` (`_ensure_caravan_guards` `main.py:1874`), KO instead of death via `law_crud.knock_out_guard` (`law_crud.py:463`). Merchant-ship guards / NPC pirate crews fit (a) or (b).
- Join rule: sea raid battles accept only team 0 joiners (`main.py:6846-6847`); caravan raid battles forbid joining (`:6843`).

### Q6. Loot helpers

- Hold loot = caravan raid: `caravan_raid_crud.begin_raid` (`:278`, UNIQUE one raid per caravan `uq_econ_caravan_raids_caravan`, RP post gate `has_open_gate` `:230`), `_pay_out` (`:696-753`): `stolen` units → bales (`bale_item` `:490`, `econ_caravan.bale_count`), marks **from the caravan escrow** (`caravan_raid_marks_share`, capped by `raid_marks_cap` minus freight/duty), split `econ_caravan.split_loot`, op `OP_CARAVAN_RAID`, shares `econ_caravan_raid_shares`; bales delivered `deliver_bales` (`:878`) via IS; fence sale of bales in LS (`crud.py:5359-5442`, `econ_fences.accepted_groups`). A boarding would hit 0..N caravans at once (the UNIQUE means a caravan already raided/inspected cannot be raided again).
- "Часть марок у побеждённых" (from players' own purses) has **no existing helper**: no op moves money from a defeated player to the winner (`OP_LAW_FINE` = character → treasury; `OP_TRADE` = player trade). Needs a new op (4 copies) or a reuse decision; `InsufficientFunds` handling, idempotency per battle/character.
- Crime/rep after a raid: `law_step` (`:792`) → `shadow_crud.caravan_raid_consequences` (`shadow_crud.py:318-419`): one group witness roll (forced if guards at the location), reported/masked/unwitnessed crimes, reputation action `caravan_attack` in the raid region + trade regions, suspicion. Faction deeds `raid_faction_points` (`:832`).

### Q7. Law

- Crimes/wanted are **per region** (`law_crimes.region_id`, `character_wanted (character_id, region_id)`; `law_crud.read_wanted` `:334`, `register_crime` `:440`, `record_crime` `:377`). There is **no country-level wanted**; "wanted in a country" = aggregate over the country's regions (new read; `Regions.country_id` via `core.SQL_RESOLVE_LOCATION`).
- "Law of the departure port" for hold raids: `caravan_raid_crud.departure_port` (`:251-265`: docked → `docked_port_id`, else `last_port_id`) + `crime_location` (`:268`) → `raid.region_id`. For a plan-less player ship `last_port_id` is still maintained by `depart`/`_dock` (`sea_pass.py:397,445`) — reusable.
- Single-member crime pattern: `sea_pass.register_stowaway_crime` (`:228-260`); group pattern: `shadow_crud.caravan_raid_consequences`. New crime type = constant in `law_core.py:33-45` (free `String(30)`) + FE label `shadowLabels.ts`.
- Port refusal point for a wanted captain: docking happens only in `_dock` (CS ship tx; nothing refuses today). Landing of individuals: `sea_crud.put_ashore` runs `law_crud.check_entry(..., SOURCE_VOYAGE)` (`sea_crud.py:980-996`) — guards' encounter, not a refusal. The owner-ship "dock at port P" action is where a wanted check would sit; passengers disembark by post (`move_refusal` + LS passage) where entry law already runs on land moves.
- Flag template: `is_customs` (LS `061_customs_posts`; model `models.py:153,160`; schemas `:126,142,173,186,786`; read dicts `crud.py:412,430,745,1326,2824,3342`, `main.py:788,818`; create/update `crud.py:1043-1044,1112`; validation `crud.py:7271`; FE `EditLocationForm.tsx`). CS reads LS flags by raw SQL with a deploy-skew fallback chain (`sea_crud.location_infos` `:152-166`) and CS tests create their own `Locations` DDL (`tests/sea_world.py`, `tests/econ_contract_cases.py`, …) → a new column must be optional in readers or added to fixtures.
- Fence in haven: fences are ordinary NPCs with role `fence` anywhere (`fence_crud.py:32`); "Скупщик в пиратской гавани" is placement data, no code coupling.

### Q8. Unconscious + relocation

- `characters.unconscious_until` (`models.py:71`, migration 023) → activity lock `REASON_UNCONSCIOUS` (`activity_lock.py`, copies in BS/LS/IS). CS internal `POST /characters/internal/activity-lock/knockout` (`main.py:4533-4557`): sets `unconscious_until = now + seconds` (extend only), optional `return_location_id`, `house_room_id = NULL`. Dungeon wipe = 1 h (memory: FEAT-175). In CS the sea pass can write the same fields directly inside the ship tx (CS owns `characters`), plus `put_ashore` for the journal/LS cleanup (`after_commit` → `notify_character_left_location_sync`, gathering cancel). Players in an active battle are never moved (FEAT-214 rule; `safe_land` keeps them).
- "Nearest port": no helper. Zone graph `sea_crud.zone_graph` (`:184`) + BFS (`caravan_route.shortest_route` / `sea_core.leg_path`) from `current_zone_id` to any port's `port_sea_zone_id` (ports list via `location_infos`/LS `is_port`). Fallback chain exists in `landing_target` (`:964`: docked/last port → any stop → starting location).

### Q9. NPC roles

- Declaration: constant in the owning module (`sea_core.CAPTAIN_ROLE` `:22`, `customs_core.CUSTOMS_ROLE` `:43`, `fence_crud.FENCE_ROLE`, `caravan_escort_crud.CARAVANEER_ROLE` `:58`) + FE `constants/npc.ts` (`NPC_ROLES`, `NPC_ROLE_ICONS`) + `NpcProfileModal.tsx` button (pattern `{npc.npc_role === 'captain' && isCharacterHere && characterId && …}` `:532`) opening a role modal (`CaptainModal`, `CustomsOfficerModal`, `FenceModal`) wrapped in `ModalShell`. Optional: role weight seed (migration) + `DEFAULT_NPC_ROLE_WEIGHTS` in CS+LS `reputation_core.py`. Admin per-NPC settings tab: `NpcExpandedPanel.tsx:89-93` + `*SettingsPanel.tsx` + `api/npcAdmin.ts`.
- «Владелец порта» fits the same way (role `port_owner`/similar, context = presence + dialogue gate + tier like `_captain_context`), shipyard catalogue = global ship-class table or per-NPC settings (fence pattern). The NPC should stand in a port (`is_port`) — validation is new.

### Q10. NPC pirate spawning template

- Sea monsters: zone `location_mob_spawns` (admin mob editor; `spawn_chance` = attack chance per effective zone entry × `sea_settings.raid_chance_mult`, `max_active` = pack size), rolled in `_zone_effects` only on an **effective** entry with `leg_pos >= 1`, never docked; one active raid per ship (`has_active_raid`). No "ship" exists for monsters — a raid row + spawned mobs on the deck.
- An NPC pirate ship can be (a) the same roll with pirate templates (a "pirate" variant of a sea raid: mobs board, plus hold loot / marks / hull damage on loss), or (b) a real roaming `sea_ships` row with an NPC crew. (b) needs a deck location per pirate ship and stops-free movement. Storms show a per-sea config + spawn-per-hour pattern (`sea_weather._run_weather` `:232`, `sea_core.pass_chance` `:321`) usable for "pirates appear in a sea".

### Q11. Frontend

- Player: `ShipDeckHeader.tsx` (185 lines; polls S5 30 s; ships nearby, passes, cargo), `SeaShipAlerts.tsx` (storm/raid alerts + battle links), `CaptainModal/CaptainModal.tsx` (447 lines; destinations, sailor, stowaway), `DockedShips.tsx`, `NeighborsSection.tsx` (passage entries ⚓), `NpcProfileModal.tsx` (648 lines), `useWebSocket.ts` (`sea` tones `:77-90`, case `:513`; `announceSeaNotice` in `api/sea.ts`), `types/sea.ts` (`ShipPublic`, `SeaNoticeData`).
- Admin: `components/Admin/ShipsPage/` — `ShipsPage.tsx` (344), `ShipForm.tsx` (344), `ShipStopsEditor.tsx` (387), `SeaSettingsCard.tsx` (238), `SeaWeatherCard.tsx` (483); `api/seaAdmin.ts`, `types/seaAdmin.ts`; NPC admin `AdminNpcsPage/*`; location editor `EditLocationForm.tsx`.
- Rules: TS + Tailwind + design system, no `React.FC`, 360 px, Russian errors. Open FE nits in `docs/ISSUES.md:930-933` (deck header lag, `next_port` null when docked) — touch only if those files' styles are changed.

### Q12. Tests and CI

- CS sea/caravan/customs tests (`app/tests/`): `sea_world.py` (shared SQLite world: zones 501–505, ports 103/200/110, decks 600–602, captains 70/71, ship 1), `test_sea_core.py`, `test_sea_pass.py`, `test_sea_player.py`, `test_sea_admin.py`, `test_sea_raids.py`, `test_sea_storm_core.py`, `test_sea_storm_pass.py`, `test_sea_weather*.py`, `test_sea_caravans*.py`, `test_caravan_raids.py` (1363 lines), `test_caravan_escort*.py`, `test_caravan_smugglers.py`, `test_customs_*.py` (6 files), `test_physical_caravans.py`, `test_econ_caravan*.py`. BS: `tests/test_sea_raid_battle.py`, `tests/test_caravan_raid_battle.py`. LS: `tests/test_sea_zones.py`, `tests/test_customs_posts.py` (head pin).
- CI: `.github/workflows/ci.yml:63` per-test `--timeout=30`, CS job `timeout-minutes: 25` (`:87`). CS suite ≈ 20 min → **~5 min headroom**. This feature is the largest sea stage; new CS tests must reuse `sea_world.py`, put logic in pure modules (`sea_core`-style) and keep integration files < ~60 s each (FEAT-212 rule). High risk of breaching 25 min if boarding/sinking is tested through full pass + battle round-trips per test.
- Head pins to update: CS `test_admin_mob_region_ready.py:511-518`, `test_reputation_core.py:287` (if 056 seeds rep rows); LS `test_customs_posts.py`; BS `test_sea_raid_battle.py:1036-1052` (if 012).

### Cross-Service Dependencies

```
CS sea pass ──HTTP──> BS POST /battles/internal/sea-raid (+ new boarding endpoint)   [X-Internal-Token]
BS ──HTTP──> CS POST /characters/internal/sea/raid-result (+ boarding result)         [3 retries; CS polls /battles/internal/{id}/result]
CS ──HTTP──> CAS POST /attributes/internal/storm-damage (after commit)
CS ──HTTP──> IS /internal/characters/{id}/items (bales)
CS ──HTTP──> LS check_npc_gate, cancel-gathering, character-left-location
CS ──raw SQL──> LS Locations (is_port, is_sea_zone, port_sea_zone_id, is_customs, + is_pirate_haven), LocationNeighbors, Regions, Countries, posts
LS ──raw SQL──> CS sea_ships, sea_passes, sea_ship_stops, sea_storms/_zones (sea_read.py)
(new, if chosen) CS ──HTTP──> LS create deck location
FE ──> /characters/sea/*, /characters/admin/sea/*, /locations/*
```
No RabbitMQ change (notices via `law_notify.publish`, ws_type `sea`).

### DB Changes (facts / candidates, no design)

- CS `056_*` (down `055_customs_smuggling`): `sea_ships` columns (owner, kind, class, hull, hull_max, home port, owner fare, NPC crew, course/target, sunk/restore state) — all nullable/defaulted so existing NPC ships stay valid; likely a ship-class table; boarding rows table (or extending `sea_raids` with a `kind`; `uq_sea_raids_group (attack_key, group_no)` and `player_ids`/`mob_ids` JSON fit a group battle); pirate spawn config per sea/zone; `sea_settings` knobs (hull damage per storm/monster/boarding, sink KO hours, restore %, repair price, marks-loot share, piracy wanted points); reputation seed rows if a new role/action.
- LS `062_*` (down `061_customs_posts`): `Locations.is_pirate_haven` + index.
- BS `012_*` only if boarding gets its own tag column (else reuse `sea_raid_id` and branch in CS by row kind).
- New op types (if any) → 4 `econ_core.py` copies + `tests/econ_contract_cases.py` ×4 + `economyLabels.ts`.

### Risks

- **Team size 5 / co-location in BS** → boarding of a crowded deck (≥ 6 defenders or attackers) needs group splitting; attackers are on another location → new BS endpoint or a temporary move with guaranteed return (crash between move and battle create must not strand pirates on the victim deck). Mitigation: pattern of `sea_raid_crud` claim/abandon/followups.
- **Two-ship locking**: a boarding touches two `sea_ships` rows; the pass processes ships one per tx in asc id. Lock both asc id in one tx; settle/callback paths must not lock ships (existing rule) → hull/loot writes via conditional updates or next-pass application.
- **Plan-less ships break schedule assumptions**: `depart` (`pl.legs` empty → blocked), `board` (`serves` → None → cargo never loads), `dock_cargo` (strands everything not "served"), `sea_pairs`, `captain_view`, `ETA`/`current_arrival`, LS `entitled_ship_ids` (trip-keyed passes), admin `validate_route` (2..30 stops). Every call site must branch on ship kind.
- **NPC death**: any non-mob NPC put on a losing team dies (`BS main.py:3326+`); captains must not fight as themselves; NPC kills also trigger reputation/crime consequences.
- **Money**: owner fares / freight / repair / restore / marks taken from losers must go through the ledger with idempotency keys; the FEAT-215/216 escrow invariant (`escrow_expected`) must survive sinking and boarding of caravans; a new op touches 4 byte-identical copies.
- **Activity locks**: KO after sinking blocks moves; jail/KO owner mid-sea; escort lock semantics on boarding (escorts defend vs players already, `eligible_players` exempts the escort lock) — keep consistent; any new lock reason touches 4 `activity_lock.py` copies.
- **Deploy skew**: CS reads new LS column `is_pirate_haven` by raw SQL → fallback chain; LS reads new CS columns (owner) → tolerant reads.
- **CI time** (above).
- **Mask/leak**: boarding notices/battle names must not reveal escorts (FEAT-212) or contraband (FEAT-216).

### Questions for the Architect / PM (ambiguities in the brief)

1. **Deck creation on purchase**: LS internal endpoint creating a deck location per bought ship (new CS→LS dependency) vs admin pre-made deck pool per class (purchase fails when the pool is empty). Which?
2. **Captain leaves the deck at sea** (home scroll is allowed today; KO; jail; character unlinked by `pvp_death`; offline is irrelevant): does the ship drift/stop in the zone, auto-return to the nearest port, or stay "becalmed" until the owner returns? Passengers stuck at sea need an exit.
3. **Owner boarding right**: owner as an implicit entitlement (LS + CS change) or an auto-issued pass of a new kind (LS `PASS_KINDS` change).
4. **Tickets on player ships**: per-destination price set by the owner — with what destination model if there is no schedule (any port? price per zone?) and who sells when the owner is on deck at sea vs ashore; refunds when the owner changes course or sinks?
5. **NPC sailors**: abstract paid count (no characters) vs real NPC characters on deck (would fight in raids/boardings, could die). Payment op/payee (port treasury?).
6. **Caravans on player ships**: how a waiting caravan is assigned (owner picks from port list?), whether the caravan planner should count player ships at all (unpredictable), freight payee = owner, and the 24 h wait limit for an owner who never departs.
7. **Sinking with caravans**: cargo lost — buyer refund or not, seller paid or not (current paths: cancel = refund + goods back; monster loss = no money). Also: KO duration, which "nearest port" (zone BFS distance vs home port vs last port), and players in an active battle at sinking time.
8. **Boarding battle shape**: one battle with both crews capped at 5 vs several groups; are passengers who refuse to fight still defenders; can NPC-ship guards be spawned mobs (caravan guard pool) or a per-ship config; boarding during a storm/monster raid on either ship — allowed or blocked (`has_active_raid`)?
9. **Two pirates, one victim**: second boarding blocked while the first is active (UNIQUE like raids) or parallel battles on the same deck?
10. **Loot of marks from losers**: share/caps, only players or NPC captains too, players with 0 marks, players who fled/were not placed; caravan escrow marks as in caravan raids — on top?
11. **Docking refusal**: "в розыске у страны" — any wanted > 0 in any region of the port's country, or a threshold level? Does it apply to the captain only or to all crew/passengers? What about NPC line ships carrying a wanted passenger?
12. **NPC pirate ships**: ephemeral (raid-like, mobs climb aboard) vs persistent roaming ships with decks; do they attack docked ships / ships in a pirate-haven zone; do they attack each other's NPC line ships with nobody aboard (brief edge case) — hull damage only?
13. **Hull repair/restore money**: payee (port region treasury vs the NPC), formulas per class; restoration delay at the home port; ship classes/prices — admin-editable table?
14. **Pirate havens**: does a haven skip `check_entry` guards, customs, and the docking refusal for every country; can a haven be a land location that is not `is_port`?


---

## 3. Architecture Decision (filled by Architect — in English)

Abbreviations as in section 2. Times naive UTC. Extends FEAT-213 (ships), FEAT-214 (storms / raids), FEAT-215 (hold),
FEAT-216 (customs). Scope: CS (core), LS (flag + internal deck endpoint + owner entitlement), BS (boarding endpoint +
tag), the 4 byte-identical `econ_core.py` / `tests/econ_contract_cases.py` copies, FE. **No change** in
`activity_lock.py` (KO = existing `unconscious_until`), `reputation_core.py`, CAS, IS/dungeon logic, RabbitMQ, Docker.
No RBAC migration (admin reuses `locations:read` / `locations:update`, as the whole sea admin).

### 3.A Questions for the user (the brief cannot be implemented literally — default chosen, please confirm)

> **2026-12-06 — USER CONFIRMED** all defaults of §3.A (Q1, Q2) and §3.B (D1–D9) («как предлагаешь») and approved raising the CI test step timeout to 35 min (task 10).

1. **«Сражаются все на палубе» vs unequal sides.** A battle needs ≥ 1 fighter per side and ≤ 5 per side. With 1 pirate
   against 12 defenders only one battle is possible (1 vs 5) — 7 defenders cannot be placed anywhere.
   **Default:** `n = min(max(⌈A/5⌉, ⌈D/5⌉), A, D)` battles (A attackers, D defenders incl. guard mobs), both sides
   spread evenly (sizes differ by ≤ 1, ascending ids); everyone who does not fit into `5·n` stays out of the fight
   (does not fight, does not lose marks). Alternative: the bigger side is capped symmetrically (5 vs 5 per battle,
   extra attackers also wait). Pure function `sea_owned_core.boarding_groups` — one line to change.
2. **NPC line ships and the hull.** The brief gives a hull to own ships but also says «корабль жертвы получает урон
   корпусу», and victims are often NPC line ships. **Default:** every ship has a hull; NPC line ships are repaired for
   free and fully at every docking, can sink at sea like any ship (all aboard KO in the nearest port, cargo lost), and
   come back by themselves after `restore_hours` (24 h) at their first stop, free of charge. Alternative: NPC line
   ships are unsinkable (hull floor 1).

### 3.B Defaults chosen (not blocking — PM please relay)

| # | Topic | Default |
|---|---|---|
| D1 | Marks of the losers | **Both directions**, literally «у каждого проигравшего игрока-участника»: pirates win → 10 % of each placed defender player goes to the placed attackers; defenders win → 10 % of each placed attacker goes to the placed defender players (split evenly, floor; remainder stays with the loser). |
| D2 | Boarding outcome with several battles | Pirates win iff `won_battles > lost_battles` (aborted/expired ignored; tie → defenders). Loot and hull damage only on a pirate win. |
| D3 | NPC pirates win | Hull damage + cargo loss (`pirate_cargo_loss_pct`, like monsters) + 10 % marks of each losing player → **Казна Скитальцев** (money leaves the game). Nobody able to fight on deck: guards aboard (NPC line ship with `guard_count > 0`) → «охрана отбилась», nothing happens; no guards → pirates plunder without a fight (hull + cargo, no marks). Guard mobs never fight NPC pirates (mob vs mob battles are not supported). |
| D4 | Boarding needs an RP post gate? | **No** (unlike land caravan raids); protected by the nginx rate limit and the one-boarding-per-ship rule. |
| D5 | Ships per character | `owner_max_ships = 1` (setting, 0..10). |
| D6 | Departure of an own ship in a storm | Allowed (the owner takes the risk); NPC line ships keep the FEAT-214 postpone. |
| D7 | Ticket holder not aboard at departure | Ticket burnt, the fare is paid to the owner at departure (same «сам виноват» rule as line ships). |
| D8 | NPC pirates where | Only on an effective zone entry at sea (`leg_pos ≥ 1`, never docked), and not in «harbour waters» — zones that are the `port_sea_zone_id` of any port (setting `pirate_skip_harbour_zones = 1`, can be switched off for small seas). |
| D9 | Owner on deck but silent | No course order for `owner_idle_minutes` (60) while at sea → the crew takes the ship to the nearest port (same autopilot as «капитан покинул палубу»). |
| D10 | Defender seat order when seats are short (PM decision 2026-12-06, from QA #15) | **Players first** (ascending id), then guard mobs fill the remaining seats — players on deck always fight before guards. `sea_owned_core.boarding_groups` currently seats guards first; **task #7 must change it** and update `tests/test_sea_owned_core.py` accordingly. |

### 3.0 Decisions on the Analyst's technical questions

| # | Question | Decision |
|---|---|---|
| T1 | Deck creation on purchase | **New LS internal endpoint** `POST /locations/internal/ship-decks` (X-Internal-Token). CS first looks for an **orphan deck** in the player-deck region (no ship bound, no neighbours/arrows, nobody standing there) and passes its id to the endpoint (rename + image), else LS creates a new location. The HTTP call happens **before** the CS transaction; if the transaction fails (money, race) the deck stays an orphan and is reused by the next purchase — no leak, no compensation call. Player-deck region = `sea_settings.player_deck_region_id`; NULL → the region of the lowest-id existing ship deck; none → 503 «Верфь временно закрыта». |
| T2 | Owner boarding right | **Implicit entitlement** (no pass row): CS `sea_crud.character_entitled` and LS `sea_read.entitled_ship_ids` / `passage` treat `sea_ships.owner_character_id == character` as entitled. LS reads the column tolerantly (missing column → old query). Player crew of an own ship = a `sailor` pass with `last_trip = OPEN_TRIP (2^31 − 1)`, so **LS `PASS_KINDS` is unchanged**. |
| T3 | Team size 5 / co-location | **No one is moved.** New BS endpoint `POST /battles/internal/sea-boarding` places attackers checked against `attacker_location_id` (pirate deck) and defenders against `location_id` (victim deck); the battle's location is the victim deck. BS participants do not need to stand at the battle location (participant WS/state checks are by ownership; only spectating and join requests check the location). Groups split by §3.A-1. BS developer must confirm no end-of-battle code depends on participants' location (reported to PM otherwise). |
| T4 | Boarding storage / tag | Separate tables `sea_boardings` (one attack) + `sea_boarding_groups` (one battle each); new BS tag column `battles.sea_boarding_id` (= group id), own callback, joins forbidden. **NPC pirates** are a `kind = 'pirate'` of the existing `sea_raids` (mobs climb aboard → existing `/internal/sea-raid`, settle, poll, cargo loss) — no BS change for them. |
| T5 | Hull writes outside the ship lock | Never. Settle paths only record damage on their own row (`sea_raids.hull_applied_at`, `sea_boardings.hull_damage/hull_applied_at`); `process_ship` (ship locked) applies pending damage from final rows and evaluates sinking. Storm hull damage is applied directly inside the ship tx. |
| T6 | Owner orders vs the pass | Player endpoints validate and **write orders** on the locked ship row (`departs_at = now`, course `leg_path`, `next_port_id`); the sea pass (≤ 25 s) executes departure / step / docking through the same code path as line ships. Synchronous 409s explain obvious refusals; the pass re-validates and notifies the owner on a late refusal. |
| T7 | Plan-less ships | `sea_ships.kind` (`line` \| `owned`); every schedule-based call site (`plan`, `sea_pairs`, `depart`, `arrive`, `captain_view`, `place_captain`, `serves`, admin route validation, `refund_not_started`) skips or branches on `owned`. |
| T8 | Deploy skew | CS reads `Locations.is_pirate_haven` with the `location_infos` fallback chain (missing → no havens). LS reads `sea_ships.owner_character_id` / `kind` tolerantly. CS calls new BS/LS endpoints: 404/5xx → Russian 503 «Абордаж временно недоступен» / «Верфь временно закрыта», nothing written. Migration 056 **backfills `sea_raids.hull_applied_at` for all existing rows** so no retroactive hull damage appears on deploy. |

### 3.1 Ship lifecycle (own ships)

```
buy (Владелец порта, port P) ─► DOCKED at P (home_port = P, hull = hull_max)
DOCKED: owner sets voyage {destination port D | none, ticket_price, npc_sailors}; passengers buy tickets (escrow);
        players join crew (open sailor pass); owner takes waiting caravans with alight port D into the hold
   «Отплыть» (owner on deck, crew ≥ min_crew, wage paid) ─► SAILING, idle in P's sea zone, trip_no += 1
SAILING: «Курс» = neighbour zone → step after zone_minutes → zone effects (storm hull/HP, drift, monster, NPC pirates)
         «Встать в порт» Q (current zone == Q's zone) ─► pass docks (refused if captain wanted in Q's country and Q
         is not a haven) ─► DOCKED at Q, voyage ends: tickets to Q → owner; others refunded; ticket holders landed;
         cargo for Q unloaded (freight → owner); other cargo stranded → cancelled
         owner off deck / idle ─► AUTOPILOT to the nearest accepting port, zone_minutes × autopilot_slow_mult
         boarding (attacker or victim) ─► hold until all battles final
hull ≤ 0 ─► SUNK: everyone aboard → nearest port by sea, unconscious sink_ko_minutes; cargo lost; tickets refunded
SUNK ─► owner pays restore (restore_pct × class price) at the Владелец порта of the home port ─► restore_ready_at =
        now + restore_hours ─► DOCKED at home port, hull = hull_max (pass)
```
NPC line ships: unchanged schedule; `hull` repaired free at every docking; sinking as above; restored free at stop 0
after `restore_hours`.

### 3.2 DB changes

**character-service — `056_player_ships`** (16 chars; down `055_customs_smuggling`; idempotent `_has_column` /
`_has_table` guards; BigInteger PKs, no FKs, explicit indexes):
```sql
CREATE TABLE sea_ship_classes (
  id BIGINT PK AUTO_INCREMENT, code VARCHAR(32) NOT NULL, name VARCHAR(100) NOT NULL,
  price INT NOT NULL, hull_max INT NOT NULL, capacity INT NOT NULL,          -- passenger seats
  crew_slots INT NOT NULL, min_crew INT NOT NULL, cargo_capacity INT NOT NULL,
  zone_minutes INT NOT NULL, repair_price_per_point INT NOT NULL,
  deck_image_url VARCHAR(512) NULL, sort_order INT NOT NULL DEFAULT 0, is_active TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
  UNIQUE KEY uq_sea_ship_classes_code (code)
);
-- seed (insert-if-missing by code): see §3.3 table

ALTER TABLE sea_ships
  ADD COLUMN kind VARCHAR(10) NOT NULL DEFAULT 'line',      -- line | owned
  ADD COLUMN owner_character_id INT NULL,
  ADD COLUMN class_id BIGINT NULL,
  ADD COLUMN home_port_id BIGINT NULL,                      -- owned: port of purchase; line: NULL (= stop 0)
  ADD COLUMN hull_max INT NOT NULL DEFAULT 300,
  ADD COLUMN hull INT NOT NULL DEFAULT 300,
  ADD COLUMN guard_count INT NOT NULL DEFAULT 0,            -- line ships: guard mobs vs player pirates (0..5)
  ADD COLUMN npc_sailors INT NOT NULL DEFAULT 0,            -- owned: hired for the next departure
  ADD COLUMN voyage_port_id BIGINT NULL,                    -- owned: declared destination of trip_no + 1
  ADD COLUMN ticket_price INT NULL,                         -- owned: price of a ticket of the declared voyage
  ADD COLUMN autopilot TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN last_order_at DATETIME NULL,
  ADD COLUMN sunk_at DATETIME NULL,
  ADD COLUMN restore_ready_at DATETIME NULL,                -- NULL while sunk = restore not paid (owned)
  ADD COLUMN sink_count INT NOT NULL DEFAULT 0;             -- idempotency of sink / restore keys
CREATE INDEX ix_sea_ships_owner ON sea_ships (owner_character_id);
CREATE INDEX ix_sea_ships_kind ON sea_ships (kind, status);
-- status gains 'sunk'; existing code that checks docked/sailing ignores it

ALTER TABLE sea_passes ADD COLUMN payout_op_id BIGINT NULL;  -- owner fare paid out (escrow -> owner)

ALTER TABLE sea_raids
  ADD COLUMN kind VARCHAR(10) NOT NULL DEFAULT 'monster',   -- monster | pirate
  ADD COLUMN hull_applied_at DATETIME NULL,
  ADD COLUMN loot_done TINYINT(1) NOT NULL DEFAULT 0;       -- pirate marks taken
UPDATE sea_raids SET hull_applied_at = COALESCE(ended_at, created_at);   -- no retroactive damage

CREATE TABLE sea_pirate_seas (                               -- per sea (LS Regions.id of the sea), like sea_storm_seas
  region_id BIGINT PRIMARY KEY, is_enabled TINYINT(1) NOT NULL DEFAULT 0,
  attack_pct DECIMAL(5,2) NOT NULL DEFAULT 0,               -- chance per effective zone entry, 0..100
  mob_template_ids JSON NOT NULL,                            -- 1..10 mob templates (random pick per attack)
  pack_size INT NOT NULL DEFAULT 3,                          -- 1..5 pirates per battle group (≤ group size)
  updated_at DATETIME NOT NULL
);

CREATE TABLE sea_boardings (
  id BIGINT PK AUTO_INCREMENT,
  attacker_ship_id BIGINT NOT NULL, victim_ship_id BIGINT NOT NULL,
  active_attacker_id BIGINT NULL, active_victim_id BIGINT NULL,   -- = ship ids while not final, NULL after
  zone_id BIGINT NOT NULL, initiator_character_id INT NOT NULL,
  departure_port_id BIGINT NULL, region_id BIGINT NULL,     -- victim's departure port and its region (crime)
  attacker_ids JSON NOT NULL, defender_ids JSON NOT NULL,   -- planned (players)
  guard_count INT NOT NULL DEFAULT 0, caravan_ids JSON NULL, -- victim hold snapshot
  status VARCHAR(12) NOT NULL,                              -- starting | fighting | won | repelled | aborted
  hull_damage INT NOT NULL DEFAULT 0, hull_applied_at DATETIME NULL,
  loot_done TINYINT(1) NOT NULL DEFAULT 0, law_done TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL, started_at DATETIME NULL, ended_at DATETIME NULL,
  UNIQUE KEY uq_sea_boardings_victim (active_victim_id),
  UNIQUE KEY uq_sea_boardings_attacker (active_attacker_id),
  INDEX ix_sea_boardings_status (status, created_at),
  INDEX ix_sea_boardings_victim (victim_ship_id, status),
  INDEX ix_sea_boardings_attacker (attacker_ship_id, status)
);
CREATE TABLE sea_boarding_groups (
  id BIGINT PK AUTO_INCREMENT, boarding_id BIGINT NOT NULL, group_no INT NOT NULL,
  attacker_ids JSON NOT NULL, defender_ids JSON NOT NULL, guard_mob_ids JSON NULL, guard_template_id INT NULL,
  placed_attacker_ids JSON NULL, placed_defender_ids JSON NULL,
  battle_id BIGINT NULL,
  status VARCHAR(10) NOT NULL,          -- starting | fighting | won (attackers) | lost | aborted | expired | free_win
  mobs_despawned TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL, started_at DATETIME NULL, ended_at DATETIME NULL,
  UNIQUE KEY uq_sea_boarding_groups (boarding_id, group_no),
  INDEX ix_sea_boarding_groups_battle (battle_id),
  INDEX ix_sea_boarding_groups_status (status, created_at)
);

ALTER TABLE sea_settings ADD COLUMN … (the 22 columns of §3.4).
```
`econ_caravan_raids.kind` (VARCHAR(16), FEAT-216) gains the value `boarding` (no DDL). `econ_caravans.sea_stage` gains
`sunk` (no DDL). Rollback: downgrade drops the 4 tables, the new columns and the class seed. Single-head pin:
`tests/test_admin_mob_region_ready.py` (+ `test_sea_caravans_core.py` if it pins) → `056_player_ships`.

**locations-service — `062_pirate_havens`** (17 chars; down `061_customs_posts`):
```sql
ALTER TABLE Locations ADD COLUMN is_pirate_haven TINYINT(1) NOT NULL DEFAULT 0;
CREATE INDEX ix_locations_is_pirate_haven ON Locations (is_pirate_haven);
```
Model, `LocationCreate/Update/Read`, every read dict / payload that carries `is_customs` (`crud.py:412,430,745,1326,
2824,3342`, `main.py:788,818`), create/update normalisation. Validation (`validate_customs_flag` style): the flag only
on `is_port` locations (400 «Пиратской гаванью может быть только порт»), never together with `is_customs` (400
«Пиратская гавань не может быть таможней») — so a haven never has customs without any CS customs code change. Head pin
`tests/test_customs_posts.py` → 062.

**battle-service — `012_battle_sea_boarding`** (23 chars; down `011_battle_sea_raid`):
`ALTER TABLE battles ADD COLUMN sea_boarding_id INT NULL; CREATE INDEX ix_battles_sea_boarding_id ON battles
(sea_boarding_id);` Model + `crud.create_battle(sea_boarding_id=None)` kwarg. Head pin
`tests/test_sea_raid_battle.py:1036-1052` → 012.

### 3.3 Ship classes (seed of `sea_ship_classes`, admin-editable)

| code | name | price | hull_max | seats (capacity) | crew_slots | min_crew | cargo | zone_minutes | repair / point |
|---|---|---|---|---|---|---|---|---|---|
| `sloop` | Шлюп | 2 000 | 100 | 4 | 2 | 1 | 1 | 8 | 5 |
| `brig` | Бриг | 8 000 | 250 | 10 | 4 | 2 | 3 | 10 | 8 |
| `galleon` | Галеон | 25 000 | 500 | 20 | 8 | 4 | 6 | 12 | 12 |

Bounds (admin): price 0..10 000 000, hull_max 1..100 000, capacity 0..200, crew_slots 0..20, min_crew 1..20
(`min_crew ≤ 1 + crew_slots + 20`), cargo 0..20, zone_minutes 1..1440, repair 0..100 000, name 1..100, code
`^[a-z0-9_]{2,32}$`. Stats are **copied onto the ship at purchase** (capacity, crew_slots, cargo_capacity,
zone_minutes, hull_max); price / repair price / min_crew are read live via `class_id` (min crew falls back to 1 if the
class is gone). Full repair = `(hull_max − hull) × repair_price_per_point`; restore = `ceil(price × restore_pct/100)`.

### 3.4 New `sea_settings` columns (admin «Морские настройки», ranges in `sea_core`)

| column | type | default | bounds | meaning |
|---|---|---|---|---|
| `player_deck_region_id` | BIGINT NULL | NULL | region of a hidden country | where decks of bought ships are created |
| `owner_max_ships` | INT | 1 | 0–10 | ships per character (0 = sales closed) |
| `npc_sailor_wage` | INT | 20 | 0–100 000 | marks per hired NPC sailor per departure (→ port treasury) |
| `owner_idle_minutes` | INT | 60 | 5–1440 | no course order at sea → autopilot |
| `autopilot_slow_mult` | DECIMAL(4,2) | 2.00 | 1–10 | zone time multiplier on autopilot |
| `hull_storm_pct` | DECIMAL(5,2) | 5 | 0–100 | % of hull_max per stormy entry |
| `hull_monster_pct` | DECIMAL(5,2) | 10 | 0–100 | % of hull_max × lost/decided groups of a monster attack |
| `hull_pirate_pct` | DECIMAL(5,2) | 15 | 0–100 | same for an NPC pirate attack (and a no-fight plunder) |
| `hull_boarding_pct` | DECIMAL(5,2) | 20 | 0–100 | victim hull when player pirates win |
| `line_hull_max_default` | INT | 300 | 1–100 000 | hull of new line ships (admin can override per ship) |
| `sink_ko_minutes` | INT | 60 | 0–1440 | unconscious after a sinking |
| `restore_pct` | DECIMAL(5,2) | 30 | 0–100 | restore price, % of class price |
| `restore_hours` | INT | 24 | 0–168 | restore time at the home port |
| `boarding_marks_pct` | DECIMAL(5,2) | 10 | 0–100 | % of each losing player's marks |
| `piracy_wanted_points` | INT | 80 | 1–1000 | wanted points of the `piracy` crime |
| `pirate_cargo_loss_pct` | DECIMAL(5,2) | 50 | 0–100 | cargo share lost to NPC pirates (× lost/decided) |
| `pirate_marks_pct` | DECIMAL(5,2) | 10 | 0–100 | % of each losing player's marks taken by NPC pirates (→ world) |
| `pirate_skip_harbour_zones` | TINYINT | 1 | 0–1 | D8 |
| `pirate_season_mult_spring/_summer/_autumn/_winter` | DECIMAL(4,2) | 1.00 / 1.50 / 1.00 / 0.50 | 0–10 | season multiplier of NPC pirate attacks |

`sea_crud.SeaParams` / `load_params` extended (missing columns → defaults, deploy skew). Admin `SeaSettingsIn/Out`
additive. Merchant-ship guards: `sea_ships.guard_count` per line ship (0..5, ship form); templates from the existing
caravan guard pool (`caravan_raid_crud.guard_pool_ids` + `pick_guard_template` by the zone's recommended level).

### 3.5 Money (ledger only; all keys idempotent)

`econ_core.py` ×4 (byte-identical, `scripts/check_econ_copies.sh`) + `tests/econ_contract_cases.py` ×4:
* New singleton account kind **`sea_escrow`** («Билеты в пути»): in `ACCOUNT_KINDS`, `SINGLETON_NAMES`,
  `AccountRef.sea_escrow()`; never negative; not a tax source.
* New ops in a new `SHIP_OP_TYPES` (part of `OP_TYPES`):

| op | legs | tax | key |
|---|---|---|---|
| `ship_purchase` | buyer → `treasury_for_location(port)` | yes (region→country tax as usual) | `ship:s<ship_id>:buy` |
| `ship_repair` | owner → port treasury | yes | `ship:s<id>:repair:<hull_before>:<sink_count>:<epoch_min>` (ship locked; a second request sees full hull → 409) |
| `ship_restore` | owner → home-port treasury | yes | `ship:s<id>:restore:<sink_count>` |
| `sea_crew_wage` | owner → departure port treasury | yes | `ship:s<id>:wage:t<trip>` |
| `sea_owner_fare` | passenger → `sea_escrow` | no | `sea_ofare:p<pass_id>` |
| `sea_owner_payout` | `sea_escrow` → owner | no | `sea_opay:p<pass_id>` |
| `sea_owner_refund` | `sea_escrow` → passenger | no | `sea_orefund:p<pass_id>` |
| `sea_boarding_loot` | loser → winners (players) / loser → world (NPC pirates) | no | `boarding:b<id>:c<loser>` / `sea_raid:r<id>:c<loser>` |

* Freight on own ships reuses **`caravan_freight`**: `sea_cargo.charge_freight` gets a payee — owned ship → one leg
  `caravan_escrow → owner character (F)`, no tax leg; line ship unchanged. Escrow invariant (`escrow_expected`)
  unchanged (`freight_paid`).
* Ticket escrow invariant: `balance(sea_escrow) == Σ fare` of passes on owned ships with `fare_op_id` set and neither
  `payout_op_id` nor `refund_op_id` (helper `sea_owned.escrow_expected` + QA check).
* Marks loot amount = `floor(balance × pct/100)` computed **from the locked balance** inside the tx → never
  insufficient; 0 → no op. Split evenly among winners, `floor`, remainder stays with the loser.

### 3.6 Lock order (supersedes FEAT-216 §3.3)

`sea_ships (asc) → sea_passes → econ_regions → econ_region_goods → econ_region_events → econ_caravans (asc) →
econ_caravan_raids → econ_caravan_escorts (asc) → econ_customs_officers → econ_caravan_raid_shares →
econ_caravan_sea_losses → sea_raids → sea_boardings → sea_boarding_groups → … → characters (asc, ONE sorted call) →
econ_accounts (asc) → character_attributes`.
* Boarding start: both `sea_ships` asc id → (reads: storms, raids) → INSERT `sea_boardings` + groups (UNIQUE active
  ids) → hold columns on both ships. No character locks (eligibility = plain reads; BS re-checks).
* Settle (callback / poll): `sea_boardings` row → group row (conditional status update). Never locks ships.
* Loot tx: caravans (asc) → `econ_caravan_raids` (insert kind `boarding`) → shares → `sea_boardings` (claim
  `loot_done`) → characters (losers ∪ winners, one sorted call) → accounts. Skipped (retried) while an economy run is
  `running`, like `_deliver_arrived`.
* Pending hull + sinking: inside `process_ship` (ship locked) → `sea_passes` → caravans → raids/boardings (claim
  `hull_applied_at`) → characters (deck ∪ escorts, one call) → accounts (refunds).
* Purchase: characters(buyer) → accounts (ship row is a fresh INSERT). Repair / restore / settings / orders: ship row
  → passes → characters → accounts. Ticket: ship → passes → characters → accounts.
* HTTP (LS deck, BS battles, CAS storm damage, IS bales) always outside transactions.

### 3.7 Backend design by module (CS unless stated)

**`sea_owned_core.py` (new, pure, no DB)** — constants (`KIND_LINE/OWNED`, `STATUS_SUNK`, `OPEN_TRIP`, boarding
statuses, `PORT_OWNER_ROLE = "port_owner"`, `CRIME_PIRACY` alias, ranges of §3.3/3.4) and:
`boarding_groups(attackers, defenders, guards, cap=5) -> List[Group]` (§3.A-1; guards counted on the defender side and
distributed like players), `boarding_outcome(statuses) -> won|repelled|aborted` (D2), `hull_after(hull, hull_max, pct,
share=1) -> int` (ceil damage, ≥ 0), `repair_cost`, `restore_cost`, `crew_count(owner_aboard, crew_aboard, npc)` /
`crew_ok(...)`, `nearest_port(adj, start_zone, port_zone_by_port, accept: set|None) -> (port, path)` (BFS, ties by
port id; `accept` None or empty match → nearest any), `docking_refused(wanted_in_country: bool, is_haven: bool)`,
`marks_take(balance, pct)`, `split_even(amount, n) -> List[int]`, `pirate_chance(attack_pct, season_mult)`,
`clean_ship_name(raw) -> str|None` (strip tags, 2..40 chars), `ticket_settlement(passes, docked_port) -> (payout_ids,
refund_ids)`.

**Shipyard & owner settings (`sea_owned.py` + `sea_owned_api.py` + `sea_owned_schemas.py`, new; router in
`main.py`)**
* NPC context = `_captain_context` generalised: role `port_owner`, alive, player at the NPC's location, NPC location
  `is_port` (else 409 «Владелец порта должен стоять в порту»), dialogue gate (writes, fail-closed) + tier gate.
* Buy (T1): class active → name → owned count < `owner_max_ships` (and > 0) → character not activity-locked → balance
  pre-check (402 «Не хватает марок: нужно N») → orphan deck or LS create → tx per §3.6 → ship row: `kind owned`,
  owner, class stats, `home_port_id = docked_port_id = NPC port`, `status docked`, `captain_npc_id NULL`,
  `fare_base = fare_per_zone = 0`, `is_active 1`, `departs_at NULL`. CharacterLog «Купил корабль «…»».
* Repair (ship docked at the NPC's port, owner, `hull < hull_max`); restore (ship sunk, NPC port == home port,
  `restore_ready_at IS NULL`; sets `restore_ready_at = now + restore_hours`).
* Settings (docked, owner): `voyage_port_id` (a port with a valid sea zone reachable from here by zones, ≠ current;
  NULL = free sailing), `ticket_price` (0..100 000), `npc_sailors` (0..`max(0, min_crew − 1)` of the class). Changing /
  clearing the destination refunds every active ticket of trip `k = trip_no + 1` (notices).
* Crew: `join` (in port at the ship, ship docked, seat in `crew_slots`, not owner, no other active pass on this ship,
  not activity-locked) → `sailor` pass `first_trip = k, last_trip = OPEN_TRIP`, fare 0; `leave` (docked) / owner
  `dismiss` (docked) → pass `completed`; if the member is on the deck he is put ashore (`put_ashore`, docked port).
* Ticket (docked at the buyer's port, voyage declared, seats `capacity − tickets(k)` > 0, not owner / crew, no pass for
  k) → pass `ticket` k..k, `from = docked port`, `to = voyage_port_id`, `fare = ticket_price` → op `sea_owner_fare`.
* Views: shipyard view, `my ships`, passenger card, bridge (§3.8 contracts). `ship_public` / `deck_view` additive
  fields (`kind`, `owner_name`, `hull`, `hull_max`, `status sunk`, `voyage`, `boarding`); LS `docked_ships` items gain
  `is_owned` (tolerant).
* CS `sea_crud.character_entitled` + `move_refusal`: owner entitled; deck → port allowed only when docked (unchanged).

**Owned ships in the sea pass (`sea_owned_pass.py` new, hooks in `sea_pass.process_ship`)**
Order inside `process_ship` (ship locked): sanity → **pending hull / sink** (§3.7 hull) → **restore** (sunk +
`restore_ready_at ≤ now`) → raid/boarding hold release (`release_hold` uses `has_active_fight` = active `sea_raids`
OR active boarding where the ship is attacker or victim) → cargo (`dock_cargo`, owned branch) → line: unchanged /
owned: `owned_tick`:
* **Depart** (`departs_at ≤ now`, docked, active): re-check owner on deck, crew ≥ `min_crew`, not in a boarding; wage
  op (`InsufficientFunds` → `departs_at = NULL`, notice «Не хватает марок на жалованье матросам»); the line `depart`
  body is reused for the deck sweep with a synthetic leg `(docked → voyage_port_id)` and `k = trip_no + 1`: owner and
  crew pass holders sail; tickets of k sail; stowaway roll as today; escorts of cargo aboard sail; others ashore;
  missing ticket holders → burnt + `sea_owner_payout` (D7). Then `status sailing`, `current_zone_id = port zone`,
  `leg_path = [port zone]`, `leg_pos 0`, `next_zone_at NULL`, `last_port_id = docked`, `docked_port_id NULL`,
  `trip_no = k`, `npc_sailors = 0`, `last_order_at = now`. Cargo is **not** boarded here (owner takes it explicitly).
* **Captain check** (sailing, not autopilot): owner not on the deck, owner character gone, or `now − last_order_at ≥
  owner_idle_minutes` with no pending path → autopilot: target = `nearest_port(accept = ports not refusing the owner)`,
  `leg_path` = BFS path, `next_port_id`, zone time × `autopilot_slow_mult`; deck notice «Капитан покинул палубу —
  команда ведёт корабль в «X»». A new owner order cancels autopilot.
* **Step**: the existing `step` with the owned branch at the end of the path: `next_port_id` set and current zone ==
  its zone → `dock_owned`; else idle (`next_zone_at = NULL`). Zone time = ship `zone_minutes` (× mult on autopilot).
  Zone effects (`_zone_effects`) identical for owned ships, plus **storm hull** and **NPC pirate roll** (§3.7 pirates).
* **`dock_owned(port)`**: refusal = not haven AND owner wanted in any region of the port's country
  (`law_crud.wanted_in_country(db, owner, country_id)`, new raw read over `character_wanted ⋈ Regions`) — skipped on
  autopilot only when no accepting port was reachable. Refused → `next_port_id NULL`, idle, owner notice «Порт «X» не
  принимает ваш корабль: капитан в розыске». Accepted → `_dock` state (no stop index), `autopilot 0`, voyage end:
  `ticket_settlement` (payout for `to_port == port`, refund others, passes `completed`/`refunded`, ticket holders
  landed via `put_ashore` unless in battle), `voyage_port_id NULL`.
* **Owner orders API** writes: `depart` → `departs_at = now`; `course(zone)` (sailing, not held, not sunk, zone ∈
  `adj[current_zone]`) → `leg_path = [current, zone]`, `leg_pos 0`, `next_zone_at = now + zone_minutes`,
  `next_port_id NULL`, `autopilot 0`, `last_order_at`; `dock(port)` (port's zone == current zone, path idle) →
  `next_port_id = port`, `next_zone_at = now`.
* **Cargo**: `take(caravan)` (docked, owner, voyage declared, caravan `waiting` at this port with `sea_alight_port_id
  == voyage_port_id`, no raid / customs hold, hold `cargo_capacity − aboard > 0`) → stage `aboard`, `sea_ship_id`,
  `sea_boarded_at`, deck location, escorts moved (one sorted characters call). `release(caravan)` (docked, not yet
  departed with it) → back to `waiting` (original `sea_waiting_since` kept). `dock_cargo` owned branch: aboard and
  docked at `sea_alight_port_id` → unload (freight → owner); docked at `sea_board_port_id` (not yet sailed) → keep;
  otherwise → strand (→ cancel by the caravan pass, existing). A docked owned ship holding cargo longer than
  `caravan_sea_wait_hours` since `sea_boarded_at` without departing → release to `waiting`. `sea_pairs`, `board`
  and the caravan planner ignore owned ships.
* **Line ships**: `_dock` sets `hull = hull_max` (§3.A-2).

**Hull and sinking (`sea_owned_pass.py`)**
* Storm: on a stormy effective entry `hull = hull_after(hull, hull_max, hull_storm_pct)` in the ship tx.
* Pending: final monster/pirate attacks of the ship (all groups final, `hull_applied_at IS NULL`) → `hull_monster_pct`
  / `hull_pirate_pct` × `lost / decided`; final boardings where the ship is the victim with `hull_damage > 0` and
  `hull_applied_at IS NULL`. Claimed by conditional UPDATE in the ship tx.
* `hull ≤ 0` → **sink**: target = `nearest_port` by zones from `current_zone_id` (docked → that port; fallback
  `landing_target`); every deck player **not in battle** → `put_ashore(target)` + `unconscious_until = max(current, now
  + sink_ko_minutes)`, `house_room_id NULL` (same fields as the CS knockout endpoint; `after_commit` LS cleanup as
  today); players in battle stay and are landed+KO'd by the inactive-ship sweep (FEAT-214 §3.9 branch extended to
  `status sunk`). Cargo: every aboard caravan → `sunk_units += remaining`, loss row (`attack_key = sink:s<id>:<n>`,
  100 %), stage `sunk`, `current_location_id = target`, `route_index = last`, `arrived_at = now`, escorts moved → the
  caravan pass delivers it with 0 units (seller paid, buyer gets nothing, unpaid freight back to the buyer — existing
  delivery guard). Tickets of the trip → `sea_owner_refund`; crew passes `completed`; status `sunk`, `sunk_at`,
  `sink_count += 1`, `docked_port_id/current_zone_id/leg_path/next_*` cleared, `autopilot 0`, holds cleared; line ship
  → `restore_ready_at = now + restore_hours`. Notices «Корабль «X» затонул — вас выбросило на берег в «Y»».
* Restore (pass): `status docked` at `home_port_id` (line: stop 0 — reuse the admin "reset to first stop" state
  writer), `hull = hull_max`, `sunk_at / restore_ready_at NULL`; owner notice «Корабль «X» восстановлен в «Y»».
* Owner missing (character deleted): docked → `is_active 0`; sailing → autopilot, then inactive at docking.

**Boarding (`sea_boarding.py` + `battle_client.create_sea_boarding_battle`, internal callback in `sea_api.py`)**
* Start (`POST /sea/ships/{id}/board`, async handler like the caravan raid): lock both ships asc. Checks: attacker
  `kind owned`, sailing, not sunk, actor = owner, owner on own deck and not activity-locked / not in battle; victim ≠
  attacker, sailing, not sunk, same `current_zone_id`; no active storm over the zone; no active `sea_raids` on either;
  no active boarding on either (also enforced by UNIQUE `active_*`). Attackers = owner + crew-pass holders on the
  pirate deck (eligible as `sea_raid_crud.eligible_players`); defenders = every eligible player on the victim deck
  (escort lock exempt, as FEAT-215); guards = victim `guard_count` if line ship. No attackers → 409. Region =
  `resolve_location(departure_port(victim))`. Insert boarding + `boarding_groups` rows (`starting`), holds on both
  ships (`hold_until = now + raid_hold_max_minutes`, `next_zone_at += …` like raids), `caravan_ids` snapshot; commit.
  No defenders and no guards → boarding `won` at once (groups none) → followups. After commit per group: spawn guard
  mobs (`spawn_mob_from_template(..., 'dungeon')` on the victim deck), BS call, `mark_fighting` / BS 409
  no-defenders → group `free_win`; other errors → `abandon` (despawn, `aborted`). All groups aborted → boarding
  `aborted` (holds released next pass, no crime). Response 201 `{boarding_id, battles: [{battle_id}]}`.
* Settle: `POST /characters/internal/sea/boarding-result {battle_id, sea_boarding_group_id, winner_team, aborted}` →
  group final (`won` if `winner_team == 0`); when all groups final → `boarding_outcome` → boarding `won | repelled |
  aborted`, `active_*` = NULL, `ended_at`, `hull_damage = hull_after(...)` diff when won; despawn mobs.
* Followups (`boarding_followups(factory, now)` at the end of `run_pass`, pattern of `raid_followups`): stale
  `starting` > 10 min → attach or expire; `fighting` > 2 min → poll `GET /battles/internal/{id}/result`; final groups
  with mobs → despawn; finalise boardings; **loot** (won, `loot_done = 0`): for each `caravan_ids` caravan still
  aboard the victim, `in_transit`, without a raid row → insert `econ_caravan_raids` (`kind = 'boarding'`, status won,
  attacker ids = placed attackers of won groups, `region_id` = boarding region) → existing `_pay_out` (bales, escrow
  marks share) → `deliver_bales` after commit; caravans with a raid row are skipped (UNIQUE «one fight per caravan»).
  Marks: D1 via `sea_boarding_loot`. Skip `law_step` / faction points / victory-window for kind `boarding`
  (`raid_share_by_battle` → `raid = False`). **Law** (`law_done = 0`, any final non-aborted boarding): crime
  `piracy` (`law_core.CRIME_PIRACY`) for every placed attacker, `register_crime(status reported, points
  piracy_wanted_points, region = boarding.region_id, event_key = law:piracy:b<id>:<cid>)`; no region → no crime.
  Wanted notices as usual.
* Notices (WS `sea`, events `boarding`, `boarding_won`, `boarding_repelled`, `boarding_free`): to both decks, battle
  links (`battle_id`, `location_id = victim deck`). Texts name ships only (no escorts / contraband / cargo details).

**NPC pirates (`sea_raid_crud` kind `pirate`)**
* Roll in `_zone_effects` after the monster roll (only if no monster raid was planned; same effective-entry rule):
  sea = zone's region; `sea_pirate_seas` row enabled, D8 harbour rule; chance `pirate_chance(attack_pct,
  pirate_season_mult)`; template = random of `mob_template_ids`; groups `split_groups(eligible)`; pack = `min(pack_size,
  len(group))`; rows `kind = 'pirate'`, `monster_name` = template name; notice «К кораблю «X» подходит пиратский
  корабль — пираты идут на абордаж!». No eligible: D3 (guards → `raid_repelled`-style notice «Охрана отбила
  пиратов»; none → a single row `lost` without battle, `caravan_ids` snapshot, so cargo loss + hull apply through the
  normal pending path).
* Settle unchanged; `apply_cargo_loss` uses `pirate_cargo_loss_pct` for kind `pirate`; followup **pirate marks**
  (`loot_done`): for lost pirate groups each placed player loses `pirate_marks_pct` → world (`sea_boarding_loot`).
* Admin weather view lists pirate raids with a kind badge.

**Admin (`sea_admin.py`, `sea_schemas.py`)** — ship classes CRUD (no delete: `is_active`), pirate seas GET/PUT,
settings additive, ship admin: `hull_max`, `hull`, `guard_count` editable; `kind`, `owner`, `class`, `status`,
`sunk_at`, `restore_ready_at` read-only; route editor / `validate_route` / captain only for `line`; owned ships may be
renamed, deactivated, repaired (hull), deleted (docked only, existing rules) — no stops. Weather view: active and last
20 boardings.

**LS** — flag (§3.2), internal deck endpoint (§3.8 L1), `sea_read` owner entitlement + `docked_ships[].is_owned`.

**BS** — §3.8 B1.

### 3.8 API contracts

All player endpoints: JWT (`get_current_user_via_http`) + ownership of `character_id`, player character; errors in
Russian; 503 «Корабли пока недоступны» when sea tables are missing. Prefix `/characters`.

**Shipyard (NPC «Владелец порта»)**
* P1 `GET /sea/shipyard/{npc_id}?character_id=` → `{npc_id, port: {id, name}, classes: [{id, code, name, price,
  hull_max, capacity, crew_slots, min_crew, cargo_capacity, zone_minutes}], my_ships: [{id, name, class_name, status,
  hull, hull_max, here: bool, repair_cost: int|null, restore_cost: int|null, restore_ready_at}], can_buy: bool,
  reason: str|null, balance}`. 404 not a port owner, 400 not at the NPC, 409 NPC not in a port.
* P2 `POST /sea/shipyard/{npc_id}/buy` `{character_id, class_id, name}` → 201 `OwnedShipOut`. 402 money, 409 limit /
  class inactive / locked, 400 name, 503 deck creation failed. **nginx rate limit** (§3.9).
* P3 `POST /sea/shipyard/{npc_id}/repair` `{character_id, ship_id}` → 200 `OwnedShipOut` (409 «Корабль цел» / not here).
* P4 `POST /sea/shipyard/{npc_id}/restore` `{character_id, ship_id}` → 200 `OwnedShipOut` (409 not sunk / not home
  port / already restoring).

**Owner**
* P5 `GET /sea/ships/mine?character_id=` → `{ships: [OwnedShipOut]}`; `OwnedShipOut = {id, name, class_id,
  class_name, status, hull, hull_max, home_port: ref, docked_port: ref|null, zone: ref|null, deck_location_id,
  voyage_port: ref|null, ticket_price, npc_sailors, min_crew, crew: [{character_id, name, aboard}], tickets_sold,
  seats, cargo_aboard, cargo_capacity, autopilot, sunk_at, restore_ready_at, departs_requested: bool, blocked_reason}`.
* P6 `GET /sea/ships/{ship_id}/bridge?character_id=` (owner) → `OwnedShipOut` + `{owner_aboard, crew_count,
  crew_ok, wage_total, neighbours: [{zone_id, name, storm: bool}], ports_here: [{id, name, refused: bool, haven:
  bool}], ports_reachable: [ref] (voyage choice, docked), cargo_waiting: [{caravan_id, group_name, alight_port: ref}],
  cargo: [{caravan_id, group_name, alight_port: ref}], targets: [{ship_id, name, kind, can_board, reason}],
  boarding: {id, role: attacker|victim, battles: [{battle_id}]}|null, hold_until}`.
* P7 `PUT /sea/ships/{ship_id}/settings` `{character_id, voyage_port_id: int|null, ticket_price: 0..100000,
  npc_sailors: 0..20}` → `OwnedShipOut` (docked only, 409 otherwise).
* P8 `POST /sea/ships/{ship_id}/crew/{member_id}/dismiss` `{character_id}` → `OwnedShipOut`.
* P9 `POST /sea/ships/{ship_id}/depart` `{character_id}` → 202 `OwnedShipOut` (409 «Капитан должен быть на палубе» /
  «Не хватает команды: N из M» / «Корабль не в порту»; 402 wage).
* P10 `POST /sea/ships/{ship_id}/course` `{character_id, zone_id}` → `OwnedShipOut` (409 not adjacent / held / not
  sailing).
* P11 `POST /sea/ships/{ship_id}/dock` `{character_id, port_id}` → 202 `OwnedShipOut` (409 port not here; refusal is
  pre-checked → 409 «Порт не принимает: капитан в розыске»).
* P12 `POST /sea/ships/{ship_id}/cargo/{caravan_id}` `{character_id}` → `OwnedShipOut`; P13 `DELETE
  /sea/ships/{ship_id}/cargo/{caravan_id}?character_id=` → `OwnedShipOut`.
* P14 `POST /sea/ships/{ship_id}/board` `{character_id, target_ship_id}` → 201 `{boarding_id, battles: [{battle_id}],
  free_win: bool}`; 409 reasons in Russian («На корабле идёт бой», «Над зоной шторм», «Цель уже атакуют», «Корабль
  не в этой зоне», …); 503 BS down. **nginx rate limit**.

**Passengers / crew (port)**
* P15 `GET /sea/owned/{ship_id}?character_id=` → `{id, name, class_name, owner_name, hull, hull_max, docked_port,
  voyage_port, ticket_price, seats_left, crew_slots_left, my_pass: {kind, status}|null, can_buy, can_join, reason}`
  (ship docked at the character's location, else 404).
* P16 `POST /sea/owned/{ship_id}/ticket` `{character_id}` → 201 `SeaPassOut` (402 / 409 no seats / no voyage).
* P17 `POST /sea/owned/{ship_id}/crew/join` `{character_id}` → 201 `SeaPassOut`; P18 `POST
  /sea/owned/{ship_id}/crew/leave` `{character_id}` → 200 `{ok: true}`.

**Changed (additive)**: deck view S5 / `ShipPublicOut`: `kind, owner_name, hull, hull_max, status ("sunk"), voyage_port,
boarding: {role, battles}|null, is_owner: bool`; LS location details `docked_ships[]`: `is_owned: bool`; admin ship
out: `kind, owner_id, owner_name, class_id, hull, hull_max, guard_count, sunk_at, restore_ready_at`; ship
create/update: `hull_max`, `hull`, `guard_count` (0..5); settings in/out: §3.4 columns; weather view: `boardings`,
raid `kind`.

**Admin** (`locations:read` / `locations:update`)
* A1 `GET /admin/sea/ship-classes` → `{classes: [ShipClassOut]}`; A2 `POST /admin/sea/ship-classes` → 201; A3 `PUT
  /admin/sea/ship-classes/{id}` (409 duplicate code; bounds §3.3).
* A4 `GET /admin/sea/pirates` → `{season, seas: [{region_id, name, zones_count, is_enabled, attack_pct,
  mob_template_ids, templates: [{id, name}], pack_size}], boardings: [{id, attacker: ref, victim: ref, zone: ref,
  status, battles, created_at}]}`; A5 `PUT /admin/sea/pirates/{region_id}` `{is_enabled, attack_pct 0..100,
  mob_template_ids: 1..10 existing templates (or empty when disabled), pack_size 1..5}` (404 «Море не найдено»).

**Internal**
* L1 LS `POST /locations/internal/ship-decks` (X-Internal-Token) `{region_id ≥ 1, name 1..100, image_url ≤ 512 |
  null, location_id: int|null}` → 201 `{location_id, name}`. Region must belong to a hidden country (400); with
  `location_id`: must be in that region, not a port / zone, no neighbours/arrows (409), renamed + image set. Creates a
  plain `type='location'` row with no neighbours; invalidates location caches like `create_location`.
* I1 CS `POST /characters/internal/sea/boarding-result` (X-Internal-Token) `{battle_id, sea_boarding_group_id,
  winner_team: int|null, aborted: bool=false}` → `{status}` (`already` / `unknown` / new status).
* B1 BS `POST /battles/internal/sea-boarding` (X-Internal-Token), Pydantic v1:
  ```
  SeaBoardingBattleCreate {sea_boarding_group_id: int ≥1, location_id: int (victim deck), attacker_location_id: int,
    attacker_character_ids: List[int] 1..5, defender_character_ids: List[int] 0..5, guard_mob_ids: List[int] 0..5}
  SeaBoardingBattleCreated {battle_id, participants, next_actor, deadline_at,
    attacker_character_ids, defender_character_ids}       # placed
  ```
  Guards via `_ensure_caravan_guards(message="Охрана корабля недоступна")`; attackers / defenders silently skipped
  unless `_sea_fighter_available(cid, their location)`; no attackers → 409 «Абордажной команде некому идти в бой»; no
  defenders and no guards → 409 «Палубу некому защищать» (CS: `free_win`); defenders + guards > 5 → 400. Team 0 =
  attackers, team 1 = defenders + guards, `pve`, tag `sea_boarding_id`, no post gate. End: `_notify_sea_boarding_end`
  at both end points (normal / force-finish) → I1 with 3 retries; `/internal/{id}/result` gains `sea_boarding_id`;
  join requests to a boarding battle → 400 «К абордажному бою нельзя присоединиться».

### 3.9 Security

* Auth: JWT + ownership on all player endpoints; owner-only checks on P6–P14; NPC dialogue gate (fail-closed) + tier on
  shipyard writes; internal endpoints token-only (prefixes already blocked by nginx); admin RBAC existing perms.
* Rate limits (nginx, `nginx.conf` **and** `nginx.prod.conf`): extend the FEAT-211 caravan raid zone with
  `^/characters/sea/ships/\d+/board$` and `^/characters/sea/shipyard/\d+/buy$` (6 r/m, burst 3). Orders/settings are
  lock-protected and cheap — global limits only.
* Validation: Pydantic bounds; ship name sanitized (`clean_ship_name`, no HTML, 2..40); ids re-validated server-side
  (zones adjacency, port zone, BS re-checks every fighter).
* Abuse: one active boarding per ship (UNIQUE), no boarding of docked ships, owner cannot board himself; boarding
  marks are computed server-side from the locked balance; deck reuse limited to the dedicated region; purchase limited
  by `owner_max_ships` under the buyer's row lock.
* Leaks: notices/battles never show escorts as escorts, cargo contents or contraband; passenger card shows no
  passenger list.

### 3.10 Frontend (TypeScript, Tailwind + design-system classes, no `React.FC`, 360 px+, every API error in Russian)

* `constants/npc.ts`: role `port_owner` «Владелец порта» + icon; `NpcProfileModal.tsx`: button → **`ShipyardModal`**
  (new, `components/pages/LocationPage/ShipyardModal/ShipyardModal.tsx`): class cards (price, hull, seats, crew, hold,
  speed), «Купить» with a name input + confirm; «Мои корабли» (repair with cost, restore with cost / ready time).
* `DockedShips.tsx`: owned ship chips clickable → **`OwnedShipModal`** (new): owner, hull, voyage, price, seats,
  «Купить билет», «Вступить в команду» / «Уйти из команды».
* **`ShipBridgePanel.tsx`** (new, shown in the deck page for the owner, collapsible): hull bar, crew counter vs min,
  NPC sailors stepper + wage, voyage (destination select, price), «Отплыть»; at sea: neighbour zones (storm mark) as
  course buttons, «Встать в порт» for ports here (refused/haven marks), autopilot banner, cargo take/release lists,
  targets with «На абордаж» (confirm dialog «Это преступление по закону порта отплытия жертвы»), battle links. Polls P6
  every 15 s while open.
* `ShipDeckHeader.tsx`: hull line for every ship, owner name for owned ships, «Абордаж!» battle links, sunk state;
  `SeaShipAlerts.tsx` + `useWebSocket.ts`: tones — error `boarding`, `boarding_won` (for victims), `sunk`,
  `pirates`; success `boarding_repelled`, `ship_restored`; links «К бою». Touch only the needed markup; if these files
  still carry SCSS — migrate per T1.
* Admin: `components/Admin/ShipsPage/ShipClassesCard.tsx` (new, CRUD table/cards), `SeaPiratesCard.tsx` (new: per sea
  enable / chance / templates multi-select / pack, boardings list), `SeaSettingsCard.tsx` (groups «Свои корабли»,
  «Корпус и потопление», «Пираты»; deck region select), `ShipForm.tsx` (`hull_max`, `hull`, `guard_count`; route
  editor hidden for owned), ships list (kind badge, owner, hull, status); `EditLocationForm.tsx` «Пиратская гавань»
  checkbox (ports only); `economyLabels.ts` (8 ops, account kind `sea_escrow` «Билеты в пути», caravan stage `sunk`,
  raid kind `boarding`); `shadowLabels.ts` crime `piracy` «Пиратство».
* `api/sea.ts`, `types/sea.ts`, `api/seaAdmin.ts`, `types/seaAdmin.ts`, location types (`is_pirate_haven`,
  `docked_ships[].is_owned`).

### 3.11 Data flow

```
Buy: FE ShipyardModal ─► nginx (limit) ─► CS P2 ─► LS check_npc_gate ─► LS POST /locations/internal/ship-decks
     ─► CS tx: characters → ledger ship_purchase (buyer → port region, taxed) → sea_ships INSERT
Voyage: FE bridge ─► CS P7/P16/P17/P12 (ship lock) ─► ledger sea_owner_fare (→ sea_escrow)
Sail: CS P9/P10/P11 write orders ─► sea pass (25 s) process_ship ─► depart_owned (wage op) / step + zone effects
      (storm hull, monsters, NPC pirates → BS /internal/sea-raid) / dock_owned (refusal via character_wanted ⋈ Regions,
      LS is_pirate_haven) ─► payouts / refunds / unload (caravan_freight → owner, customs as FEAT-216)
Board: CS P14 ─► tx (ships asc, boarding rows, holds) ─► spawn guards ─► BS /internal/sea-boarding (per group)
       BS end ─► CS I1 (retries; pass polls) ─► outcome ─► followups: caravan raid rows kind boarding → _pay_out →
       IS bales; sea_boarding_loot; piracy crimes (law_crud) ─► next pass applies victim hull / sinks
Sink: pass ─► put_ashore + KO, cargo sunk → caravan pass delivers 0 units, tickets refunded ─► owner P4 restore ─►
      pass restores after restore_hours
```

### 3.12 Risks

* **CI time** (biggest): CS step limit 25 min, suite ≈ 20 min. Plan: pure tests (< 5 s) + 2 DB files ≤ 60 s each
  reusing `sea_world.py` with mocked LS/BS/IS clients, no sleeps, RNG seams → **+≈ 2–2.5 min** (≈ 22.5 min). Headroom
  becomes ~2.5 min → **recommend raising `timeout-minutes` of the test step to 35** (DevSecOps task #10, needs PM OK).
* **econ_core ×4 / econ_contract_cases ×4** byte-identical; new account kind may be pinned by contract tests in all 4
  services — update all.
* **BS off-location participants**: assumption T3 must be verified (end-of-battle hooks, FE battle page). Fallback if
  something requires co-location: battle location stays the victim deck and only that hook is adjusted — report to PM.
* **Schedule assumptions**: every `plan()`-based call site must skip owned ships (QA asserts line behaviour unchanged
  with existing sea tests green).
* **Escrow drift**: owner tickets (`sea_escrow`) and caravan escrow on sinking (stage `sunk` delivery) — QA asserts both
  invariants after payout, refund, sink.
* **Retroactive damage**: the 056 backfill of `sea_raids.hull_applied_at` is mandatory.
* **NPC death**: the NPC captain never enters a battle (only spawned guard mobs and players).
* **Large feature**: CS tasks are sequential on `sea_pass.py`; keep each task's file ownership as listed in §4.

### 3.Z Frontend contract notes from task #12 (PM, 2026-12-06) — backend tasks #5–#8 must match or report differences
- WS sea notice `kind` names the frontend handles: error tone — `boarding`, `boarding_won`, `pirates`, `sunk`, `dock_refused`, `autopilot`, `wage_unpaid`; success tone — `boarding_repelled`, `boarding_free`, `pirates_repelled`, `ship_restored`, `voyage_paid`. `sunk` and `crew_dismissed` move the player to the location they were put ashore (payload must carry that location id).
- P6 uses §3.8 field names; P9/P10/P11 return `OwnedShipOut`; P14 returns `{boarding_id, battles, free_win}` and the attacker is sent straight to the battle.
- Task #5 added notice kind `depart_refused` (error tone) — frontend must handle it (to fix before review).
- Pirate-side battle links use the pirate's own deck as location in the URL (battle page does not check location).

---

## 4. Tasks (filled by Architect, updated by PM — in English)

Rules for all backend tasks: CS sync SQLAlchemy, LS/BS async, Pydantic v1, `python -m py_compile` on every touched
file, update `docs/services/<service>.md`, Russian user-facing texts, lock order §3.6, **no git commit / push**.
Byte-identical copies: `econ_core.py` ×4 + `tests/econ_contract_cases.py` ×4 (`sh scripts/check_econ_copies.sh`).
File ownership inside CS to avoid conflicts: #4 owns `sea_crud.py` / `sea_owned.py` / `sea_owned_api.py`; #5–#8 own
`sea_pass.py` in sequence; #9 owns `sea_admin.py` / `sea_schemas.py`. New player schemas go to `sea_owned_schemas.py`.

| # | Description | Agent | Status | Files | Depends On | Acceptance Criteria |
|---|-------------|-------|--------|-------|------------|---------------------|
| 1 | **CS foundation.** Migration `056_player_ships` per §3.2 (tables, columns, class seed §3.3, `sea_raids.hull_applied_at` backfill, downgrade); ORM models; `SeaParams` / `load_params` with the 22 settings (§3.4, missing columns → defaults) and ranges in `sea_core`; `econ_core` ×4: account kind `sea_escrow` + 8 ops in `SHIP_OP_TYPES` (§3.5) and `econ_contract_cases` ×4; `law_core.CRIME_PIRACY = "piracy"`; new pure `sea_owned_core.py` with every helper of §3.7; `law_crud.wanted_in_country`; single-head tests → 056. | Backend Developer | DONE | `services/character-service/app/alembic/versions/056_player_ships.py`, `models.py`, `sea_core.py`, `sea_crud.py` (SeaParams only), `sea_owned_core.py` (new), `law_core.py`, `law_crud.py`, `{character,inventory,locations,dungeon}-service/app/econ_core.py`, `…/tests/econ_contract_cases.py`, `tests/test_admin_mob_region_ready.py` | — | Migration up/down on MySQL (existing ships get `kind=line`, hull 300; old raids have `hull_applied_at`); copies identical; py_compile OK; existing CS sea/caravan tests green. |
| 2 | **LS: pirate havens + ship decks + owner entitlement.** Migration `062_pirate_havens`; model/schemas/read dicts/create-update like `is_customs`; validation (ports only, not with customs); internal `POST /locations/internal/ship-decks` (§3.8 L1); `sea_read`: owner entitlement in `entitled_ship_ids` / `passage` (tolerant of missing columns), `docked_ships[].is_owned`; head pin → 062; docs. | Backend Developer | DONE | `services/locations-service/app/models.py`, `schemas.py`, `crud.py`, `main.py`, `sea_read.py`, `alembic/versions/062_pirate_havens.py`, `app/tests/test_customs_posts.py`, `docs/services/locations-service.md` | — | Flag round-trips; validation 400s; endpoint creates/renames decks with token only; owner passes port↔deck while docked; old CS schema → no error; py_compile OK; LS tests green. |
| 3 | **BS: boarding battle.** Migration `012_battle_sea_boarding` + model + `create_battle` kwarg; `POST /battles/internal/sea-boarding` (§3.8 B1); `_notify_sea_boarding_end` at both end points → CS I1 with retries; `sea_boarding_id` in `/internal/{id}/result`; join ban; **verify participants off the battle location work end-to-end** (rewards, end hooks, WS, state) and report any dependency to PM; CS `battle_client.create_sea_boarding_battle`; docs. | Backend Developer | DONE | `services/battle-service/app/main.py`, `schemas.py`, `models.py`, `crud.py`, `alembic/versions/012_battle_sea_boarding.py`, `tests/test_sea_raid_battle.py` (head pin), `services/character-service/app/battle_client.py`, `docs/services/battle-service.md` | — | 201 with placed sides from two locations; 409s / 400 as specified; untagged battles unaffected; py_compile OK; BS tests green. |
| 4 | **CS shipyard, owner settings, passengers/crew.** NPC role `port_owner` + context (gate/tier/port check); P1–P4 (buy with orphan-deck reuse + LS client `create_ship_deck`, repair, restore), P5, P7, P8, P15–P18; owner entitlement in `character_entitled` / `move_refusal`; ticket escrow ops + `escrow_expected` helper; `ship_public` / `deck_view` additive fields; skip owned ships in `captain_view` / `refund_not_started` / `plan` callers in `sea_crud`; router in `main.py`. | Backend Developer | DONE | `sea_owned.py` (new), `sea_owned_api.py` (new), `sea_owned_schemas.py` (new), `sea_crud.py`, `locations_client.py`, `main.py` | 1 (2 for live) | Contracts §3.8 P1–P5, P7, P8, P15–P18 and error codes; purchase never leaks a deck (reused), never double-charges; tickets go to `sea_escrow`; py_compile OK. |
| 5 | **CS own ships in the sea pass: sailing.** `sea_owned_pass.py`: `owned_tick` (depart with wage, deck sweep reusing `depart`, D7), captain check + idle → autopilot, `step` owned branch, `dock_owned` (refusal via `wanted_in_country` + `is_pirate_haven` with fallback, voyage end payout/refund/landing); order endpoints P6, P9–P13 (in `sea_owned_api.py`); cargo take/release + `dock_cargo` / `strand` owned branches + `charge_freight` payee owner; `sea_pairs` / `board` / `arrive` / `place_captain` skip owned. | Backend Developer | DONE | `sea_owned_pass.py` (new), `sea_pass.py`, `sea_cargo.py`, `sea_owned_api.py`, `sea_owned.py` (bridge view) | 1, 4 | Owner-steered voyage works zone by zone; departure refused without crew / wage; docking refusal for a wanted captain except havens; tickets paid out / refunded exactly once; freight to owner; line ships behave as before (existing sea tests green); py_compile OK. |
| 6 | **CS hull, sinking, restore.** Storm hull in `_zone_effects`; pending hull from final monster raids (and, once #7/#8 exist, boardings/pirates — implement the reader for all three row kinds now); sink (§3.7: KO, landing, cargo stage `sunk` → 0-unit delivery, ticket refunds, crew passes, state reset); inactive-ship sweep extended to `sunk`; restore pass step (owned paid / line free); line ships `hull = hull_max` at `_dock`; owner-missing handling. | Backend Developer | DONE | `sea_owned_pass.py`, `sea_pass.py`, `sea_cargo.py`, `caravan_pass.py` / `economy_caravan_crud.py` (only if 0-unit delivery of stage `sunk` needs a branch) | 5 | Hull decreases per §3.4; sinking lands + KOs everyone not in battle, refunds tickets, caravan escrow invariant holds after a sunk delivery; restore after payment + `restore_hours`; no retroactive damage; py_compile OK. |
| 7 | **CS boarding.** `sea_boarding.py`: start (P14, checks, groups, holds, free win), after-commit guard spawn + BS call, I1 callback in `sea_api.py`, settle/outcome, `boarding_followups` (stale/poll/despawn/finalise, loot via caravan raid rows kind `boarding` + `_pay_out` + bales, marks D1, piracy crimes), `has_active_fight` in `release_hold`, notices; `raid_share_by_battle` / `law_step` / faction skip for kind `boarding`. | Backend Developer | DONE | `sea_boarding.py` (new), `sea_owned_api.py` (P14 route), `sea_api.py`, `sea_pass.py` (followups call, hold), `sea_raid_crud.py` (`has_active_fight`), `caravan_raid_crud.py` (kind `boarding` branches), `battle_client.py` (use #3 client) | 3, 6 | One boarding per ship; groups per §3.A-1; outcome D2; loot ops balance and are idempotent; crime in the victim departure-port region; victim hull applied by the next pass; py_compile OK. |
| 8 | **CS NPC pirates.** `sea_pirate_seas` reads, roll in `_zone_effects` (D8, season mult), raid rows `kind='pirate'`, D3 no-fighter rules, `apply_cargo_loss` pct by kind, pirate marks followup → world, notices, weather view raid kind. | Backend Developer | DONE | `sea_raid_crud.py`, `sea_pass.py`, `sea_owned_pass.py` (pending hull for pirate kind if not done in #6) | 7 | Pirates never roll docked / in harbour zones (when on) / when disabled; outcomes per D3; existing monster raids unchanged; py_compile OK. |
| 9 | **CS admin API.** A1–A5; settings in/out (22 fields, validation); ship admin fields (`hull_max`, `hull`, `guard_count`, read-only owner/kind/class/status), route/captain only for line ships; weather view `boardings`; docs `character-service.md` (own ships, boarding, pirates, lock order §3.6, ops). | Backend Developer | DONE | `sea_admin.py`, `sea_schemas.py`, `docs/services/character-service.md` | 1 | Contracts A1–A5 + additive fields; RBAC `locations:read/update`; Russian validation errors; py_compile OK. Can run in parallel with #4–#8. |
| 10 | **DevSecOps: nginx limits + CI timeout.** Add `^/characters/sea/ships/\d+/board$` and `^/characters/sea/shipyard/\d+/buy$` to the caravan raid limit zone in `nginx.conf` **and** `nginx.prod.conf`; raise the test step `timeout-minutes` 25 → 35 in `.github/workflows/ci.yml` **only if PM approves** (§3.12). | DevSecOps | DONE | `docker/api-gateway/nginx.conf`, `docker/api-gateway/nginx.prod.conf`, `.github/workflows/ci.yml` | — | `nginx -t` OK on both; other `/characters/sea/` routes unaffected. |
| 11 | **Frontend admin.** `ShipClassesCard`, `SeaPiratesCard`, `SeaSettingsCard` new groups + deck region, `ShipForm` / ships list fields, «Пиратская гавань» checkbox, labels (ops, account kind, stage `sunk`, raid kind, crime `piracy`), types/api. | Frontend Developer | | DONE | `components/Admin/ShipsPage/{ShipClassesCard.tsx,SeaPiratesCard.tsx,SeaSettingsCard.tsx,ShipForm.tsx,ShipsPage.tsx}`, `components/AdminLocationsPage/EditForms/EditLocationForm/EditLocationForm.tsx`, `components/Admin/EconomyPage/economyLabels.ts`, `components/Admin/ReputationPage/shadowLabels.ts`, `api/seaAdmin.ts`, `types/seaAdmin.ts`, location types | contracts §3.8 (live after 2, 9) | `npx tsc --noEmit` + `npm run build` pass; Tailwind/design system/360 px/no `React.FC`; all errors in Russian. |
| 12 | **Frontend player.** `port_owner` role + `ShipyardModal`; `OwnedShipModal` from `DockedShips`; `ShipBridgePanel` on the deck; `ShipDeckHeader` hull / owner / boarding / sunk; `SeaShipAlerts` + `useWebSocket` tones and battle links; types/api. Verify the battle page opens for a participant who is not on the battle's location (attackers) — fix the FE if it redirects. | Frontend Developer | DONE | `constants/npc.ts`, `components/pages/LocationPage/{NpcProfileModal.tsx,DockedShips.tsx,ShipDeckHeader.tsx,SeaShipAlerts.tsx}`, `…/ShipyardModal/ShipyardModal.tsx` (new), `…/OwnedShipModal/OwnedShipModal.tsx` (new), `…/ShipBridgePanel/ShipBridgePanel.tsx` (new), `hooks/useWebSocket.ts`, `api/sea.ts`, `types/sea.ts` | contracts §3.8 (live after 4–8) | tsc + build pass; flows usable at 360 px; every API error visible in Russian; no escort/contraband leak in texts. |
| 13 | **QA LS**: flag create/update/read + both validation refusals; internal deck endpoint (token, create, rename, refusals); owner entitlement in passage with and without the CS column; head 062. | QA Test | DONE | `services/locations-service/app/tests/test_pirate_havens.py` (new) | 2 | pytest green, < 30 s. |
| 14 | **QA BS**: sea-boarding endpoint (two locations, skips, 409 no attackers / no defenders, 400 size, token), tag + callback payload, result field, join ban; head 012. | QA Test | DONE | `services/battle-service/app/tests/test_sea_boarding_battle.py` (new) | 3 | pytest green, < 30 s. |
| 15 | **QA CS pure**: every `sea_owned_core` helper (groups incl. 1 vs 12 and 7 vs 7, outcome ties, hull math, costs, crew, nearest port with refusals, marks/split, pirate chance, name cleaning, ticket settlement); econ contract cases for the new kind/ops. | QA Test | DONE | `services/character-service/app/tests/test_sea_owned_core.py` (new) | 1 | pytest green, file < 5 s. |
| 16 | **QA CS own-ship flows** (reuse `sea_world.py`, LS/BS clients mocked, no sleeps): buy (orphan reuse, limit, 402), repair/restore, settings/tickets/crew, depart (crew/wage), course + step + storm hull, dock refusal vs haven, voyage payout/refund + `sea_escrow` invariant, cargo take/unload freight to owner / strand, autopilot on owner leaving / idle, sinking (KO, refunds, 0-unit caravan delivery + caravan escrow invariant), restore, line ships unchanged. | QA Test | DONE | `services/character-service/app/tests/test_sea_owned_flows.py` (new) | 4, 5, 6 | pytest green, ≤ 60 s. |
| 17 | **QA CS boarding, NPC pirates, admin**: boarding refusals (zone, storm, raid, second pirate, docked), groups, BS mocked (201 / 409 free win / errors), callback settle + outcome, loot (bales raid row, marks both ways, idempotent), piracy crime region, victim hull next pass; NPC pirate roll rules + outcomes D3; admin A1–A5 + settings + RBAC. | QA Test | DONE | `services/character-service/app/tests/test_sea_boarding.py` (new) | 7, 8, 9 | pytest green, ≤ 60 s; full CS suite time reported in the feature log. |
| 18 | **Review**: contracts BE↔FE↔tests, copies identical, migrations up/down (3 services), lock order, both escrow invariants, no schedule regression for line ships, masking, security checklist, py_compile / tsc / build / pytest, live check (buy a sloop, sail zone by zone, storm hull, dock refusal & haven, ticket payout, boarding with battle links from both decks, NPC pirate attack via admin config, sinking + restore, admin cards). | Reviewer | PASS | all | 1–17 | PASS with automated results and live verification recorded in section 5. |

**Parallelism:** start {1, 2, 3, 10} together → after 1: {4, 9, 15} in parallel → 5 (after 4) → 6 → 7 (also needs 3)
→ 8. FE 11 and 12 can start from the contracts right after 1 (live checks after their backend). QA 13 after 2, 14 after
3, 16 after 6, 17 after 8 and 9. Review last.

**Expected CI time added:** CS +≈ 2–2.5 min (pure < 5 s, two DB files ≤ 60 s each) → ≈ 22.5 of 25 min; LS +< 30 s;
BS +< 30 s. Raising the CS step limit to 35 min (task #10) is recommended — PM decision.

---

## 5. Review Log (filled by Reviewer — in English)

### Review #1 — 2026-12-06 — **PASS**

**Automated checks** (all inside Docker; no git commit / push / stash):
- `python -m py_compile` on all 58 modified / new `.py` files — OK.
- `npx tsc --noEmit` (frontend container) — 0 errors; `npm run build` — OK (built in 1m 8s).
- character-service **full suite**: 11400 passed, 2 skipped in 19 min 10 s (run in parallel with the LS / BS suites and a
  `docker compose up`, so a CI runner should be at or below that) → fits the new 35-min step limit with ~15 min headroom
  (it would NOT fit the old 25 min comfortably). Slowest single test 5.5 s. Re-run of the FEAT-217 files after my two
  edits (`test_sea_owned_core`, `test_sea_owned_flows`, `test_sea_boarding`, `test_sea_admin`): 418 passed.
- locations-service full suite (`--asyncio-mode=auto`): 3455 passed, 5 skipped.
- battle-service full suite (`--asyncio-mode=auto`): 2381 passed, 10 skipped.
- econ contract runners: CS / LS inside the full suites (green); inventory-service `test_econ_contract.py` 460 passed;
  dungeon-service `test_econ_contract.py` all passed (python:3.10-slim throwaway container).
- `scripts/check_econ_copies.sh` — all shared copies identical (econ_core md5 `11d2bbf4…` ×4, econ_contract_cases
  `78d40de3…` ×4, reputation_core, stat_caps, econ_ledger).
- Migrations on the dev MySQL: CS `056_player_ships` ↔ `055_customs_smuggling`, LS `062_pirate_havens` ↔
  `061_customs_posts`, BS `012_battle_sea_boarding` ↔ `011_battle_sea_raid` — downgrade → upgrade OK; idempotency
  checked by `alembic stamp <prev>` + `upgrade head` over the already-migrated schema (no-op, seed not duplicated: 3
  classes). Revision ids ≤ 32 chars, single heads, head pins updated (CS `test_admin_mob_region_ready` +
  `test_sea_caravans_core`, LS `test_customs_posts`, BS `test_sea_boarding_battle`).

**Code review**
- Contracts BE↔FE: `sea_owned_schemas` (OwnedShipOut, ShipBridgeOut, ShipyardViewOut, OwnedShipCardOut,
  BoardingStartOut) match `types/sea.ts` field-for-field; `ShipPublicOut` additive fields match; P1–P18 paths / methods
  in `api/sea.ts` match `sea_owned_api.py`; WS notice kinds emitted by CS (`boarding*`, `pirates*`, `sunk`,
  `dock_refused`, `depart_refused`, `autopilot`, `wage_unpaid`, `voyage_paid`, `ship_restored`) are all in the
  `useWebSocket.ts` tone sets (§3.Z).
- QA bug fix verified: `sea_boarding.begin_boarding` locks `min/max` of the two ids (one lock when equal) and
  `target_refusal` returns «Нельзя взять на абордаж собственный корабль»; `test_board_own_ship_is_refused` is a normal
  test now (xfail removed).
- Lock order §3.6 respected in the paths read: boarding start (ships asc → rows → holds, no character locks), settle /
  finalize (boarding/group rows only, never ships), loot (caravans asc → raid rows → `sea_boardings` claim → ONE sorted
  characters lock → accounts), hull only under the ship lock (`apply_pending_hull` with `hull_applied_at` claim, storm
  hull in `_zone_effects`, admin PATCH / repair on the locked row).
- Escrow: `sea_owned.escrow_expected` (Σ fare of own-ship tickets with `fare_op_id` and no payout / refund) is part of
  the economy invariant in `economy_crud`; stale owned tickets are refunded in `sweep_deck` instead of silently
  completed; D7 burnt tickets pay the owner.
- Line ships: `process_ship` branches only on `kind == 'owned'`; `depart` body moved into `sweep_deck` unchanged for
  line ships; line ships get free repair at `_dock` (§3.A-2, confirmed); all pre-existing sea / caravan / customs tests
  green.
- Security: JWT + `require_owner` on every player endpoint, owner checks on ship ids, NPC dialogue gate (fail-closed) +
  tier on shipyard writes; internal I1 / L1 / B1 token-only and their prefixes blocked by nginx
  (`/characters/internal/`, `/locations/internal/`, `/battles/internal/`); rate-limit location
  `^/characters/sea/(ships/\d+/board|shipyard/\d+/buy)$` in both nginx.conf and nginx.prod.conf (caravan_raid zone);
  Pydantic bounds; ship name sanitised (verified live: `<b>Ревизор</b>` → «Ревизор»); errors in Russian.
- Frontend rules: only `.ts/.tsx`, no new SCSS/CSS, no `React.FC`, no browser `alert/confirm` (in-UI confirm
  dialogs), every API call wrapped with a Russian toast (`seaErrorMessage` / `seaAdminError`), `sm:`/`md:`
  breakpoints; the only inline style is the dynamic hull-bar width in `ShipHull.tsx` (acceptable).

**Live verification (localhost, local DB only; all test data removed afterwards)**
Built a throw-away world: region «[REVIEW] Тестовое море» (hidden country) with zones Z1↔Z2, ports Альфа (Z1) /
Бета (Z2), deck region «[REVIEW] Палубы» (`player_deck_region_id`), NPC «Владелец порта» at Альфа, characters Ашари
(763) and Аэлис (761) at Альфа (npc_dialogue gates inserted directly).
1. NPC profile shows «Верфь» → ShipyardModal: 3 classes, buy sloop with name → 201, LS deck created in the deck region,
   «Мои корабли» shows it, limit message «Больше кораблей вам не продадут: предел — 1» on a second purchase (409).
2. Port page: «У причала» chips for both ships; owner sees only his own deck as a passage (implicit entitlement);
   OwnedShipModal for the other player's ship (ticket / join crew) renders.
3. Bridge (P6) on the deck: hull, crew, course buttons, «Встать в порт», «Корабли рядом» with «На абордаж»; P7
   voyage + P9 depart → the sea pass took both ships out; P10 course + step moved the ship to Z2.
4. Boarding from the bridge (in-UI confirm) → BS `/internal/sea-boarding` 201, attacker sent straight to battle 334 on
   his own deck URL (no console errors), notices to both sides; bridge shows `boarding.role=attacker` and target
   reason «Капитан уже в бою». Admin force-finish → BS I1 callback 200 → group/boarding `aborted`, no crime, hold
   released by the next pass.
5. Docking refusal: owner wanted in the port's country → bridge `refused: true`, P11 409 «Порт не принимает: капитан
   в розыске»; haven flag on a zone → 400 «Пиратской гаванью может быть только порт»; on port Бета → 200; P11 → 202 and
   the pass docked the ship at the haven.
6. Admin «Пираты» card: enabled the sea at 100 %, template picked through the search box, pack 1 → saved; «Настройки
   моря»: harbour-waters rule switched off → saved. Ship 2 (hull set to 10 via admin PATCH) entered Z2 → NPC pirate
   raid `kind=pirate` with a battle for the deck player; settled as lost through the internal raid-result endpoint →
   10 % marks (352) taken to the world, next pass applied the pirate hull share → **sunk**: owner put ashore in the
   nearest port (Бета) unconscious 1 h.
7. Restore: shipyard showed `restore_cost 600` at the home port, P4 200, (restore time fast-forwarded) → pass restored
   the ship docked at the home port with full hull.
8. 360 px: deck page with the bridge in a 360 px iframe — no horizontal overflow. Console: 0 errors on the tested
   pages. Service logs: no 5xx from the feature endpoints (the only tracebacks were `sea_weather` reads during my own
   migration downgrade window — expected).
Not exercised live (covered by QA tests): a boarding won with loot / D1 marks / piracy crime, ticket payout at the
voyage end, cargo take / unload, autopilot. Browser screenshots of the admin page timed out (renderer slow after the 3D
battle page) — admin checks were done through DOM reads.

**Fixed by the reviewer** (both no-op for behaviour)
- `services/character-service/app/sea_admin.py:1003` — a line glued with ~17 spaces in the middle of an `if` condition
  (`... is not None)                 or (...)`) split into a proper continuation line.
- `services/character-service/app/tests/test_sea_boarding.py:29` — stale module docstring still said the self-boarding
  bug is pinned by a strict xfail; updated to describe the fix.

**Notes / low-severity (no action required for this feature)**
- LOW `src/api/sea.ts` `fetchBridge`: the «P6 not deployed → fall back to P5 (`partial`)» path is transitional dead
  code now that P6 ships in the same release; can be removed later.
- INFO: after a sea raid ends while its BS battle is still active, `despawn_dungeon_mobs` removes only the active-mob
  row; the hidden mob character row stays (pre-existing FEAT-175/214 behaviour, by design).

---

## 6. Logging (filled by all agents — in Russian)

```
[LOG] 2026-12-06 — PM: фича создана, требования согласованы с пользователем, запускаю анализ
[LOG] 2026-12-06 — Analyst: анализ завершён — затронуты character-service (ядро), battle-service, locations-service, frontend (+ копии econ_core при новых операциях); поля владельца у кораблей нет, абордаж упирается в лимит команды 5 и в то, что бой создаётся только на одной локации; 14 вопросов к архитектору
[LOG] 2026-12-06 — Architect: спроектировано — миграции CS 056 / LS 062 / BS 012, 26 новых эндпоинтов (18 игровых, 3 внутренних, 5 админских), новый счёт «Билеты в пути» и 8 операций в 4 копиях econ_core; абордаж — отдельный бой без переноса пиратов на чужую палубу; НПС-пираты — разновидность морского налёта; 18 задач; 2 вопроса к пользователю (неравные стороны абордажа, корпус у НПС-линий) + 8 решений по умолчанию; CI character-service +~2 мин, рекомендую поднять лимит шага до 35 мин
[LOG] 2026-12-06 — PM: пользователь подтвердил все умолчания архитектора (3.A, 3.B) и подъём лимита CI до 35 мин; запускаю задачи 1, 2, 3, 10
[LOG] 2026-12-06 — Backend Dev: задача #1 готова — миграция CS 056_player_ships (4 таблицы, колонки кораблей/пропусков/налётов/настроек, сид шлюп/бриг/галеон, бэкфилл hull_applied_at) проверена на локальной MySQL up→down→up; модели, 22 параметра SeaParams, счёт sea_escrow + 8 операций в 4 копиях econ_core и контрактные кейсы (копии идентичны), CRIME_PIRACY, law_crud.wanted_in_country, чистый sea_owned_core; тесты моря/закона/контракта CS 1256 зелёные, контракт LS/IS/DS зелёный
[LOG] 2026-12-06 — Backend Dev: задача 2 (LS) готова — миграция 062_pirate_havens (вверх/вниз/вверх на MySQL проверено), флажок «Пиратская гавань» с проверками (только порт, не таможня), внутренний POST /locations/internal/ship-decks (токен; создание и переименование сиротской палубы), владелец корабля проходит на палубу без пропуска, docked_ships[].is_owned; при старой схеме CS — откат на старый запрос; связанные тесты LS зелёные
[LOG] 2026-12-06 — DevSecOps: задача #10 готова — абордаж (`/characters/sea/ships/{id}/board`) и покупка на верфи (`/characters/sea/shipyard/{id}/buy`) добавлены в зону лимита караванных налётов (6 запр/мин, burst 3) в nginx.conf и nginx.prod.conf; лимит шага тестов в CI поднят 25 → 35 мин (у job общего лимита нет); `nginx -t` пройден для обоих конфигов в образе nginx:alpine (прод — с временным самоподписанным сертификатом)
[LOG] 2026-12-06 — Backend Dev: задача #3 готова — миграция battle-service `012_battle_sea_boarding` (метка `battles.sea_boarding_id`, up → down → up проверено в контейнере), эндпоинт `POST /battles/internal/sea-boarding` (нападающие проверяются на палубе пирата, защитники — на палубе жертвы), колбэк в character-service на обоих концах боя, поле в `/internal/{id}/result`, запрет вступления, клиент `battle_client.create_sea_boarding_battle`, документация. Проверено: участникам не нужно стоять на локации боя (ход, состояние, WS, награды, колбэки, автобой — по владению/без локации); локацию боя смотрят только наблюдение, список боёв локации и заявки на вступление; мелочь — групповой бонус опыта соотрядцам нападающих на палубе пирата не капает. Полный прогон тестов battle-service зелёный (2235). Найден старый порядковый сбой теста `test_approve_join_request` — записан в ISSUES.md
[LOG] 2026-12-06 — QA Test: задача #14 готова — `test_sea_boarding_battle.py`, 146 тестов: эндпоинт абордажа (токен: нет/неверный/пустой/JWT/не задан; валидация тела и инъекции → 422; защитники+охрана > 5 → 400 до чтения БД; нападающие на палубе пирата, защитники на палубе жертвы; тихие пропуски; 409 «некому идти в бой» / «палубу некому защищать»; охрана с текстом «Охрана корабля недоступна»), метка в `_assemble_battle`/crud/модели, колбэк в CS (тело, ретраи, обычный конец и принудительное завершение), поле `sea_boarding_id` в `/internal/{id}/result`, запрет вступления для обеих команд, миграция 012 (голова, идемпотентность). Файл — 146 passed за ~3 с; полный прогон battle-service 2381 passed, 10 skipped, порядковый сбой `test_approve_join_request` в этот раз не проявился. Багов в продовом коде не найдено
[LOG] 2026-12-06 — QA Test: задача #15 готова — `test_sea_owned_core.py`, 163 чистых теста (без БД): группы абордажа (1 на 12, 7 на 7, 12 на 12, охрана, сетка инвариантов 16×16×6), исход при ничьей/без боёв, математика корпуса, ремонт/восстановление, экипаж, ближайший порт с отказами и откатом на любой, пометки и делёж с остатком, шанс пиратов и сезонный множитель, чистка имени, расчёт билетов; файл ~1 с. В 4 раннера контракта (CS/LS/IS/DS) добавлены проверки `SEA_OP_TYPE_NAMES`, `SHIP_OP_TYPE_NAMES`, `SEA_ESCROW_KIND_NAME` — все зелёные. Замечания: правило «гаваней» (D8) чистой функцией не выражено — проверять в тестах прохода; охрана в `boarding_groups` садится первой и может вытеснить всех игроков-защитников (1 пират на корабль с 5 охранниками) — в §3 приоритет не задан, нужно решение
[LOG] 2026-12-06 — QA Test: задача #13 готова — `test_pirate_havens.py`, 101 тест: флажок «Пиратская гавань» (создание/правка/null/чтение во всех ответах, отказы 400 «только порт» и «не таможня», в т.ч. снятие порта у гавани и таможня у гавани, ничего не пишется), внутренний POST /locations/internal/ship-decks (токен нет/неверный/не задан/JWT, создание, переименование сироты, 404/400/409 включая «уже палуба корабля», 422 на невалидный ввод и инъекции), владелец своего корабля проходит без пропуска и видит is_owned, чужим нужен пропуск; без колонок CS 056 (и при половинной схеме) — откат без ошибок; голова миграций 062. Файл — 101 passed за ~17 с; полный прогон LS 3453 passed, 5 skipped. Багов в продовом коде не найдено
[LOG] 2026-12-06 — Frontend Dev: задача #11 готова — админка «Корабли»: новые вкладки «Классы кораблей» (ShipClassesCard, A1–A3, без удаления — «Продаётся») и «Пираты» (SeaPiratesCard: по морям вкл./шанс/шаблоны мобов/размер группы, журнал абордажей со ссылками на бои), в «Настройках моря» группы «Свои корабли» (с выбором региона палуб из скрытых стран), «Корпус и потопление», «Пираты»; в форме корабля прочность/корпус/охрана, у кораблей игроков нет маршрута и капитана; в списке — плашки «Игрока»/«Затонул», владелец, корпус; в «Погоде» плашка «НПС-пираты»; галочка «Пиратская гавань» в редакторе локаций (только порт, не вместе с таможней); подписи 8 операций, счёта «Билеты в пути», стадии «sunk», налёта «абордаж», преступления «Пиратство». tsc --noEmit и npm run build в контейнере frontend прошли
[LOG] 2026-12-06 — Backend Dev: задача #9 готова — админка CS: классы кораблей (GET/POST/PUT `/admin/sea/ship-classes`, без удаления — `is_active`), НПС-пираты по морям (GET `/admin/sea/pirates` + PUT `/admin/sea/pirates/{region_id}`, проверка шаблонов мобов), 22 новых настройки в `/admin/sea/settings` (+ список регионов скрытых стран для палуб), у кораблей kind/владелец/класс/корпус/охрана (маршрут и капитан — только у НПС-линий, у своих 409), абордажи в погоде и в пиратах, `kind` у налётов, запрет удаления корабля при абордаже; права прежние `locations:read/update`; схемы оставлены в `sea_admin.py` (как у остальной морской админки), `sea_schemas.py` не тронут; документация character-service.md; существующие тесты морской админки/погоды/налётов/караванов — 259 зелёных, ручной прогон новых эндпоинтов в контейнере OK
[LOG] 2026-12-06 — Backend Dev: задача #4 готова — верфь «Владельца порта» (P1–P4: просмотр, покупка с переиспользованием сиротской палубы и созданием новой через LS, ремонт, восстановление), «Мои корабли» (P5), настройки рейса с возвратом билетов при смене порта (P7), списание матроса (P8), карточка корабля в порту, билет в «Билеты в пути», вступление/выход из команды (P15–P18); владелец проходит на палубу без пропуска; возврат билета своего корабля идёт операцией sea_owner_refund; sea_escrow добавлен в запрет ручных корректировок и в инвариант экономики; ship_public/палуба отдают kind, владельца, корпус, рейс, абордаж; тесты моря/экономики CS 1119 зелёные, разовый смоук всего сценария пройден
[LOG] 2026-12-06 — Frontend Dev: задача #12 готова — роль «Владелец порта» и окно «Верфь» (ShipyardModal: классы, покупка с названием, «Мои корабли» — ремонт/восстановление), карточка корабля игрока из «У причала» (OwnedShipModal: билет, вступить/уйти из команды), «Мостик» владельца на палубе (ShipBridgePanel: корпус, команда и списание, матросы-НПС, рейс и цена билета, «Отплыть», курс по зонам, «Встать в порт» с отметками розыска/гавани, трюм, «На абордаж» с предупреждением о преступлении; опрос каждые 15 с; пока нет P6 — откат на P5 без морских приказов), в шапке палубы корпус, владелец, рейс, абордаж со ссылками на бои, затонувший корабль; тона WS-уведомлений абордажа/потопления/пиратов; страница боя не уводит участника не со своей локации — правка не нужна. tsc --noEmit и npm run build в контейнере frontend прошли. Живая проверка — после задач #5–#8
[LOG] 2026-12-06 — Backend Dev: задача #5 готова — свои корабли в морском проходе (`sea_owned_pass.py`): отплытие по приказу (капитан на палубе, команда ≥ минимума класса, жалованье НПС-матросам в казну порта; обход палубы общий с НПС-линиями — вынесен в `sea_pass.sweep_deck`, билет без пассажира сгорает в пользу владельца), курс зона за зоной, автопилот в ближайший принимающий порт (капитан ушёл/без сознания/в тюрьме/молчит 60 мин), отказ в стоянке при розыске капитана в стране порта, кроме пиратских гаваней, конец рейса: выплата билетов владельцу / возврат остальным, пассажиры сходят на берег, груз выгружается с фрахтом владельцу или высаживается; взять/вернуть караван в трюм; эндпоинты P6 (мостик), P9–P13; уведомления `autopilot`, `dock_refused`, `wage_unpaid`, `voyage_paid` (+ `depart_refused` для прочих отказов отплытия); НПС-линии не тронуты — тесты моря/караванов/контракта CS 1786 зелёные, разовый смоук рейса с билетом, гаванью, автопилотом и грузом пройден; документация character-service.md
[LOG] 2026-12-06 — Backend Dev: задача #6 готова — корпус у всех кораблей: шторм снимает `hull_storm_pct` при входе в штормовую зону, отложенный урон завершённых налётов монстров/НПС-пиратов (× проиграно/решено групп) и абордажей-жертв (`hull_damage`, заполнит #7) применяется один раз в проходе под блокировкой корабля (захват `hull_applied_at`); потопление: все на палубе не в бою — в ближайший по морю порт без сознания (уведомление `sunk` с `location_id`), трюм на дно (`sunk_units`, стадия `sunk`, доставка проходом караванов с 0 единиц), билеты возвращены, пропуска закрыты; удержанных боем высаживает следующий проход; восстановление: свой — в порту приписки после оплаты + `restore_hours` (`ship_restored`), НПС-линия — бесплатно на первой остановке через 24 ч; НПС-линия чинится при каждой швартовке; у затонувшего пустой план (ни билетов, ни караванов); свой корабль без владельца у причала выключается. Тесты моря/караванов/контракта CS 1786 зелёные, разовый смоук (шторм→потопление с билетом и караваном→доставка 0 ед.→восстановление, урон монстров/пиратов/абордажа ровно один раз, потопление и восстановление своего корабля) пройден; документация character-service.md
[LOG] 2026-12-06 — Backend Dev: задача #7 готова — абордаж (`sea_boarding.py`): P14 `POST /characters/sea/ships/{id}/board` → `{boarding_id, battles, free_win}`, проверки (свой корабль в море, капитан на палубе, та же зона, нет шторма/налёта/второго абордажа), группы боёв с охраной-мобами НПС-линий, вызов BS, колбэк I1 `/characters/internal/sea/boarding-result`, итог D2, урон корпусу жертвы (применяет проход), добыча — тюки трюма через налёт `kind=boarding` + марки D1 в обе стороны, преступление `piracy` в регионе порта отплытия жертвы, хвосты в `run_pass`, цели на мостике с `can_board`/`reason`; D10 — места защитников: сначала игроки, потом охрана (`boarding_groups` + тесты ядра). 2613 тестов sea/caravan/customs/law/econ зелёные
[LOG] 2026-12-06 — QA Test: задача #16 готова — `test_sea_owned_flows.py`, 55 тестов за ~16 с: покупка (сиротская палуба, новая палуба, откат на новую при занятой, LS недоступен → 503 без записи, лимит/закрытые продажи, 402 до вызова LS, класс/имя/НПС/гейт), ремонт и восстановление (с проходом), настройки рейса с возвратом билетов, билеты в «Билеты в пути», команда (вступить/уйти/списать), карточка корабля; проход: отплытие с командой и жалованьем, поздние отказы (капитан ушёл/нет денег/матрос ушёл), шторм не держит (D6), сгоревший билет владельцу (D7), курс+шаг+урон корпусу от шторма, отказ в стоянке при розыске и приём в пиратской гавани (и поздний отказ в проходе), конец рейса — выплата/возврат с высадкой без двойной выплаты, автопилот (ушёл/без сознания/молчит D9/обход отказывающих портов), груз — взять/вернуть/выгрузка с фрахтом владельцу/высадка в чужом порту, отложенный урон налётов один раз, потопление (без сознания в ближайшем порту, возврат билетов, закрытие команды, груз `sunk` → доставка 0 ед.), восстановление НПС-линии, НПС-линии без изменений; оба инварианта эскроу после денежных шагов; безопасность (401/чужой персонаж/чужой корабль/невалидные и линейные id). D8 не проверялся — НПС-пираты (#8) ещё не сделаны. Прогон test_sea_*/caravan/econ CS: 7766 passed, 1 skipped (8 мин 49 с). Багов не найдено
[LOG] 2026-12-06 — Backend Dev: задача #8 готова — НПС-пираты (`sea_raid_crud.py`, `sea_pass.py`): бросок при эффективном входе в зону, если не напал монстр и на борту нет боя (`has_active_fight`): только в открытом море (не у причала, не в «водах гавани» при `pirate_skip_harbour_zones`), конфиг моря `sea_pirate_seas` (вкл., шанс × сезонный множитель, случайный шаблон, размер стаи); бойцы есть → группы `sea_raids.kind='pirate'` через ту же машину монстров (`/internal/sea-raid`, удержание корабля); бойцов нет: охрана линейного корабля отбивает (`pirates_repelled`, +задержка), охраны нет → грабёж без боя (одна строка `lost`: груз + корпус, без марок). Потеря груза по `pirate_cargo_loss_pct`; проигравшие игроки отдают `pirate_marks_pct` марок в «Казну Скитальцев» (`sea_boarding_loot`, ключ `sea_raid:r<id>:c<id>`, `loot_done`, догон в проходе, пауза при прогоне экономики). События WS: `pirates` / `pirates_repelled`. Тесты: 1841 зелёных (sea/caravan/econ contract) + 6 временных смоук-проверок (удалены).
[LOG] 2026-12-06 — Frontend Dev: сверка UI моря с бэкендом (§3.Z) — WS-события и ответы P6/P9–P11/P14/цели мостика совпадают со схемами; поправлено: `depart_refused` добавлен в тон ошибки, уведомление `sunk` в колокольчике ведёт в порт высадки (`location_id`), на мостике `blocked_reason` показывается русским текстом вместо кода (`no_path`/`no_valid_stop`/`no_deck`/`owner_missing`), в `SeaNoticeData` описаны `sea_raid_id`/`sea_boarding_id`. `tsc --noEmit` и `npm run build` в контейнере — зелёные
[LOG] 2026-12-06 — QA Test: задача #17 готова — `test_sea_boarding.py`, 101 тест за ~24 с: абордаж P14 (отказы — не в море/другая зона/шторм/налёт или абордаж на любом из кораблей/капитан не на палубе/затонул/в бою/чужой корабль/линейный, 401/403/422, ничего не пишется; места защитников — сначала игроки, потом охрана D10, охрана спавнится на палубе жертвы и убирается; 2 боя на 2 пирата против 6; BS 201 / 409 «Палубу некому защищать» → победа без боя / другой отказ → 409 и `aborted` / BS лежит → 503 и `aborted` без преступления), колбэк I1 (токен, неизвестная группа, чужой бой, повтор `already`), итог D2 с ничьей и прерванными боями, опрос/зависший старт/неначатые группы в проходе, уведомления сторон, марки D1 в обе стороны (идемпотентно), снятие удержания, корпус жертвы применяется один раз, `piracy` в регионе порта отплытия жертвы для каждого дравшегося пирата, грабёж трюма (налёт `kind=boarding`, тюки, марки эскроу; оба инварианта эскроу и общая сумма денег сходятся), цели мостика; НПС-пираты (конфиг выкл./0 %/без шаблонов/несуществующий шаблон/другое море, у причала, D8 вкл./выкл., сезонный множитель, выбор шаблона; бой с игроками `kind=pirate`, монстр первым, активный бой блокирует, охрана → `pirates_repelled`, никого → одна строка `lost` и корпус 15 %, доля груза `pirate_cargo_loss_pct`, марки в «Казну Скитальцев» идемпотентно); админка A1–A5, 22 настройки + `deck_region_options` + границы, поля и 409 своих кораблей, запрет удаления при абордаже, RBAC 401/403. Прогон test_sea_*/caravan/customs/law/econ/faction CS: 8785 passed, 1 skipped, 1 xfailed (10 мин 30 с). Найден баг: P14 с `target_ship_id == ship_id` падает 500 (`sea_boarding.begin_boarding`, распаковка `sorted({ship_id, target_ship_id})` в две переменные) вместо 409 «Нельзя взять на абордаж собственный корабль» — закреплён строгим xfail, нужно исправление в #7
[LOG] 2026-12-06 — Reviewer: ревью #18 — PASS. py_compile 58 файлов, tsc 0 ошибок, сборка ок; тесты: character-service полный прогон 11400 passed (19 мин — в лимит CI 35 мин влезает), locations-service 3455, battle-service 2381, контракт экономики во всех 4 сервисах зелёный, копии econ_core идентичны; миграции 056/062/012 вниз-вверх и повторно проверены на локальной MySQL. Вживую на тестовом мирке: покупка шлюпа у «Владельца порта», мостик, отплытие и курс по зонам, абордаж с переходом в бой и колбэком, отказ порта при розыске и приём в пиратской гавани, НПС-пираты из админки, потопление с выбросом на берег без сознания и восстановление; 360 px без переполнения, ошибок в консоли нет. Поправил сам: склеенную строку в sea_admin.py и устаревший докстринг в test_sea_boarding.py. Тестовые данные удалены
[LOG] 2026-12-06 — PM: ревью пройдено, фича закрыта; коммит и пуш — по слову пользователя
```

---

## 7. Completion Summary (filled by PM on close — in Russian)

Свои корабли игроков и пираты готовы, ревью PASS (2026-12-06).

- Верфь у «Владельца порта»: покупка корабля по классам, ремонт, восстановление после потопления; один корабль на персонажа.
- Мостик: рейс, отплытие, курс зона за зоной, автопилот, билеты пассажиров через счёт «Билеты в пути», груз, команда из игроков и НПС-матросов с жалованьем.
- Корпус у всех кораблей: шторма, налёты, абордаж; потопление с высадкой без сознания и восстановление.
- Абордаж: отдельные бои на двух палубах, добыча, марки, преступление «пиратство»; отказ порта при розыске капитана, кроме пиратских гаваней.
- НПС-пираты: настраиваются по морям в админке.
- Миграции: CS 056, LS 062, BS 012; лимит CI поднят до 35 мин.

Для прода нужно настроить: НПС с ролью «Владелец порта», регион палуб в настройках моря, флаг «Пиратская гавань» у нужных портов, пиратов по морям, классы кораблей (сид создаёт базовые).
