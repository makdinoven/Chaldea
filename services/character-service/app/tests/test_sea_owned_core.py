"""FEAT-217 QA (#15): pure rules of own player ships — ``sea_owned_core`` (no DB, no clock, no RNG).

* constants and the seeded ship classes (§3.3);
* boarding groups (§3.A-1: 1 vs 12, 7 vs 7, guards on the defender side) and the boarding outcome (D2);
* hull maths, repair / restore costs, crew counting (§3.7);
* the nearest port by sea zones with refusals (``accept``) and the fallback, the docking refusal;
* boarding marks: ``marks_take`` (floor) and ``split_even`` (remainder stays with the loser, D1);
* NPC pirate chance and the season multiplier (§3.4);
* ship-name cleaning and the ticket settlement of an own ship's voyage.
"""

from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

import law_core
import sea_owned_core as so


# --------------------------------------------------------------------------------------------- constants

def test_constants():
    assert so.SHIP_KINDS == ("line", "owned")
    assert so.STATUS_SUNK == "sunk"
    assert so.OPEN_TRIP == 2 ** 31 - 1
    assert so.PORT_OWNER_ROLE == "port_owner"
    assert so.CRIME_PIRACY == law_core.CRIME_PIRACY == "piracy"
    assert so.TEAM_MAX == 5
    assert not set(so.BOARDING_ACTIVE_STATUSES) & set(so.BOARDING_FINAL_STATUSES)
    assert not set(so.GROUP_ACTIVE_STATUSES) & set(so.GROUP_FINAL_STATUSES)
    assert so.GUARD_COUNT_RANGE == (0, 5)
    assert so.PIRATE_PACK_SIZE_RANGE == (1, 5)


def test_default_classes_fit_the_admin_ranges():
    codes = [c.code for c in so.DEFAULT_CLASSES]
    assert codes == ["sloop", "brig", "galleon"]
    assert len(set(codes)) == len(codes)

    def within(value, rng):
        return rng[0] <= value <= rng[1]

    for c in so.DEFAULT_CLASSES:
        assert so.CLASS_CODE_RE.match(c.code)
        assert 0 < len(c.name) <= so.CLASS_NAME_MAX
        assert within(c.price, so.CLASS_PRICE_RANGE)
        assert within(c.hull_max, so.CLASS_HULL_MAX_RANGE)
        assert within(c.capacity, so.CLASS_CAPACITY_RANGE)
        assert within(c.crew_slots, so.CLASS_CREW_SLOTS_RANGE)
        assert within(c.min_crew, so.CLASS_MIN_CREW_RANGE)
        assert within(c.cargo_capacity, so.CLASS_CARGO_CAPACITY_RANGE)
        assert within(c.zone_minutes, so.CLASS_ZONE_MINUTES_RANGE)
        assert within(c.repair_price_per_point, so.CLASS_REPAIR_PRICE_RANGE)
        # the owner + crew slots + hired NPCs can always reach the minimum crew
        assert c.min_crew <= 1 + c.crew_slots + so.npc_sailors_max(c.min_crew)


# --------------------------------------------------------------------------------------------- boarding groups

@pytest.mark.parametrize("a,d,cap,expected", [
    (0, 5, 5, 0), (5, 0, 5, 0), (0, 0, 5, 0),
    (1, 12, 5, 1), (12, 1, 5, 1), (7, 7, 5, 2), (5, 5, 5, 1), (6, 5, 5, 2),
    (12, 12, 5, 3), (11, 3, 5, 3), (25, 25, 5, 5), (3, 3, 1, 3), (-1, 3, 5, 0),
])
def test_boarding_battle_count(a, d, cap, expected):
    assert so.boarding_battle_count(a, d, cap) == expected


def test_boarding_groups_1_vs_12_only_five_defenders_fight():
    groups = so.boarding_groups([7], range(101, 113))
    assert len(groups) == 1
    g = groups[0]
    assert (g.no, g.attackers, g.defenders, g.guards) == (1, [7], [101, 102, 103, 104, 105], 0)
    assert g.defender_count == 5


def test_boarding_groups_12_vs_1():
    groups = so.boarding_groups(range(1, 13), [500])
    assert [(g.attackers, g.defenders) for g in groups] == [([1, 2, 3, 4, 5], [500])]


