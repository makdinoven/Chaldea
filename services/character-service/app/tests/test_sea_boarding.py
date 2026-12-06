"""FEAT-217 QA (#17): player boarding, NPC pirates and the sea admin of own ships on SQLite (features/FEAT-217 §3.6,
§3.7, §3.8 P14 / I1 / A1–A5, §3.B D1–D3, D8, D10, §3.Z).

World = the own-ship world of :mod:`tests.test_sea_owned_flows` (the FEAT-214 ``storm`` world: zones 501–505, ports
103 «Тракт» (region 10) → 501, 200 «Оазис» → 503, 110 «Нива» → 504; line ship 1 «Морская дева», deck 600; ship
classes; «Владелец порта» NPCs). The ``pw`` fixture adds ALPHA's sloop at sea in 502 with ALPHA at the helm (deck 610)
and line ship 1 at sea in 502 (departed from 103 → crimes in region 10). battle-service is mocked:
``create_sea_boarding_battle`` → :class:`FakeBoarding` (battles 951, 952, …), ``create_sea_raid_battle`` /
``get_battle_result`` → the storm world stand-ins; inventory-service (bales) → :class:`FakeInventory`.

Covers:
* boarding P14: refusals (docked / other zone / storm / raid or boarding on either ship / captain off deck / sunk /
  in battle / self / unknown / line ship / someone else's ship, 401 / 403 / 422), nothing written on a refusal;
  groups with players seated before guard mobs (D10) and the guards spawned on the victim deck; BS 201 / 409
  «Палубу некому защищать» → free win / other refusal → 409 + ``aborted`` / BS down → 503 + ``aborted``, no crime;
* settlement: the I1 callback (token, unknown group, foreign battle, idempotent ``already``), D2 outcome incl. ties and
  aborted groups, the poll / stale-start / unstarted-group follow-ups; notices per side; D1 marks both ways
  (``sea_boarding_loot``, idempotent); the hold of both ships released after the fight; the hull of the victim
  applied once by the next pass; ``piracy`` crimes in the victim's departure-port region for every attacker who
  fought; loot of the hold (``econ_caravan_raids`` kind ``boarding``, bales, escrow marks) with both escrow
  invariants and the world money total; bridge ``targets``;
* NPC pirates: the roll (config off / 0 % / no or missing templates / other sea, docked, D8 harbour waters on / off,
  season multiplier, template pick), the pass (players → ``kind='pirate'`` battle groups, a monster first, an active
  fight blocks, guards → ``pirates_repelled``, nobody → one final ``lost`` plunder row → hull ``hull_pirate_pct``),
  the cargo loss share ``pirate_cargo_loss_pct``, marks ``pirate_marks_pct`` → «Казна Скитальцев» (D3, idempotent);
* admin A1–A5, the 22 settings + ``deck_region_options`` + validation, ship admin fields and the owned-ship 409s,
  delete refused during a boarding; RBAC 401 / 403.

P14 with ``target_ship_id == ship_id`` → 409 «Нельзя взять на абордаж собственный корабль» (was a 500 in
``begin_boarding``, fixed during QA #17).
"""

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

import battle_client
import caravan_raid_crud as craids
import econ_caravan
import econ_core as core
import economy_caravan_crud as caravan_crud
import models
import sea_admin
import sea_boarding as sb
import sea_core
import sea_crud
import sea_owned
import sea_owned_core as oc
import sea_owned_pass as sop
import sea_pass
import sea_raid_crud as src
from tests.sea_storm_world import (  # noqa: F401  (fixtures)
    active_mob_ids, add_monster, add_player, add_storm, in_battle, raids, set_params, storm, ws_events,
)
from tests.sea_world import (  # noqa: F401  (fixtures)
    ALPHA, BETA, CAPTAIN2, DECK, GAMMA, INTERNAL, P_A, P_B, R_A, SEA_EIDO, SEA_INNER, USER_ALPHA, USER_BETA,
    USER_GAMMA, Z1, Z2, Z3, Z4, add_pass, api, as_user, client, depart, exec_, gold, law_world, money_total, now,
    place, postings, q, rep_world, rows, run_ship, sea, set_gold, set_ship, ship,
)
from tests.test_econ_tick_events import calendar  # noqa: F401  (autouse: no calendar HTTP)
from tests.test_sea_caravans import _check, _row, _waiting, sc  # noqa: F401
from tests.test_sea_owned_flows import (  # noqa: F401  (fixtures + helpers)
    OWN_DECK, OWN_DECK2, call, depart_now, escrows_ok, make_owned, own, own_sc, sail, settings,
)

B_BATTLE = 950
PIRATE_TPL, PIRATE_TPL2, GUARD_TPL = 46, 47, 48
EXTRA = (81, 82, 83, 84, 85)                     # extra players (user id = character id)
BALE_ID = 9001
BOARD_RESULT = "/characters/internal/sea/boarding-result"
RAID_RESULT = "/characters/internal/sea/raid-result"
SHIPS = "/characters/admin/sea/ships"
SETTINGS = "/characters/admin/sea/settings"
CLASSES = "/characters/admin/sea/ship-classes"
PIRATES = "/characters/admin/sea/pirates"
ALL = ["locations:read", "locations:create", "locations:update", "locations:delete"]
BASE_SETTINGS = {"sailor_post_min_chars": 500, "stowaway_base_pct": 40, "stowaway_wanted_points": 10,
                 "path_max_zones": 50}


# ===================================================================================================================
# stand-ins + world
# ===================================================================================================================

class FakeBoarding:
    """``battle_client.create_sea_boarding_battle`` stand-in: battles 951, 952, …; ``skip`` = defenders BS drops."""

    def __init__(self):
        self.calls = []
        self.error = None
        self.skip = set()

    async def __call__(self, group_id, location_id, attacker_location_id, attackers, defenders=(), guards=()):
        self.calls.append({"group_id": int(group_id), "location_id": int(location_id),
                           "attacker_location_id": int(attacker_location_id),
                           "attackers": [int(a) for a in attackers], "defenders": [int(d) for d in defenders],
                           "guards": [int(g) for g in guards]})
        if self.error is not None:
            raise self.error
        return {"battle_id": B_BATTLE + len(self.calls), "attacker_character_ids": [int(a) for a in attackers],
                "defender_character_ids": [int(d) for d in defenders if int(d) not in self.skip]}


class FakeInventory:
    def __init__(self):
        self.calls = []

    def __call__(self, url, payload):
        self.calls.append((url, dict(payload)))
        return SimpleNamespace(status_code=200, text="")


def line_at_sea(f, zone=Z2, **cols):
    """Line ship 1 at sea in ``zone`` on its first leg 103 → 200 (departure port 103, region 10)."""
    base = dict(status=sea_core.STATUS_SAILING, docked_port_id=None, current_zone_id=zone, leg_path=[Z1, Z2, Z3],
                leg_pos=1, next_zone_at=now() + timedelta(minutes=10), departs_at=None, trip_no=1, last_port_id=P_A,
                next_port_id=P_B, next_stop_index=1)
    base.update(cols)
    set_ship(f, f.ship_id, **base)


def _boarding_world(f, monkeypatch):
    f.board = FakeBoarding()
    monkeypatch.setattr(battle_client, "create_sea_boarding_battle", f.board)
    f.inventory = FakeInventory()
    monkeypatch.setattr(craids, "http_post", f.inventory)
    return f


@pytest.fixture
def pw(own, monkeypatch):
    f = _boarding_world(own, monkeypatch)
    f.sid = make_owned(f)
    sail(f, f.sid, Z2)
    place(f, ALPHA, OWN_DECK)
    line_at_sea(f)
    return f


