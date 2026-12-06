"""FEAT-217 own player ships, hull / sinking, boarding and NPC pirates — pure rules (no DB, no clock, no RNG;
features/FEAT-217 §3.3, §3.4, §3.7).

* constants: ship kinds, the ``sunk`` status, the open sailor pass of an own ship's crew, boarding / boarding-group /
  raid-kind statuses, the «Владелец порта» NPC role, the ``piracy`` crime alias, admin ranges of the ship classes,
  merchant guards, owner settings and NPC pirate seas (the 22 ``sea_settings`` ranges live in ``sea_core`` and are
  aliased here), the seeded ship classes (mirrored by migration 056);
* helpers: boarding groups (§3.A-1) and outcome (D2), hull maths, repair / restore costs, crew counting, the nearest
  port by sea zones (BFS), the docking refusal, boarding marks, NPC pirate chance, ship-name cleaning and the ticket
  settlement of an own ship's voyage.
"""

import math
import re
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import law_core
import sea_core

# ---------------------------------------------------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------------------------------------------------

# sea_ships.kind
KIND_LINE = "line"            # NPC line ship with a schedule (FEAT-213)
KIND_OWNED = "owned"          # a player's own ship: no schedule, the owner is the captain
SHIP_KINDS = (KIND_LINE, KIND_OWNED)

# sea_ships.status (docked / sailing live in sea_core)
STATUS_SUNK = "sunk"

# last_trip of an own ship's crew pass (``sailor`` pass that never ends by itself); = 2^31 − 1 (INT max)
OPEN_TRIP = 2 ** 31 - 1

# NPC role selling / repairing / restoring own ships
PORT_OWNER_ROLE = "port_owner"

# the crime of a player pirate (alias; law_core is the source of truth)
CRIME_PIRACY = law_core.CRIME_PIRACY

# sea_raids.kind
RAID_KIND_MONSTER = "monster"
RAID_KIND_PIRATE = "pirate"
RAID_KINDS = (RAID_KIND_MONSTER, RAID_KIND_PIRATE)

# econ_caravan_raids.kind of a caravan plundered by a boarding / econ_caravans.sea_stage of a sunk caravan
CARAVAN_RAID_KIND_BOARDING = "boarding"
CARAVAN_SEA_STAGE_SUNK = "sunk"

# sea_boardings.status
BOARDING_STARTING = "starting"
BOARDING_FIGHTING = "fighting"
BOARDING_WON = "won"              # the pirates won
BOARDING_REPELLED = "repelled"    # the defenders won (or a tie)
BOARDING_ABORTED = "aborted"      # no battle was decided
BOARDING_ACTIVE_STATUSES = (BOARDING_STARTING, BOARDING_FIGHTING)
BOARDING_FINAL_STATUSES = (BOARDING_WON, BOARDING_REPELLED, BOARDING_ABORTED)

# sea_boarding_groups.status
GROUP_STARTING = "starting"
GROUP_FIGHTING = "fighting"
GROUP_WON = "won"                 # the attackers won this battle
GROUP_LOST = "lost"               # the attackers lost this battle
GROUP_ABORTED = "aborted"
GROUP_EXPIRED = "expired"
GROUP_FREE_WIN = "free_win"       # BS: nobody to defend this battle → counts as won by the attackers
GROUP_ACTIVE_STATUSES = (GROUP_STARTING, GROUP_FIGHTING)
GROUP_FINAL_STATUSES = (GROUP_WON, GROUP_LOST, GROUP_ABORTED, GROUP_EXPIRED, GROUP_FREE_WIN)

TEAM_MAX = sea_core.SEA_RAID_TEAM_MAX      # 5 — mirrors battle-service BATTLE_MAX_TEAM_SIZE

# --- admin ranges: ship classes (§3.3) -------------------------------------------------------------------------------
CLASS_CODE_RE = re.compile(r"^[a-z0-9_]{2,32}$")
CLASS_NAME_MAX = 100
CLASS_PRICE_RANGE = (0, 10_000_000)
CLASS_HULL_MAX_RANGE = (1, 100_000)
CLASS_CAPACITY_RANGE = sea_core.CAPACITY_RANGE            # (0, 200)
CLASS_CREW_SLOTS_RANGE = sea_core.CREW_SLOTS_RANGE        # (0, 20)
CLASS_MIN_CREW_RANGE = (1, 20)
CLASS_CARGO_CAPACITY_RANGE = sea_core.CARGO_CAPACITY_RANGE  # (0, 20)
CLASS_ZONE_MINUTES_RANGE = sea_core.ZONE_MINUTES_RANGE    # (1, 1440)
CLASS_REPAIR_PRICE_RANGE = (0, 100_000)
DECK_IMAGE_URL_MAX = 512