def test_boarding_groups_7_vs_7_two_even_battles():
    groups = so.boarding_groups(range(1, 8), range(11, 18))
    assert [(g.no, g.attackers, g.defenders) for g in groups] == [
        (1, [1, 2, 3, 4], [11, 12, 13, 14]),
        (2, [5, 6, 7], [15, 16, 17]),
    ]


def test_boarding_groups_sort_and_dedupe_ids():
    groups = so.boarding_groups([3, 1, 3, 2], [9, 8, 8])
    assert [(g.attackers, g.defenders) for g in groups] == [([1, 2, 3], [8, 9])]


def test_boarding_groups_empty_sides():
    assert so.boarding_groups([], [1, 2]) == []
    assert so.boarding_groups([1], []) == []
    assert so.boarding_groups([1], [], guards=0) == []


def test_boarding_groups_guards_alone_defend():
    groups = so.boarding_groups([1, 2], [], guards=2)
    assert [(g.attackers, g.defenders, g.guards) for g in groups] == [([1, 2], [], 2)]


def test_boarding_groups_players_placed_first_then_guards():
    # D10: players take their seats first by ascending id, guard mobs fill the remaining seats
    groups = so.boarding_groups([1, 2, 3], [11, 10], guards=3)
    assert [(g.attackers, g.defenders, g.guards) for g in groups] == [([1, 2, 3], [10, 11], 3)]

    groups = so.boarding_groups(range(1, 7), [40, 30, 20, 10], guards=5)
    assert [(g.attackers, g.defenders, g.guards) for g in groups] == [
        ([1, 2, 3], [10, 20], 3),
        ([4, 5, 6], [30, 40], 2),
    ]


def test_boarding_groups_players_crowd_out_guards():
    # D10: 1 attacker vs a line ship with 5 guards and 3 players: one 1-vs-5 battle, all 3 players fight + 2 guards
    groups = so.boarding_groups([1], [10, 11, 12], guards=5)
    assert [(g.attackers, g.defenders, g.guards) for g in groups] == [([1], [10, 11, 12], 2)]
    # 6 players and 5 guards against one pirate: only players fight
    groups = so.boarding_groups([1], range(10, 16), guards=5)
    assert [(g.attackers, g.defenders, g.guards) for g in groups] == [([1], [10, 11, 12, 13, 14], 0)]


def test_boarding_groups_invariants_over_a_grid():
    for a in range(0, 16):
        for d in range(0, 16):
            for guards in range(0, 6):
                atk = list(range(1, a + 1))
                dfn = list(range(100, 100 + d))
                groups = so.boarding_groups(atk, dfn, guards=guards)
                n = so.boarding_battle_count(a, d + guards)
                assert len(groups) == n, (a, d, guards)
                if n == 0:
                    continue
                assert [g.no for g in groups] == list(range(1, n + 1))
                a_sizes = [len(g.attackers) for g in groups]
                d_sizes = [g.defender_count for g in groups]
                for sizes in (a_sizes, d_sizes):
                    assert all(1 <= s <= so.TEAM_MAX for s in sizes), (a, d, guards, sizes)
                    assert max(sizes) - min(sizes) <= 1
                    assert sizes == sorted(sizes, reverse=True)
                placed_atk = [i for g in groups for i in g.attackers]
                placed_dfn = [i for g in groups for i in g.defenders]
                assert placed_atk == atk[:len(placed_atk)]                     # ascending, no gaps / repeats
                assert placed_dfn == dfn[:len(placed_dfn)]
                assert len(placed_atk) == min(a, so.TEAM_MAX * n)
                assert sum(d_sizes) == min(d + guards, so.TEAM_MAX * n)
                assert len(placed_dfn) == min(d, sum(d_sizes))                 # D10: players first
                assert sum(g.guards for g in groups) == sum(d_sizes) - len(placed_dfn)


def test_boarding_groups_custom_cap():
    groups = so.boarding_groups([1, 2, 3], [4, 5, 6], cap=1)
    assert [(g.attackers, g.defenders) for g in groups] == [([1], [4]), ([2], [5]), ([3], [6])]


# --------------------------------------------------------------------------------------------- boarding outcome