@pytest.fixture
def admin(client, own):
    as_user(1, "admin", ALL)
    return client


def extra_players(f, *ids, where=DECK, gold_each=0):
    for cid in ids:
        add_player(f, cid, cid, where)
        if gold_each:
            set_gold(f, cid, gold_each)


def crew(f, cid, sid=None, deck=OWN_DECK):
    add_pass(f, cid, kind=sea_core.KIND_SAILOR, first=1, last=oc.OPEN_TRIP, ship_id=sid or f.sid)
    place(f, cid, deck)


def boarding(f, boarding_id=None):
    db = f()
    try:
        qy = db.query(models.SeaBoarding)
        row = db.get(models.SeaBoarding, int(boarding_id)) if boarding_id else qy.order_by(models.SeaBoarding.id.desc()).first()
        if row is not None:
            db.expunge(row)
        return row
    finally:
        db.close()


def groups(f, boarding_id):
    db = f()
    try:
        out = (db.query(models.SeaBoardingGroup).filter(models.SeaBoardingGroup.boarding_id == int(boarding_id))
               .order_by(models.SeaBoardingGroup.group_no).all())
        for g in out:
            db.expunge(g)
        return out
    finally:
        db.close()


def boarding_count(f):
    return int(q(f, "SELECT COUNT(*) FROM sea_boardings"))


def crimes(f):
    return [tuple(r) for r in rows(f, "SELECT character_id, region_id, wanted_points, status, location_id, event_key "
                                      "FROM law_crimes WHERE crime_type = 'piracy' ORDER BY character_id")]


def loot_ops(f):
    return {r[0]: int(r[1]) for r in rows(f, "SELECT idempotency_key, id FROM econ_operations WHERE op_type = :t",
                                          t=core.OP_SEA_BOARDING_LOOT)}


def chars_of(stub, event):
    return sorted({n["ws_data"]["character_id"] for n in ws_events(stub, event)})


def board(f, target=None, sid=None, character=ALPHA, user=USER_ALPHA):
    """P14 orchestration (``sea_boarding.board``) on its own session."""
    db = f()
    try:
        return sb.board(db, character, user, sid or f.sid, target or f.ship_id)
    finally:
        db.close()


def begin(f, target=None, sid=None):
    """Only the P14 start transaction (groups stay unstarted)."""
    db = f()
    try:
        start = sb.begin_boarding(db, ALPHA, USER_ALPHA, sid or f.sid, target or f.ship_id)
        db.commit()
        return start
    finally:
        db.close()


def refusal(f, **kw):
    with pytest.raises(sea_crud.SeaError) as exc:
        board(f, **kw)
    return exc.value.status_code, exc.value.detail


def _board(c, sid, target, character=ALPHA):
    return c.post(f"/characters/sea/ships/{sid}/board", json={"character_id": character, "target_ship_id": target})


def _result(c, group_id, battle_id, winner, aborted=False, headers=INTERNAL):
    return c.post(BOARD_RESULT, json={"battle_id": battle_id, "sea_boarding_group_id": group_id,
                                      "winner_team": winner, "aborted": aborted}, headers=headers)


def _raid_row(f, ship_id, status, key=None, kind=oc.RAID_KIND_MONSTER, **cols):
    db = f()
    try:
        r = models.SeaRaid(ship_id=int(ship_id), attack_key=key or f"x{ship_id}{status}", group_no=0,
                           deck_location_id=DECK, zone_id=Z2, mob_template_id=40, monster_name="Кракен",
                           player_ids=[ALPHA], status=status, created_at=now(), kind=kind, **cols)
        db.add(r)
        db.commit()
        return int(r.id)
    finally:
        db.close()


def _fight(f, client):
    """BETA defends the line ship; ALPHA boards it → one fighting group. Returns (boarding id, group)."""
    place(f, BETA, DECK)
    as_user(USER_ALPHA)
    r = _board(client, f.sid, f.ship_id)
    assert r.status_code == 201, r.text
    b = r.json()["boarding_id"]
    (g,) = groups(f, b)
    return b, g


# ===================================================================================================================
# P14 start
# ===================================================================================================================

def test_board_starts_a_battle_holds_both_ships_and_tells_both_decks(client, pw, stub_law_notify_send):
    place(pw, BETA, DECK)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["free_win"], body["battles"]) == (False, [{"battle_id": B_BATTLE + 1}])
    b = boarding(pw, body["boarding_id"])
    (g,) = groups(pw, b.id)
    assert pw.board.calls == [{"group_id": int(g.id), "location_id": DECK, "attacker_location_id": OWN_DECK,
                               "attackers": [ALPHA], "defenders": [BETA], "guards": []}]
    assert (b.status, b.attacker_ship_id, b.victim_ship_id, b.active_attacker_id, b.active_victim_id, b.zone_id,
            b.initiator_character_id, b.departure_port_id, b.region_id, b.attacker_ids, b.defender_ids,
            b.guard_count, b.hull_damage) == ("fighting", pw.sid, pw.ship_id, pw.sid, pw.ship_id, Z2, ALPHA, P_A,
                                              R_A, [ALPHA], [BETA], 0, 0)
    assert (g.status, g.battle_id, g.placed_attacker_ids, g.placed_defender_ids, g.guard_mob_ids) == (
        "fighting", B_BATTLE + 1, [ALPHA], [BETA], [])
    for sid in (pw.sid, pw.ship_id):
        assert ship(pw, sid).hold_until is not None
    data = {n["ws_data"]["character_id"]: n["ws_data"] for n in ws_events(stub_law_notify_send, sb.EV_BOARDING)}
    assert (data[ALPHA]["battle_id"], data[ALPHA]["location_id"], data[ALPHA]["ship_id"]) == (
        B_BATTLE + 1, OWN_DECK, pw.sid)
    assert (data[BETA]["battle_id"], data[BETA]["location_id"], data[BETA]["ship_id"]) == (
        B_BATTLE + 1, DECK, pw.ship_id)
    assert crimes(pw) == [] and loot_ops(pw) == {}
    db = pw()
    try:
        assert src.has_active_fight(db, pw.sid) and src.has_active_fight(db, pw.ship_id)
    finally:
        db.close()


def _r_target_docked(f):
    set_ship(f, f.ship_id, status=sea_core.STATUS_DOCKED, docked_port_id=P_A, current_zone_id=Z1)


def _r_attacker_docked(f):
    set_ship(f, f.sid, status=sea_core.STATUS_DOCKED, docked_port_id=P_A, current_zone_id=None)


@pytest.mark.parametrize("setup, status, detail", [
    (_r_target_docked, 409, sb.MSG_TARGET_NOT_SAILING),
    (_r_attacker_docked, 409, sb.MSG_NOT_SAILING),
    (lambda f: set_ship(f, f.ship_id, current_zone_id=Z3), 409, sb.MSG_TARGET_OTHER_ZONE),
    (lambda f: add_storm(f, [Z2]), 409, sb.MSG_STORM),
    (lambda f: _raid_row(f, f.ship_id, "starting"), 409, sb.MSG_TARGET_FIGHT),
    (lambda f: _raid_row(f, f.sid, "fighting"), 409, sb.MSG_FIGHT_ABOARD),
    (lambda f: place(f, ALPHA, P_A), 409, sb.MSG_CAPTAIN_OFF_DECK),
    (lambda f: set_ship(f, f.sid, status=oc.STATUS_SUNK), 409, sb.MSG_SUNK),
    (lambda f: in_battle(f, ALPHA, 777), 409, sb.MSG_CAPTAIN_IN_BATTLE),
])
def test_board_refusals_write_nothing(client, pw, setup, status, detail):
    place(pw, BETA, DECK)
    setup(pw)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    assert boarding_count(pw) == 0 and pw.board.calls == []
    assert ship(pw, pw.sid).hold_until is None and ship(pw, pw.ship_id).hold_until is None