# --- ships / owner settings (§3.8) -----------------------------------------------------------------------------------
HULL_RANGE = (0, 100_000)
GUARD_COUNT_RANGE = (0, TEAM_MAX)                         # merchant guards of a line ship
TICKET_PRICE_RANGE = (0, 100_000)
NPC_SAILORS_RANGE = (0, 20)
SHIP_NAME_LEN = (2, 40)

# --- NPC pirate seas (§3.8 A5) ---------------------------------------------------------------------------------------
PIRATE_ATTACK_PCT_RANGE = (0, 100)
PIRATE_TEMPLATES_RANGE = (1, 10)
PIRATE_PACK_SIZE_RANGE = (1, TEAM_MAX)

# --- sea_settings ranges (§3.4; defined in sea_core, aliased for convenience) ----------------------------------------
OWNER_MAX_SHIPS_RANGE = sea_core.OWNER_MAX_SHIPS_RANGE
NPC_SAILOR_WAGE_RANGE = sea_core.NPC_SAILOR_WAGE_RANGE
OWNER_IDLE_MINUTES_RANGE = sea_core.OWNER_IDLE_MINUTES_RANGE
AUTOPILOT_SLOW_MULT_RANGE = sea_core.AUTOPILOT_SLOW_MULT_RANGE
HULL_STORM_PCT_RANGE = sea_core.HULL_STORM_PCT_RANGE
HULL_MONSTER_PCT_RANGE = sea_core.HULL_MONSTER_PCT_RANGE
HULL_PIRATE_PCT_RANGE = sea_core.HULL_PIRATE_PCT_RANGE
HULL_BOARDING_PCT_RANGE = sea_core.HULL_BOARDING_PCT_RANGE
LINE_HULL_MAX_DEFAULT_RANGE = sea_core.LINE_HULL_MAX_DEFAULT_RANGE
SINK_KO_MINUTES_RANGE = sea_core.SINK_KO_MINUTES_RANGE
RESTORE_PCT_RANGE = sea_core.RESTORE_PCT_RANGE
RESTORE_HOURS_RANGE = sea_core.RESTORE_HOURS_RANGE
BOARDING_MARKS_PCT_RANGE = sea_core.BOARDING_MARKS_PCT_RANGE
PIRACY_WANTED_POINTS_RANGE = sea_core.PIRACY_WANTED_POINTS_RANGE
PIRATE_CARGO_LOSS_PCT_RANGE = sea_core.PIRATE_CARGO_LOSS_PCT_RANGE
PIRATE_MARKS_PCT_RANGE = sea_core.PIRATE_MARKS_PCT_RANGE
PIRATE_SKIP_HARBOUR_ZONES_RANGE = sea_core.PIRATE_SKIP_HARBOUR_ZONES_RANGE
PIRATE_SEASON_MULT_RANGE = sea_core.PIRATE_SEASON_MULT_RANGE


@dataclass(frozen=True)
class ShipClassSeed:
    code: str
    name: str
    price: int
    hull_max: int
    capacity: int
    crew_slots: int
    min_crew: int
    cargo_capacity: int
    zone_minutes: int
    repair_price_per_point: int
    sort_order: int


# seeded by migration 056 (insert-if-missing by code; admin-editable afterwards)
DEFAULT_CLASSES: Tuple[ShipClassSeed, ...] = (
    ShipClassSeed("sloop", "Шлюп", 2000, 100, 4, 2, 1, 1, 8, 5, 10),
    ShipClassSeed("brig", "Бриг", 8000, 250, 10, 4, 2, 3, 10, 8, 20),
    ShipClassSeed("galleon", "Галеон", 25000, 500, 20, 8, 4, 6, 12, 12, 30),
)


# ---------------------------------------------------------------------------------------------------------------------
# numbers
# ---------------------------------------------------------------------------------------------------------------------

def _frac(value) -> Fraction:
    """Exact rational of an int / Decimal / Fraction / float / numeric string (None → 0)."""
    if value is None:
        return Fraction(0)
    if isinstance(value, (int, Fraction, Decimal)):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(Decimal(str(value)))
    return Fraction(Decimal(str(value).strip()))