@pytest.mark.parametrize("statuses,expected", [
    ([], so.BOARDING_WON),                                       # nobody to defend → free plunder
    (["won"], so.BOARDING_WON),
    (["free_win"], so.BOARDING_WON),
    (["lost"], so.BOARDING_REPELLED),
    (["won", "lost"], so.BOARDING_REPELLED),                     # tie → defenders
    (["free_win", "lost"], so.BOARDING_REPELLED),
    (["won", "won", "lost"], so.BOARDING_WON),
    (["won", "lost", "lost"], so.BOARDING_REPELLED),
    (["won", "aborted", "expired"], so.BOARDING_WON),            # aborted / expired ignored
    (["lost", "aborted"], so.BOARDING_REPELLED),
    (["aborted", "expired"], so.BOARDING_ABORTED),
    (["aborted"], so.BOARDING_ABORTED),
])
def test_boarding_outcome(statuses, expected):
    assert so.boarding_outcome(statuses) == expected
    assert so.boarding_outcome(iter(statuses)) == expected


# --------------------------------------------------------------------------------------------- hull, repair, restore

@pytest.mark.parametrize("hull_max,pct,share,expected", [
    (100, 15, 1, 15),
    (250, 15, 1, 38),                     # 37.5 → ceil
    (100, 15, Fraction(1, 3), 5),
    (100, 10, Fraction(1, 3), 4),         # 3.33 → ceil
    (100, 150, 1, 100),                   # pct clamped to 100
    (100, -5, 1, 0),
    (100, 15, 2, 15),                     # share clamped to 1
    (100, 15, -1, 0),
    (100, 15, 0, 0),
    (100, Decimal("12.5"), 1, 13),
    (100, "7.25", 1, 8),
    (1000, 0.1, 1, 1),
    (0, 50, 1, 0),
    (None, 50, 1, 0),
    (100, None, 1, 0),
])
def test_hull_damage(hull_max, pct, share, expected):
    assert so.hull_damage(hull_max, pct, share) == expected


@pytest.mark.parametrize("hull,hull_max,pct,share,expected", [
    (100, 100, 15, 1, 85),
    (50, 250, 15, 1, 12),
    (10, 100, 15, 1, 0),                  # never below 0
    (0, 100, 15, 1, 0),
    (100, 100, 0, 1, 100),
    (None, 100, 15, 1, 0),
    (90, 100, 30, Fraction(1, 2), 75),
])
def test_hull_after(hull, hull_max, pct, share, expected):
    assert so.hull_after(hull, hull_max, pct, share) == expected


def test_hull_after_default_share_is_one():
    assert so.hull_after(100, 100, 20) == 80


@pytest.mark.parametrize("hull,hull_max,price,expected", [
    (80, 100, 5, 100),
    (100, 100, 5, 0),
    (120, 100, 5, 0),
    (-5, 100, 2, 200),
    (0, 250, 8, 2000),
    (50, 100, None, 0),
    (50, 100, -3, 0),
])
def test_repair_cost(hull, hull_max, price, expected):
    assert so.repair_cost(hull, hull_max, price) == expected


@pytest.mark.parametrize("price,pct,expected", [
    (2000, 30, 600),
    (25000, 33, 8250),
    (1001, 33, 331),                      # 330.33 → ceil
    (8000, Decimal("12.5"), 1000),
    (100, 0, 0),
    (100, 150, 100),
    (0, 50, 0),
    (None, 50, 0),
    (-10, 50, 0),
])
def test_restore_cost(price, pct, expected):
    assert so.restore_cost(price, pct) == expected


# --------------------------------------------------------------------------------------------- crew

@pytest.mark.parametrize("owner,crew,npc,expected", [
    (True, 2, 1, 4), (False, 0, 0, 0), (True, 0, 0, 1), (False, 3, 0, 3), (True, -3, None, 1), (False, None, 2, 2),
])
def test_crew_count(owner, crew, npc, expected):
    assert so.crew_count(owner, crew, npc) == expected