def test_board_own_ship_is_refused(client, pw):
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.sid)
    assert (r.status_code, r.json()["detail"]) == (409, sb.MSG_TARGET_SELF)


def test_board_target_and_ownership_refusals(client, pw):
    as_user(USER_ALPHA)
    assert (lambda r: (r.status_code, r.json()["detail"]))(_board(client, pw.sid, 9999)) == (
        404, sb.MSG_TARGET_NOT_FOUND)
    assert _board(client, pw.ship_id, pw.sid).status_code == 404               # a line ship is no pirate ship
    other = make_owned(pw, owner=BETA, deck=OWN_DECK2, name="Буревестник")
    sail(pw, other, Z2)
    r = _board(client, other, pw.ship_id)                                     # BETA's ship, ALPHA's character
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER)
    assert boarding_count(pw) == 0


def test_board_security(client, pw):
    assert _board(client, pw.sid, pw.ship_id).status_code == 401              # no token
    as_user(USER_BETA)
    r = _board(client, pw.sid, pw.ship_id)                                    # someone else's character
    assert (r.status_code, r.json()["detail"]) == (403, sea_crud.MSG_NOT_OWNER)
    as_user(USER_ALPHA)
    for body in ({"character_id": ALPHA}, {"character_id": ALPHA, "target_ship_id": 0},
                 {"character_id": ALPHA, "target_ship_id": "1; DROP TABLE sea_ships"}):
        assert client.post(f"/characters/sea/ships/{pw.sid}/board", json=body).status_code == 422
    assert _board(client, 0, pw.ship_id).status_code == 422
    assert boarding_count(pw) == 0


def test_one_boarding_per_ship_second_pirate_refused(client, pw):
    _b, _g = _fight(pw, client)
    other = make_owned(pw, owner=GAMMA, deck=OWN_DECK2, name="Буревестник")
    sail(pw, other, Z2)
    place(pw, GAMMA, OWN_DECK2)
    as_user(USER_GAMMA)
    for target in (pw.ship_id, pw.sid):                                       # the victim and the first pirate
        r = _board(client, other, target, character=GAMMA)
        assert (r.status_code, r.json()["detail"]) == (409, sb.MSG_TARGET_BOARDED)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, other)
    assert (r.status_code, r.json()["detail"]) == (409, sb.MSG_IN_BOARDING)
    assert boarding_count(pw) == 1


def test_free_plunder_when_nobody_defends(client, pw, stub_law_notify_send):
    before = money_total(pw)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)
    assert r.status_code == 201, r.text
    assert (r.json()["free_win"], r.json()["battles"]) == (True, [])
    assert pw.board.calls == []
    b = boarding(pw)
    assert (b.status, b.active_attacker_id, b.active_victim_id, b.hull_damage, bool(b.loot_done),
            bool(b.law_done)) == ("won", None, None, 60, True, True)            # 20 % of the line hull 300
    assert groups(pw, b.id) == []
    assert chars_of(stub_law_notify_send, sb.EV_BOARDING_FREE) == [ALPHA]
    assert ws_events(stub_law_notify_send, sb.EV_BOARDING_WON) == []
    assert crimes(pw) == [(ALPHA, R_A, 80, "reported", P_A, sb.law_key(b.id, ALPHA))]
    assert ship(pw, pw.sid).hold_until is None and ship(pw, pw.ship_id).hold_until is None
    assert loot_ops(pw) == {} and money_total(pw) == before
    # the victim's hull is applied by its next pass, once (T5)
    run_ship(pw, now() + timedelta(minutes=1), pw.ship_id)
    assert ship(pw, pw.ship_id).hull == 240 and boarding(pw).hull_applied_at is not None
    run_ship(pw, now() + timedelta(minutes=2), pw.ship_id)
    assert ship(pw, pw.ship_id).hull == 240


def test_battle_service_no_defenders_is_a_free_win(client, pw, stub_law_notify_send):
    place(pw, BETA, DECK)
    pw.board.error = battle_client.BattleServiceError("refused", 409, sb.BS_NO_DEFENDERS)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)
    assert r.status_code == 201, r.text
    assert (r.json()["free_win"], r.json()["battles"]) == (True, [])
    b = boarding(pw)
    assert (b.status, b.hull_damage, b.active_victim_id) == ("won", 60, None)
    assert [g.status for g in groups(pw, b.id)] == ["free_win"]
    assert crimes(pw)[0][:2] == (ALPHA, R_A)
    assert loot_ops(pw) == {}                                                 # nobody fought on the victim side
    assert chars_of(stub_law_notify_send, sb.EV_BOARDING_FREE) == [ALPHA]


@pytest.mark.parametrize("error, status, detail", [
    (battle_client.BattleServiceError("refused", 409, "Охрана корабля недоступна"), 409, "Охрана корабля недоступна"),
    (battle_client.BattleServiceError("down"), 503, sb.MSG_BS_DOWN),
    (battle_client.BattleServiceError("boom", 500, "x"), 503, sb.MSG_BS_DOWN),
    (RuntimeError("crash"), 503, sb.MSG_BS_DOWN),
])
def test_battle_refusal_aborts_without_crime(client, pw, error, status, detail):
    place(pw, BETA, DECK)
    pw.board.error = error
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    b = boarding(pw)
    assert (b.status, b.active_attacker_id, b.active_victim_id, b.hull_damage) == ("aborted", None, None, 0)
    assert [g.status for g in groups(pw, b.id)] == ["aborted"]
    assert crimes(pw) == [] and loot_ops(pw) == {}
    t = now() + timedelta(minutes=1)                                          # holds given back by the next pass
    for sid in (pw.sid, pw.ship_id):
        out = run_ship(pw, t, sid)
        assert sea_pass.EV_HOLD_RELEASED in out.events and ship(pw, sid).hold_until is None


def test_groups_seat_players_before_guards_d10(client, pw):
    cols = {r[1] for r in rows(pw, "PRAGMA table_info(Locations)")}
    if "recommended_level" not in cols:
        exec_(pw, "ALTER TABLE Locations ADD COLUMN recommended_level INTEGER NULL")
    add_monster(pw, Z4, tpl=GUARD_TPL, name="Наёмный охранник", chance=0.0)
    exec_(pw, "INSERT INTO econ_caravan_guard_templates (mob_template_id, created_at) VALUES (:t, :n)",
          t=GUARD_TPL, n=now())
    set_ship(pw, pw.ship_id, guard_count=5)
    extra_players(pw, 81, 82)
    place(pw, BETA, DECK)
    place(pw, GAMMA, DECK)
    as_user(USER_ALPHA)
    r = _board(client, pw.sid, pw.ship_id)                                    # 1 pirate vs 4 players + 5 guards
    assert r.status_code == 201, r.text
    (call_,) = pw.board.calls
    assert (call_["attackers"], call_["defenders"]) == ([ALPHA], [BETA, GAMMA, 81, 82])
    assert len(call_["guards"]) == 1 and active_mob_ids(pw) == call_["guards"]
    assert q(pw, "SELECT current_location_id FROM characters WHERE id = :c", c=call_["guards"][0]) == DECK
    b = boarding(pw)
    assert (b.guard_count, b.defender_ids) == (5, [BETA, GAMMA, 81, 82])
    (g,) = groups(pw, b.id)
    assert (g.guard_template_id, g.guard_mob_ids) == (GUARD_TPL, call_["guards"])
    assert _result(client, g.id, g.battle_id, 1).json() == {"status": "lost"}
    assert active_mob_ids(pw) == [] and groups(pw, b.id)[0].mobs_despawned