def _pct_frac(pct) -> Fraction:
    """A percentage clamped to [0, 100] as a fraction of 1."""
    return min(Fraction(1), max(Fraction(0), _frac(pct) / 100))


# ---------------------------------------------------------------------------------------------------------------------
# boarding (§3.A-1, D2)
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Group:
    """One boarding battle: ``attackers`` (team 0) vs ``defenders`` (player ids) + ``guards`` guard mobs (team 1)."""
    no: int
    attackers: List[int] = field(default_factory=list)
    defenders: List[int] = field(default_factory=list)
    guards: int = 0

    @property
    def defender_count(self) -> int:
        return len(self.defenders) + self.guards


def _even_sizes(total: int, n: int) -> List[int]:
    """``total`` spread over ``n`` buckets, sizes differ by ≤ 1, the bigger ones first."""
    if n <= 0:
        return []
    base, extra = divmod(max(0, int(total)), n)
    return [base + (1 if i < extra else 0) for i in range(n)]


def boarding_battle_count(attackers: int, defenders: int, cap: int = TEAM_MAX) -> int:
    """``n = min(max(⌈A/cap⌉, ⌈D/cap⌉), A, D)`` (0 when a side is empty). ``defenders`` includes the guard mobs."""
    a, d, cap = max(0, int(attackers)), max(0, int(defenders)), max(1, int(cap))
    if a == 0 or d == 0:
        return 0
    return min(max(math.ceil(a / cap), math.ceil(d / cap)), a, d)


def boarding_groups(attackers: Iterable[int], defenders: Iterable[int], guards: int = 0,
                    cap: int = TEAM_MAX) -> List[Group]:
    """Split a boarding into battles (§3.A-1).

    ``n = boarding_battle_count(A, D)`` with D = defender players + ``guards`` (guard mobs of an NPC line ship).
    Both sides are spread evenly over the n battles (sizes differ by ≤ 1, the bigger groups first). Attackers are
    taken by ascending id. On the defender side the players are seated FIRST by ascending id (D10: players on the deck
    always fight before the guards) and spread evenly over the groups; guard mobs fill the remaining defender seats.
    Whoever does not fit into ``cap · n`` seats of their side stays out of the fight (does not fight, loses no
    marks).
    Empty attackers or no defenders at all → ``[]`` (the caller handles a free plunder / a refusal)."""
    atk = sorted({int(i) for i in attackers})
    dfn = sorted({int(i) for i in defenders})
    g = max(0, int(guards or 0))
    cap = max(1, int(cap))
    n = boarding_battle_count(len(atk), len(dfn) + g, cap)
    if n == 0:
        return []
    atk_sizes = _even_sizes(min(len(atk), cap * n), n)
    def_sizes = _even_sizes(min(len(dfn) + g, cap * n), n)
    players_placed = min(len(dfn), sum(def_sizes))
    player_sizes = _even_sizes(players_placed, n)         # ≤ def_sizes[i] (both front-loaded even splits)
    out: List[Group] = []
    a_pos = d_pos = 0
    for i in range(n):
        players = player_sizes[i]
        out.append(Group(no=i + 1, attackers=atk[a_pos:a_pos + atk_sizes[i]], defenders=dfn[d_pos:d_pos + players],
                         guards=def_sizes[i] - players))
        a_pos += atk_sizes[i]
        d_pos += players
    return out


def boarding_outcome(statuses: Iterable[str]) -> str:
    """D2: the pirates win iff ``won > lost`` (``free_win`` counts as won; aborted / expired are ignored); a tie →
    ``repelled``; no decided battle → ``aborted``. No battle at all (empty list = nobody to defend the deck) →
    ``won``."""
    statuses = list(statuses)
    if not statuses:
        return BOARDING_WON
    won = sum(1 for s in statuses if s in (GROUP_WON, GROUP_FREE_WIN))
    lost = sum(1 for s in statuses if s == GROUP_LOST)
    if won + lost == 0:
        return BOARDING_ABORTED
    return BOARDING_WON if won > lost else BOARDING_REPELLED


# ---------------------------------------------------------------------------------------------------------------------
# hull, repair, restore
# ---------------------------------------------------------------------------------------------------------------------