@pytest.mark.parametrize("owner,crew,npc,min_crew,expected", [
    (True, 0, 0, 1, True),
    (False, 0, 0, 1, False),
    (True, 1, 0, 2, True),
    (True, 0, 1, 2, True),
    (True, 0, 0, 2, False),
    (True, 1, 2, 4, True),
    (True, 1, 1, 4, False),
    (True, 0, 0, None, True),             # missing class → 1
    (True, 0, 0, 0, True),                # min crew is at least 1
    (False, 0, 0, 0, False),
])
def test_crew_ok(owner, crew, npc, min_crew, expected):
    assert so.crew_ok(owner, crew, npc, min_crew) is expected


@pytest.mark.parametrize("min_crew,expected", [(1, 0), (2, 1), (4, 3), (None, 0), (0, 0), (30, 20)])
def test_npc_sailors_max(min_crew, expected):
    assert so.npc_sailors_max(min_crew) == expected


@pytest.mark.parametrize("npc,wage,expected", [(3, 10, 30), (0, 10, 0), (-1, 10, 0), (2, None, 0), (None, 5, 0)])
def test_wage_total(npc, wage, expected):
    assert so.wage_total(npc, wage) == expected


# --------------------------------------------------------------------------------------------- nearest port

#   1 ─ 2 ─ 4 ─ 5
#    \     /
#      3 ─
ADJ = {1: [3, 2], 2: [1, 4], 3: [1, 4], 4: [2, 3, 5], 5: [4], 9: []}
PORTS = {100: 4, 101: 5, 102: None, 103: 99}      # 102 has no zone, 103's zone is unreachable


def test_nearest_port_any():
    assert so.nearest_port(ADJ, 1, PORTS) == (100, [1, 2, 4])     # neighbours by ascending id → via 2


def test_nearest_port_already_in_port_zone():
    assert so.nearest_port(ADJ, 4, PORTS) == (100, [4])


def test_nearest_port_accept_skips_refusing_ports():
    assert so.nearest_port(ADJ, 1, PORTS, accept={101}) == (101, [1, 2, 4, 5])


def test_nearest_port_accept_unreachable_falls_back_to_any():
    assert so.nearest_port(ADJ, 1, PORTS, accept={103}) == (100, [1, 2, 4])
    assert so.nearest_port(ADJ, 1, PORTS, accept={102}) == (100, [1, 2, 4])


def test_nearest_port_empty_accept_means_any():
    assert so.nearest_port(ADJ, 1, PORTS, accept=set()) == (100, [1, 2, 4])
    assert so.nearest_port(ADJ, 1, PORTS, accept=None) == (100, [1, 2, 4])


def test_nearest_port_tie_lowest_port_id():
    assert so.nearest_port(ADJ, 1, {7: 3, 5: 2}) == (5, [1, 2])
    assert so.nearest_port(ADJ, 1, {8: 4, 6: 4}) == (6, [1, 2, 4])  # two ports in one zone
    assert so.nearest_port(ADJ, 1, {7: 3, 5: 2}, accept={7}) == (7, [1, 3])


def test_nearest_port_nothing_reachable():
    assert so.nearest_port(ADJ, None, PORTS) == (None, [])
    assert so.nearest_port(ADJ, 9, PORTS) == (None, [])
    assert so.nearest_port(ADJ, 1, {}) == (None, [])
    assert so.nearest_port({}, 42, {1: 42}) == (1, [42])            # zone without neighbours but a port in it


@pytest.mark.parametrize("wanted,haven,expected", [
    (False, False, False), (False, True, False), (True, False, True), (True, True, False),
])
def test_docking_refused(wanted, haven, expected):
    assert so.docking_refused(wanted, haven) is expected


# --------------------------------------------------------------------------------------------- marks

@pytest.mark.parametrize("balance,pct,expected", [
    (1000, 10, 100), (999, 10, 99), (5, 10, 0), (-5, 10, 0), (None, 10, 0),
    (100, 150, 100), (1000, Decimal("2.5"), 25), (100, 0, 0), (7, "50", 3),
])
def test_marks_take_floors(balance, pct, expected):
    assert so.marks_take(balance, pct) == expected


@pytest.mark.parametrize("amount,n,expected", [
    (100, 3, [33, 33, 33]), (100, 4, [25] * 4), (2, 5, [0] * 5), (0, 2, [0, 0]), (-4, 2, [0, 0]),
    (None, 2, [0, 0]), (5, 0, []), (5, -1, []), (7, 1, [7]),
])
def test_split_even(amount, n, expected):
    assert so.split_even(amount, n) == expected