def test_two_battles_split_attackers_and_defenders(pw):
    crew(pw, BETA)
    extra_players(pw, *EXTRA)
    place(pw, GAMMA, DECK)                                                    # 2 pirates vs 6 defenders → 2 battles
    out = board(pw)
    assert [c["battle_id"] for c in out["battles"]] == [B_BATTLE + 1, B_BATTLE + 2]
    assert [(c["attackers"], c["defenders"]) for c in pw.board.calls] == [
        ([ALPHA], [GAMMA, 81, 82]), ([BETA], [83, 84, 85])]


# ===================================================================================================================
# settlement, outcome, marks, law, hull
# ===================================================================================================================

def test_pirates_win_marks_crime_hull_and_idempotency(client, pw, stub_law_notify_send):
    before = money_total(pw)
    b, g = _fight(pw, client)
    r = _result(client, g.id, g.battle_id, 0)
    assert r.json() == {"status": "won"}
    row = boarding(pw, b)
    assert (row.status, row.hull_damage, row.active_attacker_id, row.active_victim_id, bool(row.loot_done),
            bool(row.law_done)) == ("won", 60, None, None, True, True)
    assert (gold(pw, ALPHA), gold(pw, BETA)) == (5100, 900)                   # D1: 10 % of BETA → ALPHA
    ops = loot_ops(pw)
    assert list(ops) == [f"boarding:b{b}:c{BETA}"]
    assert [(p[0], p[1], p[2], p[3], int(p[4])) for p in postings(pw, ops[f"boarding:b{b}:c{BETA}"])] == [
        ("character", BETA, "character", ALPHA, 100)]
    assert crimes(pw) == [(ALPHA, R_A, 80, "reported", P_A, sb.law_key(b, ALPHA))]
    assert chars_of(stub_law_notify_send, sb.EV_BOARDING_WON) == [BETA]       # the victims
    assert chars_of(stub_law_notify_send, sb.EV_BOARDING_FREE) == [ALPHA]     # the pirates
    assert ws_events(stub_law_notify_send, sb.EV_BOARDING_REPELLED) == []
    assert money_total(pw) == before
    escrows_ok(pw)
    # idempotency: callback again, loot / law again, the follow-ups
    assert _result(client, g.id, g.battle_id, 0).json() == {"status": "already"}
    db = pw()
    try:
        assert sb.loot_boarding(db, b).status == "skipped"
        assert sb.law_boarding(db, b) == 0
    finally:
        db.close()
    stats = sb.boarding_followups(pw, now() + timedelta(minutes=30))
    assert stats["boarding_looted"] == 0 and stats["boarding_law"] == 0
    assert (gold(pw, ALPHA), gold(pw, BETA)) == (5100, 900) and len(crimes(pw)) == 1 and len(loot_ops(pw)) == 1
    # holds released, victim hull applied once
    t = now() + timedelta(minutes=1)
    out = run_ship(pw, t, pw.ship_id)
    assert sea_pass.EV_HOLD_RELEASED in out.events and ship(pw, pw.ship_id).hull == 240
    run_ship(pw, t + timedelta(minutes=1), pw.ship_id)
    assert ship(pw, pw.ship_id).hull == 240
    assert sea_pass.EV_HOLD_RELEASED in run_ship(pw, t, pw.sid).events
    assert ship(pw, pw.sid).hull == 100                                       # the pirate ship is not damaged


def test_defenders_repel_take_attacker_marks_and_crime_stands(client, pw, stub_law_notify_send):
    before = money_total(pw)
    b, g = _fight(pw, client)
    assert _result(client, g.id, g.battle_id, 1).json() == {"status": "lost"}
    row = boarding(pw, b)
    assert (row.status, row.hull_damage) == ("repelled", 0)
    assert (gold(pw, ALPHA), gold(pw, BETA)) == (4500, 1500)                  # D1 the other way: 10 % of ALPHA
    assert list(loot_ops(pw)) == [f"boarding:b{b}:c{ALPHA}"]
    assert [c[0] for c in crimes(pw)] == [ALPHA]
    assert chars_of(stub_law_notify_send, sb.EV_BOARDING_REPELLED) == [BETA]
    assert ALPHA in chars_of(stub_law_notify_send, sb.EV_BOARDING)            # start + «отбит» (error tone)
    assert ws_events(stub_law_notify_send, sb.EV_BOARDING_WON) == []
    assert money_total(pw) == before
    run_ship(pw, now() + timedelta(minutes=1), pw.ship_id)
    assert ship(pw, pw.ship_id).hull == 300


@pytest.mark.parametrize("results, outcome, fought", [
    ((0, 1), "repelled", [ALPHA, BETA]),            # 1 : 1 → a tie goes to the defenders (D2)
    ((0, "aborted"), "won", [ALPHA]),               # aborted battles are ignored
    ((1, "aborted"), "repelled", [ALPHA]),
    (("aborted", "aborted"), "aborted", []),        # nothing decided → no crime
])
def test_outcome_over_two_battles(client, pw, results, outcome, fought):
    crew(pw, BETA)
    extra_players(pw, *EXTRA, gold_each=100)
    place(pw, GAMMA, DECK)
    out = board(pw)
    b = out["boarding_id"]
    gs = groups(pw, b)
    for g, res in zip(gs, results):
        aborted = res == "aborted"
        _result(client, g.id, g.battle_id, None if aborted else res, aborted=aborted)
    row = boarding(pw, b)
    assert row.status == outcome
    assert row.hull_damage == (60 if outcome == "won" else 0)
    assert [c[0] for c in crimes(pw)] == fought
    if outcome == "won":                            # winners = attackers of decided battles; losers = their foes
        assert sorted(loot_ops(pw)) == sorted(f"boarding:b{b}:c{c}" for c in (GAMMA, 81, 82))


def test_callback_token_unknown_and_foreign_battle(client, pw):
    _b, g = _fight(pw, client)
    for headers in ({}, {"X-Internal-Token": "wrong"}):
        assert _result(client, g.id, g.battle_id, 0, headers=headers).status_code == 401
    assert _result(client, 99999, g.battle_id, 0).json() == {"status": "unknown"}
    assert _result(client, g.id, g.battle_id + 77, 0).json() == {"status": "unknown"}
    assert client.post(BOARD_RESULT, json={"battle_id": 0, "sea_boarding_group_id": g.id},
                       headers=INTERNAL).status_code == 422
    assert groups(pw, g.boarding_id)[0].status == "fighting" and crimes(pw) == []


def test_lost_callback_is_polled_by_the_pass(client, pw):
    b, g = _fight(pw, client)
    exec_(pw, "UPDATE sea_boarding_groups SET started_at = :t WHERE id = :g", t=now() - timedelta(minutes=5), g=g.id)
    pw.poll.answer = {"status": "in_progress"}
    sb.boarding_followups(pw, now())
    assert boarding(pw, b).status == "fighting"
    pw.poll.answer = {"status": "finished", "winner_team": 0}
    stats = sb.boarding_followups(pw, now())
    assert stats["boarding_polled"] == 1 and boarding(pw, b).status == "won"
    assert gold(pw, BETA) == 900 and len(crimes(pw)) == 1


def test_poll_of_a_vanished_battle_aborts(client, pw):
    b, g = _fight(pw, client)
    exec_(pw, "UPDATE sea_boarding_groups SET started_at = :t WHERE id = :g", t=now() - timedelta(minutes=5), g=g.id)
    pw.poll.answer = battle_client.BATTLE_NOT_FOUND
    sb.boarding_followups(pw, now())
    assert boarding(pw, b).status == "aborted" and crimes(pw) == []