def hull_damage(hull_max: int, pct, share=1) -> int:
    """``ceil(hull_max × pct/100 × share)``, ``pct`` clamped to [0, 100], ``share`` to [0, 1] (e.g. lost / decided
    groups as a Fraction); 0 when either is 0."""
    s = min(Fraction(1), max(Fraction(0), _frac(share)))
    raw = Fraction(max(0, int(hull_max or 0))) * _pct_frac(pct) * s
    return int(math.ceil(raw)) if raw > 0 else 0


def hull_after(hull: int, hull_max: int, pct, share=1) -> int:
    """The hull after a hit of :func:`hull_damage` (never below 0)."""
    return max(0, int(hull or 0) - hull_damage(hull_max, pct, share))


def repair_cost(hull: int, hull_max: int, price_per_point: int) -> int:
    """Full repair = ``(hull_max − hull) × price_per_point`` (≥ 0)."""
    return max(0, int(hull_max or 0) - max(0, int(hull or 0))) * max(0, int(price_per_point or 0))


def restore_cost(price: int, restore_pct) -> int:
    """Restore after sinking = ``ceil(price × restore_pct / 100)`` (≥ 0)."""
    raw = Fraction(max(0, int(price or 0))) * _pct_frac(restore_pct)
    return int(math.ceil(raw)) if raw > 0 else 0


# ---------------------------------------------------------------------------------------------------------------------
# crew
# ---------------------------------------------------------------------------------------------------------------------

def crew_count(owner_aboard: bool, crew_aboard: int, npc: int) -> int:
    """The working crew of an own ship: the owner (if on the deck) + crew-pass holders on the deck + hired NPCs."""
    return (1 if owner_aboard else 0) + max(0, int(crew_aboard or 0)) + max(0, int(npc or 0))


def crew_ok(owner_aboard: bool, crew_aboard: int, npc: int, min_crew: Optional[int]) -> bool:
    """Enough crew to leave the port: ``crew_count ≥ min_crew`` (min crew ≥ 1; a missing class → 1). The «captain
    on the deck» check is separate (its own refusal)."""
    return crew_count(owner_aboard, crew_aboard, npc) >= max(1, int(min_crew or 1))


def npc_sailors_max(min_crew: Optional[int]) -> int:
    """Hired NPC sailors can cover the minimum crew except the captain: ``max(0, min_crew − 1)`` (≤ 20)."""
    return min(NPC_SAILORS_RANGE[1], max(0, int(min_crew or 1) - 1))


def wage_total(npc: int, wage: int) -> int:
    """Marks for hired NPC sailors of one departure (→ departure port treasury)."""
    return max(0, int(npc or 0)) * max(0, int(wage or 0))


# ---------------------------------------------------------------------------------------------------------------------
# navigation
# ---------------------------------------------------------------------------------------------------------------------

def _bfs(adj: Mapping[int, Sequence[int]], start: int) -> Dict[int, Optional[int]]:
    """Parents of every zone reachable from ``start`` (neighbours visited by ascending id → deterministic paths)."""
    parent: Dict[int, Optional[int]] = {start: None}
    queue = deque([start])
    while queue:
        z = queue.popleft()
        for nb in sorted({int(x) for x in (adj.get(z) or ())}):
            if nb not in parent:
                parent[nb] = z
                queue.append(nb)
    return parent


def _path_to(parent: Mapping[int, Optional[int]], goal: int) -> List[int]:
    out: List[int] = []
    cur: Optional[int] = goal
    while cur is not None:
        out.append(cur)
        cur = parent[cur]
    out.reverse()
    return out


def nearest_port(adj: Mapping[int, Sequence[int]], start_zone: Optional[int],
                 port_zone_by_port: Mapping[int, Optional[int]],
                 accept: Optional[Set[int]] = None) -> Tuple[Optional[int], List[int]]:
    """The nearest port by sea zones from ``start_zone`` and the zone path to its port zone (both ends inclusive;
    ``[start]`` when the ship is already in the port's zone). Ties → the lowest port id. ``accept`` restricts the
    choice to those ports; when it is None or none of them is reachable, the nearest port of any kind is returned
    (the caller sees the fallback as ``port not in accept``). Nothing reachable → ``(None, [])``."""
    if start_zone is None:
        return None, []
    start = int(start_zone)
    parent = _bfs(adj, start)
    dist: Dict[int, int] = {}
    for z in parent:                                       # BFS order: a parent's distance is always known first
        dist[z] = 0 if parent[z] is None else dist[parent[z]] + 1
    candidates = sorted(
        (dist[int(zone)], int(port), int(zone)) for port, zone in port_zone_by_port.items()
        if zone is not None and int(zone) in dist)
    if not candidates:
        return None, []
    if accept:
        accepted = [c for c in candidates if c[1] in {int(a) for a in accept}]
        if accepted:
            candidates = accepted
    _d, port, zone = candidates[0]
    return port, _path_to(parent, zone)