def test_split_even_remainder_stays_with_the_loser():
    for balance in range(0, 200, 7):
        taken = so.marks_take(balance, 10)
        for n in range(1, 7):
            shares = so.split_even(taken, n)
            paid = sum(shares)
            assert len(set(shares)) <= 1
            assert 0 <= taken - paid < n                              # remainder < n, never paid out
            assert balance - paid >= 0


# --------------------------------------------------------------------------------------------- NPC pirates

@pytest.mark.parametrize("pct,mult,expected", [
    (10, 1, Decimal("0.1")),
    (10, Decimal("1.5"), Decimal("0.15")),
    (12.5, 1, Decimal("0.125")),
    (80, 2, Decimal("1")),               # clamped
    (-5, 1, Decimal("0")),
    (50, 0, Decimal("0")),
    (None, None, Decimal("0")),
    (20, None, Decimal("0.2")),          # missing multiplier → 1
    (Decimal("0"), Decimal("3"), Decimal("0")),
])
def test_pirate_chance(pct, mult, expected):
    assert so.pirate_chance(pct, mult) == expected


def test_pirate_season_mult():
    params = SimpleNamespace(pirate_season_mult_winter=Decimal("1.5"), pirate_season_mult_summer=0.5,
                             pirate_season_mult_spring=Decimal("-2"))
    assert so.pirate_season_mult("winter", params) == Decimal("1.5")
    assert so.pirate_season_mult("summer", params) == Decimal("0.5")
    assert so.pirate_season_mult("spring", params) == Decimal("0")          # never negative
    assert so.pirate_season_mult("autumn", params) == Decimal("1")          # attribute missing
    assert so.pirate_season_mult("monsoon", params) == Decimal("1")         # unknown season
    assert so.pirate_season_mult(None, params) == Decimal("1")
    assert so.pirate_season_mult("", params) == Decimal("1")


def test_pirate_chance_with_season_mult():
    params = SimpleNamespace(pirate_season_mult_winter=Decimal("2"))
    assert so.pirate_chance(15, so.pirate_season_mult("winter", params)) == Decimal("0.3")


# --------------------------------------------------------------------------------------------- names

@pytest.mark.parametrize("raw,expected", [
    (None, None),
    ("  Чёрная   жемчужина  ", "Чёрная жемчужина"),
    ("<b>Мститель</b>", "Мститель"),
    ("<script>alert(1)</script>Ко", "alert(1)Ко"),
    ("a<b", "ab"),                         # stray '<' dropped
    ("Ру>сь", "Русь"),
    ("\t\nЛодка\n", "Лодка"),
    ("<i></i>", None),
    ("<>", None),
    ("a", None),
    ("ab", "ab"),
    (" a ", None),
    ("x" * 40, "x" * 40),
    ("x" * 41, None),
    ("<b>" + "x" * 40 + "</b>", "x" * 40),  # length counted after cleaning
    (12345, "12345"),
])
def test_clean_ship_name(raw, expected):
    assert so.clean_ship_name(raw) == expected


# --------------------------------------------------------------------------------------------- tickets

def test_ticket_settlement_pairs():
    passes = [(3, 11), (1, 10), (2, None), (4, 10)]
    assert so.ticket_settlement(passes, 10) == ([1, 4], [2, 3])
    assert so.ticket_settlement(passes, 11) == ([3], [1, 2, 4])
    assert so.ticket_settlement(passes, 99) == ([], [1, 2, 3, 4])


def test_ticket_settlement_sunk_refunds_everything():
    assert so.ticket_settlement([(1, 10), (2, 11)], None) == ([], [1, 2])


def test_ticket_settlement_objects_and_empty():
    passes = [SimpleNamespace(id=5, to_port_id=10), SimpleNamespace(id=2, to_port_id="10"),
              SimpleNamespace(id=7, to_port_id=None)]
    assert so.ticket_settlement(passes, 10) == ([2, 5], [7])
    assert so.ticket_settlement([], 10) == ([], [])
    assert so.ticket_settlement(iter([[8, 10]]), "10") == ([8], [])