def test_unstarted_groups_are_started_and_stale_ones_expire(pw):
    place(pw, BETA, DECK)
    start = begin(pw)                                                         # committed, BS never called
    assert pw.board.calls == [] and boarding(pw, start.boarding_id).status == "starting"
    stats = sb.boarding_followups(pw, now())
    assert stats["boarding_started"] == 1 and len(pw.board.calls) == 1
    assert boarding(pw, start.boarding_id).status == "fighting"
    # a group claimed but never finished (a crash mid-start) expires after 10 min → the boarding is aborted
    exec_(pw, "UPDATE sea_boardings SET status = 'aborted', active_attacker_id = NULL, active_victim_id = NULL")
    start2 = begin(pw)
    exec_(pw, "UPDATE sea_boarding_groups SET guard_mob_ids = '[]', created_at = :t WHERE boarding_id = :b",
          t=now() - timedelta(minutes=11), b=start2.boarding_id)
    stats = sb.boarding_followups(pw, now())
    assert stats["boarding_expired"] == 1
    assert [g.status for g in groups(pw, start2.boarding_id)] == ["expired"]
    assert boarding(pw, start2.boarding_id).status == "aborted" and crimes(pw) == []


def test_boarding_blocks_new_attacks_and_shows_in_bridge_targets(client, pw):
    as_user(USER_ALPHA)
    bridge = client.get(f"/characters/sea/ships/{pw.sid}/bridge", params={"character_id": ALPHA})
    assert bridge.status_code == 200, bridge.text
    targets = {t["ship_id"]: t for t in bridge.json()["targets"]}
    assert (targets[pw.ship_id]["can_board"], targets[pw.ship_id]["reason"], targets[pw.ship_id]["kind"]) == (
        True, None, oc.KIND_LINE)
    b, _g = _fight(pw, client)
    bridge = client.get(f"/characters/sea/ships/{pw.sid}/bridge", params={"character_id": ALPHA}).json()
    assert bridge["boarding"]["id"] == b and bridge["boarding"]["role"] == "attacker"
    assert {t["ship_id"]: t["reason"] for t in bridge["targets"]}[pw.ship_id] == sb.MSG_IN_BOARDING
    # an NPC pirate roll on a ship in a boarding never fires (has_active_fight)
    _pirate_sea(pw)
    db = pw()
    try:
        s = sea_crud.get_ship(db, pw.ship_id)
        out = sea_pass.ShipOutcome(int(s.id), deck_location_id=int(s.deck_location_id))
        assert sea_pass._zone_effects(db, s, None, sea_crud.load_params(db), now(), out) is False
        db.rollback()
    finally:
        db.close()
    assert raids(pw) == []


def test_admin_delete_refused_during_a_boarding(admin, pw):
    _fight(pw, admin)
    as_user(1, "admin", ALL)
    set_ship(pw, pw.ship_id, status=sea_core.STATUS_DOCKED, docked_port_id=P_A)
    r = admin.delete(f"{SHIPS}/{pw.ship_id}")
    assert (r.status_code, r.json()["detail"]) == (409, sea_admin.MSG_DELETE_BOARDING)
    assert ship(pw, pw.ship_id) is not None


# ===================================================================================================================
# loot of the hold (FEAT-215 caravan world)
# ===================================================================================================================

def _bale_items(f):
    cols = {r[1] for r in rows(f, "PRAGMA table_info(items)")}
    if not cols:
        exec_(f, "CREATE TABLE items (id INTEGER PRIMARY KEY, name VARCHAR(100), price NUMERIC, "
                 "item_type VARCHAR(30), is_stolen INTEGER NOT NULL DEFAULT 0, bale_group VARCHAR(32) NULL)")
    else:
        for col, ddl in (("price", "NUMERIC NULL"), ("item_type", "VARCHAR(30) NULL"),
                         ("is_stolen", "INTEGER NOT NULL DEFAULT 0"), ("bale_group", "VARCHAR(32) NULL")):
            if col not in cols:
                exec_(f, f"ALTER TABLE items ADD COLUMN {col} {ddl}")
    exec_(f, "INSERT INTO items (id, name, price, item_type, is_stolen, bale_group) VALUES "
             "(:i, 'Тюк зерна (краденое)', 1, 'misc', 1, 'food')", i=BALE_ID)


def test_won_boarding_plunders_the_hold(client, own_sc, monkeypatch, stub_law_notify_send):
    f = _boarding_world(own_sc, monkeypatch)
    _bale_items(f)
    before = money_total(f)
    cid = _waiting(f)
    vid = make_owned(f, owner=BETA, deck=OWN_DECK2, name="Буревестник")
    settings(f, vid, voyage=P_B, price=0, character=BETA, user=USER_BETA)
    place(f, BETA, OWN_DECK2)
    call(f, sop.take_cargo, BETA, USER_BETA, vid, cid)
    depart_now(f, vid, character=BETA, user=USER_BETA)
    sail(f, vid, Z2)
    sid = make_owned(f)
    sail(f, sid, Z2)
    place(f, ALPHA, OWN_DECK)
    out = board(f, target=vid, sid=sid)
    assert boarding(f, out["boarding_id"]).caravan_ids == [cid]
    (g,) = groups(f, out["boarding_id"])
    assert _result(client, g.id, g.battle_id, 0).json() == {"status": "won"}
    raid_rows = rows(f, "SELECT id, caravan_id, kind, status, attacker_ids, region_id, leader_character_id, "
                        "law_done FROM econ_caravan_raids")
    assert len(raid_rows) == 1
    raid_id, caravan_id, kind, status, attackers, region, leader, law_done = raid_rows[0]
    assert (caravan_id, kind, status, region, leader, bool(law_done)) == (
        cid, oc.CARAVAN_RAID_KIND_BOARDING, "won", R_A, ALPHA, True)
    assert [int(a) for a in (attackers if isinstance(attackers, list) else json.loads(attackers))] == [
        ALPHA]
    c = _row(f, cid)
    assert c.stolen_units > 0 and c.raid_paid > 0 and c.status == "in_transit"   # plundered, still sailing
    shares = rows(f, "SELECT character_id, bales, bales_delivered_at FROM econ_caravan_raid_shares "
                     "WHERE raid_id = :r", r=raid_id)
    assert [int(s[0]) for s in shares] == [ALPHA]
    assert int(shares[0][1]) > 0 and shares[0][2] is not None                 # bales delivered to the pirate
    assert [(p["item_id"], p["quantity"]) for _u, p in f.inventory.calls] == [(BALE_ID, int(shares[0][1]))]
    assert gold(f, BETA) < 1000                                               # D1 marks of the defender
    assert [cr[0] for cr in crimes(f)] == [ALPHA]
    _check(f)
    escrows_ok(f)
    assert money_total(f) == before
    db = f()
    try:
        assert sb.loot_boarding(db, out["boarding_id"]).status == "skipped"
    finally:
        db.close()
    sb.boarding_followups(f, now() + timedelta(minutes=5))
    assert int(q(f, "SELECT COUNT(*) FROM econ_caravan_raids")) == 1
    _check(f)


# ===================================================================================================================
# NPC pirates
# ===================================================================================================================