def docking_refused(wanted_in_country: bool, is_haven: bool) -> bool:
    """A port refuses an own ship whose captain is wanted in any region of the port's country — unless the port is a
    pirate haven."""
    return bool(wanted_in_country) and not bool(is_haven)


# ---------------------------------------------------------------------------------------------------------------------
# marks, pirates
# ---------------------------------------------------------------------------------------------------------------------

def marks_take(balance: int, pct) -> int:
    """Marks taken from one loser: ``floor(balance × pct / 100)`` of the (locked) balance, ≥ 0."""
    return int(math.floor(Fraction(max(0, int(balance or 0))) * _pct_frac(pct)))


def split_even(amount: int, n: int) -> List[int]:
    """``n`` equal shares ``floor(amount / n)``; the remainder is NOT distributed (it stays with the loser).
    ``n ≤ 0`` → ``[]``."""
    if int(n) <= 0:
        return []
    return [max(0, int(amount or 0)) // int(n)] * int(n)


def pirate_season_mult(season: Optional[str], params) -> Decimal:
    """NPC pirate multiplier of a game season (``params.pirate_season_mult_<season>``); unknown / None → 1.0."""
    if not season or season not in sea_core.SEASONS:
        return Decimal("1")
    value = getattr(params, f"pirate_season_mult_{season}", None)
    if value is None:
        return Decimal("1")
    value = value if isinstance(value, Decimal) else Decimal(str(value))
    return max(Decimal("0"), value)


def pirate_chance(attack_pct, season_mult) -> Decimal:
    """Chance of an NPC pirate attack on one effective zone entry: ``clamp(attack_pct × mult / 100, 0, 1)``."""
    pct = attack_pct if isinstance(attack_pct, Decimal) else Decimal(str(attack_pct if attack_pct is not None else 0))
    mult = season_mult if isinstance(season_mult, Decimal) else Decimal(
        str(season_mult if season_mult is not None else 1))
    return min(Decimal("1"), max(Decimal("0"), pct * mult / Decimal("100")))


# ---------------------------------------------------------------------------------------------------------------------
# names, tickets
# ---------------------------------------------------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]*>")
_SPACE_RE = re.compile(r"\s+")


def clean_ship_name(raw: Optional[str]) -> Optional[str]:
    """A ship name without HTML (tags removed, stray ``<`` / ``>`` dropped, whitespace collapsed); None unless
    ``2 ≤ len ≤ 40``."""
    if raw is None:
        return None
    text = _TAG_RE.sub("", str(raw)).replace("<", "").replace(">", "")
    text = _SPACE_RE.sub(" ", text).strip()
    lo, hi = SHIP_NAME_LEN
    return text if lo <= len(text) <= hi else None


def _pass_fields(p) -> Tuple[int, Optional[int]]:
    if isinstance(p, (tuple, list)):
        return int(p[0]), (int(p[1]) if p[1] is not None else None)
    to_port = getattr(p, "to_port_id", None)
    return int(getattr(p, "id")), (int(to_port) if to_port is not None else None)


def ticket_settlement(passes: Iterable, docked_port: Optional[int]) -> Tuple[List[int], List[int]]:
    """End of an own ship's voyage: tickets whose destination is the port where the ship docked are paid out to the
    owner, every other ticket is refunded to its passenger. ``passes`` = objects with ``id`` / ``to_port_id`` or
    ``(id, to_port_id)`` pairs; ``docked_port`` None (sinking) → everything refunded. Returns
    ``(payout_ids, refund_ids)``, ascending."""
    payout: List[int] = []
    refund: List[int] = []
    for p in passes:
        pid, to_port = _pass_fields(p)
        if docked_port is not None and to_port is not None and to_port == int(docked_port):
            payout.append(pid)
        else:
            refund.append(pid)
    return sorted(payout), sorted(refund)