def _pirate_sea(f, region=SEA_EIDO, enabled=True, pct=100, templates=(PIRATE_TPL,), pack=2):
    db = f()
    try:
        for tid, name in ((PIRATE_TPL, "Морские волки"), (PIRATE_TPL2, "Чёрные паруса")):
            if db.get(models.MobTemplate, tid) is None:
                db.add(models.MobTemplate(id=tid, name=name, level=3, id_race=1, id_subrace=1, id_class=1,
                                          base_attributes={"strength": 10, "max_health": 50}))
        db.flush()
        row = db.get(models.SeaPirateSea, int(region))
        if row is None:
            row = models.SeaPirateSea(region_id=int(region))
            db.add(row)
        row.is_enabled, row.attack_pct, row.mob_template_ids = enabled, Decimal(str(pct)), list(templates)
        row.pack_size, row.updated_at = pack, now()
        db.commit()
    finally:
        db.close()


def _roll(f, sid=None, when=None):
    db = f()
    try:
        s = db.get(models.SeaShip, int(sid or f.ship_id))
        return src.roll_pirates(db, s, sea_crud.load_params(db), f.rng, when or now())
    finally:
        db.close()


def test_roll_attacks_with_the_sea_config(storm):
    _pirate_sea(storm)
    line_at_sea(storm)
    pick = _roll(storm)
    assert (pick.template_id, pick.name, pick.max_active) == (PIRATE_TPL, "Морские волки", 2)
    _pirate_sea(storm, templates=(PIRATE_TPL, PIRATE_TPL2), pack=5)
    storm.rng.pick = 1                                                        # randrange → the second template
    assert (_roll(storm).template_id, _roll(storm).max_active) == (PIRATE_TPL2, 5)


@pytest.mark.parametrize("config", [
    dict(enabled=False), dict(pct=0), dict(templates=()), dict(templates=(999,)), dict(region=SEA_INNER),
])
def test_roll_needs_an_enabled_sea_with_chance_and_templates(storm, config):
    _pirate_sea(storm, **config)
    line_at_sea(storm)
    assert _roll(storm) is None


def test_roll_never_at_the_pier_or_in_another_sea(storm):
    _pirate_sea(storm)
    assert _roll(storm) is None                                               # docked at 103
    line_at_sea(storm, zone=Z4)                                               # sea 31 has no pirate config
    assert _roll(storm) is None


@pytest.mark.parametrize("zone", [Z1, Z3])
def test_roll_skips_harbour_waters_unless_switched_off_d8(storm, zone):
    _pirate_sea(storm)
    line_at_sea(storm, zone=zone)
    assert _roll(storm) is None
    set_params(storm, pirate_skip_harbour_zones=False)
    assert _roll(storm) is not None


@pytest.mark.parametrize("season, pct, roll, attacks", [
    ("winter", 100, 0.6, False),       # 100 % × 0.5 = 50 %
    ("winter", 100, 0.4, True),
    ("summer", 50, 0.7, True),         # 50 % × 1.5 = 75 %
    ("summer", 50, 0.8, False),
    (None, 50, 0.49, True),            # no calendar → × 1
    (None, 50, 0.5, False),
])
def test_roll_season_multiplier(storm, season, pct, roll, attacks):
    _pirate_sea(storm, pct=pct)
    line_at_sea(storm)
    storm.season = season
    storm.rng.values = [roll]
    assert (_roll(storm) is not None) is attacks


def test_season_multiplier_zero_disables(storm):
    _pirate_sea(storm)
    line_at_sea(storm)
    storm.season = "spring"
    set_params(storm, pirate_season_mult_spring=0.0)
    storm.rng.values = [0.0]
    assert _roll(storm) is None


def _enter_502(f, *players):
    """Line ship 1 departs from 103; ``players`` step on the deck; the pass at the 502 entry."""
    _out, t = depart(f)
    for cid in players:
        place(f, cid, DECK)
    when = t + timedelta(minutes=10)
    return run_ship(f, when), when


def test_npc_pirates_board_a_deck_with_players(storm, stub_law_notify_send):
    _pirate_sea(storm)
    out, when = _enter_502(storm, ALPHA, BETA)
    assert src.EV_PIRATES in out.events
    (r,) = raids(storm)
    assert (r.kind, r.player_ids, r.monster_name, r.mob_template_id, r.status) == (
        oc.RAID_KIND_PIRATE, [ALPHA, BETA], "Морские волки", PIRATE_TPL, "fighting")
    assert storm.bs.calls[0]["players"] == [ALPHA, BETA] and len(storm.bs.calls[0]["mobs"]) == 2
    assert ship(storm).hold_until is not None
    assert chars_of(stub_law_notify_send, src.EV_PIRATES) == [ALPHA, BETA]


def test_a_monster_attack_comes_first(storm):
    _pirate_sea(storm)
    add_monster(storm, Z2)
    _enter_502(storm, ALPHA)
    assert [r.kind for r in raids(storm)] == [oc.RAID_KIND_MONSTER]


def test_an_active_fight_blocks_the_pirates(storm):
    _pirate_sea(storm)
    _out, t = depart(storm)
    place(storm, ALPHA, DECK)
    _raid_row(storm, storm.ship_id, "fighting", key="old")
    run_ship(storm, t + timedelta(minutes=10))
    assert [r.attack_key for r in raids(storm)] == ["old"]


def test_guards_repel_npc_pirates_without_a_row_d3(storm, stub_law_notify_send):
    _pirate_sea(storm)
    set_ship(storm, storm.ship_id, guard_count=2)
    out, when = _enter_502(storm)
    assert src.EV_PIRATES_REPELLED in out.events and raids(storm) == []
    delay = sea_crud.load_params(storm()).raid_repelled_delay_minutes
    assert ship(storm).next_zone_at == when + timedelta(minutes=10 + delay)
    assert storm.bs.calls == []


def test_nobody_aboard_pirates_plunder_then_hull_d3(storm):
    _pirate_sea(storm)
    out, when = _enter_502(storm)
    assert src.EV_PIRATES in out.events and storm.bs.calls == []
    (r,) = raids(storm)
    assert (r.kind, r.status, r.player_ids, bool(r.loot_done), bool(r.mobs_despawned), r.group_no) == (
        oc.RAID_KIND_PIRATE, "lost", [], True, True, 0)
    assert ship(storm).hold_until is None
    run_ship(storm, when + timedelta(minutes=1))
    assert ship(storm).hull == 255                                            # 15 % of 300
    run_ship(storm, when + timedelta(minutes=2))
    assert ship(storm).hull == 255


def test_pirate_cargo_loss_uses_its_own_share(own_sc):
    f = own_sc
    cid = _waiting(f)
    set_params(f, pirate_cargo_loss_pct=40.0)
    left = caravan_crud._remaining_units(_row(f, cid))
    _raid_row(f, f.ship_id, "lost", key="pk", kind=oc.RAID_KIND_PIRATE, caravan_ids=[cid])
    db = f()
    try:
        assert src.apply_cargo_loss(db, "pk").status == src.CARGO_APPLIED
        assert src.apply_cargo_loss(db, "pk").status == src.CARGO_ALREADY
    finally:
        db.close()
    (loss,) = rows(f, "SELECT loss_pct, units_lost FROM econ_caravan_sea_losses WHERE attack_key = 'pk'")
    assert Decimal(str(loss[0])) == Decimal("40")
    assert Decimal(str(loss[1])) == Decimal(str(econ_caravan.cargo_loss_units(left, 40.0, 1, 1)))
    _check(f)


def _world_treasury(f):
    return int(q(f, "SELECT COALESCE(SUM(balance), 0) FROM econ_accounts WHERE kind = :k",
                 k=core.KIND_WORLD_TREASURY) or 0)


def test_lost_pirate_battle_takes_marks_to_the_world_treasury_d3(client, storm, stub_law_notify_send):
    _pirate_sea(storm)
    _enter_502(storm, ALPHA, BETA)
    (r,) = raids(storm)
    set_gold(storm, BETA, 55)
    before, world = money_total(storm), _world_treasury(storm)
    resp = client.post(RAID_RESULT, json={"battle_id": r.battle_id, "sea_raid_id": int(r.id), "winner_team": 1},
                       headers=INTERNAL)
    assert resp.json() == {"status": "lost"}
    assert (gold(storm, ALPHA), gold(storm, BETA)) == (900, 50)               # floor(10 %)
    keys = {k: v for k, v in loot_ops(storm).items()}
    assert sorted(keys) == [f"sea_raid:r{r.id}:c{ALPHA}", f"sea_raid:r{r.id}:c{BETA}"]
    legs = postings(storm, keys[f"sea_raid:r{r.id}:c{ALPHA}"])
    assert [(p[0], p[1], p[2], int(p[4])) for p in legs] == [("character", ALPHA, core.KIND_WORLD_TREASURY, 100)]
    assert _world_treasury(storm) == world + 105 and money_total(storm) == before
    assert bool(raids(storm)[0].loot_done)
    marks = [n for n in ws_events(stub_law_notify_send, src.EV_PIRATES) if "марок" in str(n)]
    assert sorted(n["ws_data"]["character_id"] for n in marks) == [ALPHA, BETA]
    # idempotent
    assert client.post(RAID_RESULT, json={"battle_id": r.battle_id, "sea_raid_id": int(r.id), "winner_team": 1},
                       headers=INTERNAL).json() == {"status": "already"}
    db = storm()
    try:
        assert src.loot_pirate_raid(db, int(r.id))[0] == src.LOOT_SKIPPED
    finally:
        db.close()
    assert src.pirate_loot_followups(storm, now()) == 0
    assert (gold(storm, ALPHA), gold(storm, BETA)) == (900, 50) and money_total(storm) == before


def test_won_pirate_battle_takes_nothing(client, storm):
    _pirate_sea(storm)
    _enter_502(storm, ALPHA)
    (r,) = raids(storm)
    assert client.post(RAID_RESULT, json={"battle_id": r.battle_id, "sea_raid_id": int(r.id), "winner_team": 0},
                       headers=INTERNAL).json() == {"status": "won"}
    assert gold(storm, ALPHA) == 1000 and loot_ops(storm) == {} and not raids(storm)[0].loot_done


# ===================================================================================================================
# admin A1–A5, settings, ship fields, RBAC
# ===================================================================================================================

def _class_body(**kw):
    body = dict(code="frigate", name="Фрегат", price=15000, hull_max=400, capacity=12, crew_slots=6, min_crew=3,
                cargo_capacity=4, zone_minutes=9, repair_price_per_point=10)
    body.update(kw)
    return body


ADMIN_ENDPOINTS = [
    ("get", CLASSES, None, "locations:read"),
    ("post", CLASSES, _class_body(), "locations:update"),
    ("put", f"{CLASSES}/1", {"price": 1}, "locations:update"),
    ("get", PIRATES, None, "locations:read"),
    ("put", f"{PIRATES}/{SEA_EIDO}", {"is_enabled": False, "attack_pct": 0, "mob_template_ids": [], "pack_size": 3},
     "locations:update"),
]


def _call(c, method, path, body):
    return getattr(c, method)(path, json=body) if body is not None else getattr(c, method)(path)


@pytest.mark.parametrize("method, path, body, perm", ADMIN_ENDPOINTS)
def test_admin_endpoints_need_a_token_and_the_permission(client, own, method, path, body, perm):
    assert _call(client, method, path, body).status_code == 401
    as_user(2, "moderator", [p for p in ALL if p != perm])
    assert _call(client, method, path, body).status_code == 403
    as_user(USER_ALPHA)
    assert _call(client, method, path, body).status_code == 403
    assert int(q(own, "SELECT COUNT(*) FROM sea_ship_classes")) == 3
    assert int(q(own, "SELECT price FROM sea_ship_classes WHERE id = 1")) == 2000
    assert int(q(own, "SELECT COUNT(*) FROM sea_pirate_seas")) == 0


def test_ship_classes_list_create_update(admin, own):
    make_owned(own)
    r = admin.get(CLASSES)
    assert r.status_code == 200, r.text
    classes = r.json()["classes"]
    assert [(c["code"], c["ships_count"], c["is_active"]) for c in classes] == [
        ("sloop", 1, True), ("brig", 0, True), ("cog", 0, False)]
    r = admin.post(CLASSES, json=_class_body(deck_image_url="https://x/deck.png"))
    assert r.status_code == 201, r.text
    new = r.json()
    assert (new["code"], new["hull_max"], new["ships_count"], new["deck_image_url"]) == (
        "frigate", 400, 0, "https://x/deck.png")
    r = admin.post(CLASSES, json=_class_body(name="Ещё один"))
    assert (r.status_code, r.json()["detail"]) == (409, sea_admin.MSG_CLASS_CODE_TAKEN.format(code="frigate"))
    r = admin.post(CLASSES, json=_class_body(code="big", min_crew=20, crew_slots=0))
    assert r.status_code == 201                                               # 20 ≤ 1 + 0 + 20
    r = admin.put(f"{CLASSES}/{new['id']}", json={"price": 16000, "is_active": False, "deck_image_url": None})
    assert r.status_code == 200, r.text
    assert (r.json()["price"], r.json()["is_active"], r.json()["deck_image_url"], r.json()["name"]) == (
        16000, False, None, "Фрегат")
    r = admin.put(f"{CLASSES}/{new['id']}", json={"code": "sloop"})
    assert (r.status_code, r.json()["detail"]) == (409, sea_admin.MSG_CLASS_CODE_TAKEN.format(code="sloop"))
    assert admin.put(f"{CLASSES}/9999", json={"price": 1}).status_code == 404
    assert len(admin.get(CLASSES).json()["classes"]) == 5                    # no delete: deactivated, still listed


@pytest.mark.parametrize("change", [
    dict(code="Bad Code"), dict(code="x"), dict(name="<b>x</b>"), dict(name=""), dict(price=-1),
    dict(hull_max=0), dict(min_crew=0), dict(min_crew=21), dict(capacity=201), dict(crew_slots=21),
    dict(cargo_capacity=21), dict(zone_minutes=0), dict(repair_price_per_point=100001),
    dict(deck_image_url="javascript:alert(1)"),
])
def test_ship_class_validation(admin, own, change):
    r = admin.post(CLASSES, json=_class_body(**change))
    assert r.status_code == 422, r.text
    assert int(q(own, "SELECT COUNT(*) FROM sea_ship_classes")) == 3


def test_pirate_seas_view_and_save(admin, own):
    _pirate_sea(own, enabled=False, templates=())                             # creates the templates (row off)
    exec_(own, "DELETE FROM sea_pirate_seas")
    own.season = "summer"
    r = admin.get(PIRATES)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["season"], body["season_mult"], body["boardings"]) == ("summer", 1.5, [])
    assert [(s["region_id"], s["zones_count"], s["is_enabled"], s["attack_pct"], s["mob_template_ids"],
             s["pack_size"]) for s in body["seas"]] == [(SEA_EIDO, 4, False, 0.0, [], 3), (SEA_INNER, 1, False, 0.0,
                                                                                         [], 3)]
    r = admin.put(f"{PIRATES}/{SEA_EIDO}", json={"is_enabled": True, "attack_pct": 12.5,
                                                 "mob_template_ids": [PIRATE_TPL, PIRATE_TPL2, PIRATE_TPL],
                                                 "pack_size": 4})
    assert r.status_code == 200, r.text
    assert (r.json()["is_enabled"], r.json()["attack_pct"], r.json()["mob_template_ids"], r.json()["pack_size"],
            [t["name"] for t in r.json()["templates"]]) == (True, 12.5, [PIRATE_TPL, PIRATE_TPL2], 4,
                                                            ["Морские волки", "Чёрные паруса"])
    row = q(own, "SELECT attack_pct FROM sea_pirate_seas WHERE region_id = :r", r=SEA_EIDO)
    assert Decimal(str(row)) == Decimal("12.5")


@pytest.mark.parametrize("region, body, status, detail", [
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": []}, 400,
     sea_admin.MSG_PIRATE_TEMPLATES_COUNT),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": [999]}, 400,
     sea_admin.MSG_PIRATE_TEMPLATE_MISSING.format(id=999)),
    (R_A, {"is_enabled": False, "attack_pct": 0, "mob_template_ids": []}, 404, sea_admin.MSG_SEA_NOT_FOUND),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 101, "mob_template_ids": [PIRATE_TPL]}, 422, None),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": [PIRATE_TPL], "pack_size": 6}, 422, None),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": [PIRATE_TPL], "pack_size": 0}, 422, None),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": list(range(100, 111))}, 422, None),
    (SEA_EIDO, {"is_enabled": True, "attack_pct": 10, "mob_template_ids": [0]}, 422, None),
])
def test_pirate_sea_validation(admin, own, region, body, status, detail):
    _pirate_sea(own, enabled=False, templates=())
    exec_(own, "DELETE FROM sea_pirate_seas")
    r = admin.put(f"{PIRATES}/{region}", json=body)
    assert r.status_code == status, r.text
    if detail:
        assert r.json()["detail"] == detail
    assert int(q(own, "SELECT COUNT(*) FROM sea_pirate_seas")) == 0


def test_pirate_view_lists_boardings(admin, pw):
    b, g = _fight(pw, admin)
    as_user(1, "admin", ALL)
    (row,) = admin.get(PIRATES).json()["boardings"]
    assert (row["id"], row["attacker"]["id"], row["victim"]["id"], row["zone"]["id"], row["status"]) == (
        b, pw.sid, pw.ship_id, Z2, "fighting")
    assert row["battles"] == [{"group_no": 1, "battle_id": g.battle_id, "status": "fighting"}]


OWN_SETTING_NAMES = list(sea_admin.OWN_SETTING_FIELDS)


def test_settings_carry_the_22_fields_and_deck_regions(admin, own):
    assert len(OWN_SETTING_NAMES) + 1 == 22
    r = admin.get(SETTINGS)
    assert r.status_code == 200, r.text
    body = r.json()
    for name in OWN_SETTING_NAMES + ["player_deck_region_id"]:
        assert name in body
    assert (body["owner_max_ships"], body["hull_boarding_pct"], body["pirate_skip_harbour_zones"],
            body["pirate_season_mult_winter"]) == (1, 20.0, True, 0.5)
    assert [o["id"] for o in body["deck_region_options"]] == [SEA_EIDO, SEA_INNER]
    put = dict(BASE_SETTINGS, owner_max_ships=3, hull_boarding_pct=25.5, pirate_skip_harbour_zones=False,
               piracy_wanted_points=120, pirate_marks_pct=7, player_deck_region_id=SEA_INNER)
    r = admin.put(SETTINGS, json=put)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["owner_max_ships"], out["hull_boarding_pct"], out["pirate_skip_harbour_zones"],
            out["piracy_wanted_points"], out["pirate_marks_pct"], out["player_deck_region_id"]) == (
        3, 25.5, False, 120, 7.0, SEA_INNER)
    p = sea_crud.load_params(own())
    assert (p.owner_max_ships, Decimal(str(p.hull_boarding_pct)), bool(p.pirate_skip_harbour_zones)) == (
        3, Decimal("25.5"), False)
    r = admin.put(SETTINGS, json=BASE_SETTINGS)                               # omitted = kept
    assert (r.json()["owner_max_ships"], r.json()["player_deck_region_id"]) == (3, SEA_INNER)
    r = admin.put(SETTINGS, json=dict(BASE_SETTINGS, player_deck_region_id=R_A))
    assert (r.status_code, r.json()["detail"]) == (400, sea_admin.MSG_DECK_REGION)
    r = admin.put(SETTINGS, json=dict(BASE_SETTINGS, player_deck_region_id=None))   # explicit null = clear
    assert r.status_code == 200 and r.json()["player_deck_region_id"] is None


@pytest.mark.parametrize("name, value", [
    ("owner_max_ships", 11), ("owner_max_ships", -1), ("hull_boarding_pct", 100.5), ("pirate_marks_pct", -1),
    ("piracy_wanted_points", 0), ("piracy_wanted_points", 1001), ("pirate_season_mult_summer", 10.5),
    ("owner_idle_minutes", 4), ("restore_hours", 169), ("player_deck_region_id", 0),
])
def test_settings_bounds(admin, own, name, value):
    r = admin.put(SETTINGS, json=dict(BASE_SETTINGS, **{name: value}))
    assert r.status_code == 422, r.text
    assert sea_crud.load_params(own()).owner_max_ships == 1


def test_ship_admin_owned_fields_and_refusals(admin, own):
    sid = make_owned(own)
    r = admin.get(SHIPS)
    assert r.status_code == 200, r.text
    by_id = {s["id"]: s for s in r.json()}
    o = by_id[sid]
    assert (o["kind"], o["owner_id"], o["class_id"], o["class_name"], o["home_port"]["id"], o["hull"],
            o["hull_max"], o["guard_count"]) == (oc.KIND_OWNED, ALPHA, 1, "Шлюп", P_A, 100, 100, 0)
    line = by_id[own.ship_id]
    assert (line["kind"], line["owner_id"], line["hull_max"]) == (oc.KIND_LINE, None, 300)
    for body, detail in (({"stops": [{"port_location_id": P_A}, {"port_location_id": P_B}]},
                          sea_admin.MSG_OWNED_ROUTE),
                         ({"is_loop": True}, sea_admin.MSG_OWNED_ROUTE),
                         ({"captain_npc_id": CAPTAIN2}, sea_admin.MSG_OWNED_CAPTAIN),
                         ({"guard_count": 2}, sea_admin.MSG_OWNED_GUARDS)):
        r = admin.patch(f"{SHIPS}/{sid}", json=body)
        assert (r.status_code, r.json()["detail"]) == (409, detail), body
    r = admin.patch(f"{SHIPS}/{sid}", json={"hull": 101})
    assert (r.status_code, r.json()["detail"]) == (400, sea_admin.MSG_HULL_OVER_MAX)
    r = admin.patch(f"{SHIPS}/{sid}", json={"hull": 40, "name": "Чайка", "guard_count": 0})
    assert r.status_code == 200, r.text
    assert (r.json()["hull"], r.json()["name"], r.json()["kind"]) == (40, "Чайка", oc.KIND_OWNED)
    s = ship(own, sid)
    assert (s.kind, s.owner_character_id, s.captain_npc_id, s.hull) == (oc.KIND_OWNED, ALPHA, None, 40)
    r = admin.patch(f"{SHIPS}/{own.ship_id}", json={"guard_count": 3, "hull_max": 200})
    assert r.status_code == 200, r.text
    assert (r.json()["guard_count"], r.json()["hull_max"], r.json()["hull"]) == (3, 200, 200)   # hull clamped
    assert admin.patch(f"{SHIPS}/{own.ship_id}", json={"guard_count": 6}).status_code == 422
