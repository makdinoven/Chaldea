"""FEAT-217 QA (#16): own player ships end to end on SQLite (features/FEAT-217 §3.1, §3.5–§3.8, D6, D7, D9).

World = the FEAT-214 ``storm`` world (:mod:`tests.sea_storm_world` on :mod:`tests.sea_world`: zones 501–505, ports
103 «Тракт» (region 10, country 1) → zone 501, 200 «Оазис» (region 20, country 2) → 503, 110 «Нива» (region 11,
country 1) → 504; line ship 1 «Морская дева», deck 600; orphan decks 601 / 602 of sea region 30) plus:

* ``Locations.is_pirate_haven`` (LS 062);
* «Владелец порта» NPCs 72 @103 and 73 @200 (role ``port_owner``);
* ship classes 1 «Шлюп» (2000, hull 100, 4 seats, 2 crew slots, min crew 1, hold 1, 8 min, repair 5),
  2 «Бриг» (8000, 250, 10, 4, 2, 3, 10 min, 8), 3 «Ког» (inactive);
* decks 610 / 611 for ships created directly (``make_owned``);
* ``locations_client.create_ship_deck`` → :class:`FakeDecks` (renames the orphan / inserts 650, 651, …).

Cargo / sinking-with-cargo tests run on the FEAT-215 ``sc`` world (:mod:`tests.test_sea_caravans`: a real dispatched
sea caravan 100 → 103 ⚓ 200 → 210 with freight in ``caravan_escrow``).

Covers: P1–P18 happy paths and refusals (buy with orphan-deck reuse / new deck / LS fallback and outage, limit, 402,
name / class / NPC / gate; repair, restore; settings with ticket refunds; tickets into ``sea_escrow``; crew join /
leave / dismiss; passenger card; bridge), the sea pass (departure with crew and NPC wage, late refusals, D6 storm,
D7 burnt ticket → owner; course + step + storm hull; docking refused for a wanted captain vs a pirate haven, also
late at the pass; voyage end payout / refund with landing; autopilot on owner leaving / unconscious / idle D9 and
around refusing ports), cargo take / release / unload with freight to the owner / strand, pending hull of final
monster / pirate attacks (once), sinking (KO in the nearest port by sea, ticket refunds, crew passes closed, cargo
``sunk`` → 0-unit delivery), restore of own and line ships, line ships unchanged (hull repaired at docking, schedule,
no ``sea_escrow``). After money steps: world money unchanged, ``sea_escrow`` == its expected sum and the caravan
escrow == its expected sum. Security: 401 without a token, 403 for someone else's character / ship, 404 / 422 for
invalid ids. D8 (NPC pirates skip harbour zones) is not testable here — the NPC pirate roll is task #8 (not built).
"""

from datetime import timedelta
from decimal import Decimal

import pytest

import econ_core as core
import econ_ledger
import economy_caravan_crud as caravan_crud
import locations_client
import models
import sea_cargo
import sea_core
import sea_crud
import sea_owned
import sea_owned_core as oc
import sea_owned_pass as sop
import sea_pass
from tests.law_world import set_wanted
from tests.sea_storm_world import add_player, add_storm, set_params, storm, ws_events  # noqa: F401
from tests.sea_world import (  # noqa: F401  (fixtures)
    ALPHA, BETA, CAPTAIN, DECK, DECK2, DECK_FREE, GAMMA, LAND, P_A, P_B, P_C, SEA_EIDO, SEA_INNER, USER_ALPHA,
    USER_BETA, USER_GAMMA, Z1, Z2, Z3, Z4, api, as_user, buy, client, depart, exec_, gold, law_world, loc, money_total,
    now, op, passes, place, postings, q, rep_world, rows, run_ship, sea, set_gold, set_ship, ship,
)
from tests.test_econ_tick_events import calendar  # noqa: F401  (autouse: no calendar HTTP)
from tests.test_sea_caravans import _check, _cpass, _row, _waiting, sc  # noqa: F401

OWNER_NPC, OWNER_NPC_B = 72, 73
SLOOP, BRIG, COG = 1, 2, 3
OWN_DECK, OWN_DECK2 = 610, 611
STRANGER, USER_STRANGER = 44, 14
NEW_DECK = 650

# id, code, name, price, hull_max, capacity, crew_slots, min_crew, cargo, zone_minutes, repair, active
CLASSES = (
    (SLOOP, "sloop", "Шлюп", 2000, 100, 4, 2, 1, 1, 8, 5, True),
    (BRIG, "brig", "Бриг", 8000, 250, 10, 4, 2, 3, 10, 8, True),
    (COG, "cog", "Ког", 500, 50, 2, 1, 1, 0, 12, 3, False),
)


# ===================================================================================================================
# world
# ===================================================================================================================

class FakeDecks:
    """``locations_client.create_ship_deck`` stand-in: an orphan is renamed, else a new deck 650, 651, … is
    inserted. ``fail = {"orphan" | "new": status}`` raises ``ShipDeckError(status)`` (None = transport)."""

    def __init__(self, f):
        self.f = f
        self.calls = []
        self.fail = {}
        self.created = 0

    async def __call__(self, region_id, name, image_url=None, location_id=None):
        self.calls.append((int(region_id), name, image_url, int(location_id) if location_id else None))
        key = "orphan" if location_id else "new"
        if key in self.fail:
            raise locations_client.ShipDeckError(self.fail[key])
        if location_id:
            exec_(self.f, "UPDATE Locations SET name = :n WHERE id = :l", n=name, l=int(location_id))
            return int(location_id)
        new_id = NEW_DECK + self.created
        self.created += 1
        exec_(self.f, "INSERT INTO Locations (id, name, region_id) VALUES (:i, :n, :r)", i=new_id, n=name,
              r=int(region_id))
        return new_id


def _owned_world(f, monkeypatch):
    exec_(f, "ALTER TABLE Locations ADD COLUMN is_pirate_haven INTEGER NOT NULL DEFAULT 0")
    exec_(f, "INSERT INTO Locations (id, name, region_id) VALUES (610, 'Палуба Ласточки', 30), "
             "(611, 'Палуба Буревестника', 30)")
    db = f()
    try:
        with econ_ledger.allow_direct_balance_write(db):
            for cid, name, where in ((OWNER_NPC, "Владелец Тракта", P_A), (OWNER_NPC_B, "Владелец Оазиса", P_B)):
                db.add(models.Character(id=cid, name=name, user_id=None, id_subrace=1, id_class=1, id_race=1,
                                        appearance="-", avatar=f"po-{cid}", is_npc=True,
                                        npc_role=oc.PORT_OWNER_ROLE, npc_status="alive", current_location_id=where,
                                        level=5, currency_balance=0))
        t = now()
        for (cid, code, name, price, hull, cap, slots, minc, cargo, zm, rep, active) in CLASSES:
            db.add(models.SeaShipClass(id=cid, code=code, name=name, price=price, hull_max=hull, capacity=cap,
                                       crew_slots=slots, min_crew=minc, cargo_capacity=cargo, zone_minutes=zm,
                                       repair_price_per_point=rep, sort_order=cid, is_active=active, created_at=t,
                                       updated_at=t))
        db.commit()
    finally:
        db.close()
    set_gold(f, ALPHA, 5000)
    set_gold(f, BETA, 1000)
    set_gold(f, GAMMA, 1000)
    place(f, GAMMA, P_A)
    f.decks = FakeDecks(f)
    monkeypatch.setattr(locations_client, "create_ship_deck", f.decks)
    return f


@pytest.fixture
def own(storm, monkeypatch):
    return _owned_world(storm, monkeypatch)


@pytest.fixture
def own_sc(sc, monkeypatch):
    return _owned_world(sc, monkeypatch)


@pytest.fixture
def alpha(client, own):
    as_user(USER_ALPHA)
    return client


# ===================================================================================================================
# helpers
# ===================================================================================================================

def make_owned(f, *, code="sloop", owner=ALPHA, port=P_A, deck=OWN_DECK, name="Ласточка", **cols):
    """An own ship inserted directly (the purchase path itself is covered by the P2 tests)."""
    db = f()
    try:
        cls = db.query(models.SeaShipClass).filter(models.SeaShipClass.code == code).one()
        t = now()
        s = models.SeaShip(
            name=name, captain_npc_id=None, deck_location_id=deck, capacity=cls.capacity, crew_slots=cls.crew_slots,
            zone_minutes=cls.zone_minutes, fare_base=0, fare_per_zone=0, is_loop=False, is_active=True,
            status=sea_core.STATUS_DOCKED, stop_index=0, direction=sea_core.DIRECTION_FORWARD, trip_no=0,
            docked_port_id=port, departs_at=None, created_at=t, updated_at=t, cargo_capacity=cls.cargo_capacity,
            kind=oc.KIND_OWNED, owner_character_id=owner, class_id=int(cls.id), home_port_id=port,
            hull_max=cls.hull_max, hull=cls.hull_max, guard_count=0, npc_sailors=0, voyage_port_id=None,
            ticket_price=0, autopilot=False, sink_count=0)
        for k, v in cols.items():
            setattr(s, k, v)
        db.add(s)
        db.commit()
        return int(s.id)
    finally:
        db.close()


def call(f, fn, *args, **kwargs):
    """A crud call in its own committed transaction."""
    db = f()
    try:
        result = fn(db, *args, **kwargs)
        db.commit()
        return result
    finally:
        db.close()


def sail(f, sid, zone=Z2, when=None, **cols):
    """Put an own ship at sea, idle in ``zone`` (trip 1, last order ``when``)."""
    base = dict(status=sea_core.STATUS_SAILING, docked_port_id=None, current_zone_id=zone, leg_path=[zone],
                leg_pos=0, next_zone_at=None, next_port_id=None, trip_no=1, last_port_id=P_A,
                last_order_at=when or now(), departs_at=None, autopilot=False)
    base.update(cols)
    set_ship(f, sid, **base)


def char(f, cid):
    db = f()
    try:
        row = db.get(models.Character, int(cid))
        db.expunge(row)
        return row
    finally:
        db.close()


def sea_escrow(f):
    return int(q(f, "SELECT COALESCE(SUM(balance), 0) FROM econ_accounts WHERE kind = 'sea_escrow'") or 0)


def escrows_ok(f):
    """Both escrow invariants: ``sea_escrow`` == Σ open own-ship fares; ``caravan_escrow`` == its expected sum."""
    db = f()
    try:
        assert sea_owned.escrow_expected(db) == sea_escrow(f)
        assert caravan_crud.escrow_expected(db) == caravan_crud.escrow_balance(db)
    finally:
        db.close()
    assert rows(f, "SELECT kind FROM econ_accounts WHERE allow_negative = 0 AND balance < 0 "
                   "AND kind <> 'character'") == []


def op_by_key(f, key):
    r = rows(f, "SELECT id, op_type FROM econ_operations WHERE idempotency_key = :k", k=key)
    return (int(r[0][0]), r[0][1]) if r else (None, None)


def ops_of(f, op_type):
    return [int(r[0]) for r in rows(f, "SELECT id FROM econ_operations WHERE op_type = :t ORDER BY id", t=op_type)]


def events(stub, event):
    return ws_events(stub, event)


def depart_now(f, sid, character=ALPHA, user=USER_ALPHA):
    """P9 order + the next pass one minute later; returns the pass time."""
    t = now()
    call(f, sop.request_departure, character, user, sid, now=t)
    when = t + timedelta(minutes=1)
    run_ship(f, when, sid)
    return when


def settings(f, sid, voyage=P_B, price=0, npc=0, character=ALPHA, user=USER_ALPHA):
    return call(f, sea_owned.update_settings, character, user, sid, voyage, price, npc)


def ticket(f, sid, character, user):
    return call(f, lambda db: int(sea_owned.buy_owned_ticket(db, character, user, sid).pass_row.id))


def join(f, sid, character, user):
    return call(f, lambda db: int(sea_owned.join_crew(db, character, user, sid).pass_row.id))


def pass_row(f, pass_id):
    db = f()
    try:
        row = db.get(models.SeaPass, int(pass_id))
        db.expunge(row)
        return row
    finally:
        db.close()


def add_raid(f, sid, key, status, kind="monster", group_no=1):
    db = f()
    try:
        db.add(models.SeaRaid(ship_id=sid, attack_key=key, group_no=group_no, deck_location_id=OWN_DECK, zone_id=Z2,
                              mob_template_id=40, monster_name="Кракен", player_ids=[ALPHA], status=status,
                              created_at=now(), kind=kind))
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------------------------------- HTTP

def _buy(c, character=ALPHA, class_id=SLOOP, name="Ласточка", npc=OWNER_NPC):
    return c.post(f"/characters/sea/shipyard/{npc}/buy",
                  json={"character_id": character, "class_id": class_id, "name": name})


def _yard(c, npc, action, ship_id, character=ALPHA):
    return c.post(f"/characters/sea/shipyard/{npc}/{action}", json={"character_id": character, "ship_id": ship_id})


def _settings(c, sid, voyage=P_B, price=0, npc=0, character=ALPHA):
    return c.put(f"/characters/sea/ships/{sid}/settings",
                 json={"character_id": character, "voyage_port_id": voyage, "ticket_price": price,
                       "npc_sailors": npc})


def _owned_post(c, sid, action, character):
    return c.post(f"/characters/sea/owned/{sid}/{action}", json={"character_id": character})


def _ship_post(c, sid, action, character=ALPHA, **extra):
    return c.post(f"/characters/sea/ships/{sid}/{action}", json={"character_id": character, **extra})


def _bridge(c, sid, character=ALPHA):
    return c.get(f"/characters/sea/ships/{sid}/bridge", params={"character_id": character})


# ===================================================================================================================
# P2 purchase
# ===================================================================================================================

def test_buy_reuses_an_orphan_deck_and_pays_the_port_treasury(alpha, own, stub_law_notify_send):
    before = money_total(own)
    r = _buy(alpha)
    assert r.status_code == 201, r.text
    body = r.json()
    assert own.decks.calls == [(SEA_EIDO, "Ласточка", None, DECK2)]          # the lowest-id orphan deck, renamed
    assert (body["status"], body["home_port"]["id"], body["docked_port"]["id"]) == ("docked", P_A, P_A)
    assert (body["hull"], body["hull_max"], body["seats"], body["cargo_capacity"], body["min_crew"],
            body["class_name"], body["deck_location_id"]) == (100, 100, 4, 1, 1, "Шлюп", DECK2)
    s = ship(own, body["id"])
    assert (s.kind, s.owner_character_id, s.class_id, s.home_port_id, s.captain_npc_id, s.zone_minutes,
            s.crew_slots) == (oc.KIND_OWNED, ALPHA, SLOOP, P_A, None, 8, 2)
    assert gold(own, ALPHA) == 3000
    op_id, op_type = op_by_key(own, f"ship:s{s.id}:buy")
    assert op_type == core.OP_SHIP_PURCHASE
    legs = postings(own, op_id)
    assert sum(int(r[4]) for r in legs if (r[0], r[1]) == ("character", ALPHA)) == 2000
    assert {(r[2], r[3]) for r in legs} <= {("region_treasury", 10), ("country_treasury", 1)}
    assert money_total(own) == before
    assert any("Купил корабль" in d for d in
               [r[0] for r in rows(own, "SELECT description FROM character_logs WHERE character_id = :c", c=ALPHA)])
    assert len(events(stub_law_notify_send, "ship_bought")) == 1
    escrows_ok(own)


def test_buy_without_an_orphan_creates_a_new_deck(alpha, own):
    exec_(own, "UPDATE sea_settings SET player_deck_region_id = :r", r=SEA_INNER)   # only a sea zone there
    r = _buy(alpha)
    assert r.status_code == 201, r.text
    assert own.decks.calls == [(SEA_INNER, "Ласточка", None, None)]
    assert r.json()["deck_location_id"] == NEW_DECK


def test_buy_falls_back_to_a_new_deck_when_the_orphan_was_taken(alpha, own):
    own.decks.fail = {"orphan": 409}
    r = _buy(alpha)
    assert r.status_code == 201, r.text
    assert [c[3] for c in own.decks.calls] == [DECK2, None]
    assert r.json()["deck_location_id"] == NEW_DECK


@pytest.mark.parametrize("fail", [{"orphan": None}, {"orphan": 404, "new": 500}])
def test_buy_with_locations_service_down_is_503_and_writes_nothing(alpha, own, fail):
    own.decks.fail = fail
    r = _buy(alpha)
    assert (r.status_code, r.json()["detail"]) == (503, sea_owned.MSG_SHIPYARD_CLOSED)
    assert int(q(own, "SELECT COUNT(*) FROM sea_ships WHERE kind = 'owned'")) == 0
    assert gold(own, ALPHA) == 5000


def test_buy_limit_and_closed_sales(alpha, own):
    assert _buy(alpha).status_code == 201
    r = _buy(alpha, name="Вторая")
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_LIMIT.format(n=1))
    assert gold(own, ALPHA) == 3000 and len(own.decks.calls) == 1             # refused before the LS call
    view = alpha.get(f"/characters/sea/shipyard/{OWNER_NPC}", params={"character_id": ALPHA}).json()
    assert (view["can_buy"], view["reason"]) == (False, sea_owned.MSG_LIMIT.format(n=1))
    assert [c["code"] for c in view["classes"]] == ["sloop", "brig"]          # the inactive class is not offered
    assert view["my_ships"][0]["here"] is True and view["my_ships"][0]["repair_cost"] is None
    set_params(own, owner_max_ships=2)
    r = _buy(alpha, name="Вторая")
    assert r.status_code == 201 and r.json()["deck_location_id"] == DECK_FREE  # the next orphan
    set_params(own, owner_max_ships=0)
    as_user(USER_BETA)
    r = _buy(alpha, character=BETA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_SALES_CLOSED)


def test_buy_without_money_is_402_before_the_deck_call(alpha, own):
    set_gold(own, ALPHA, 1999)
    r = _buy(alpha)
    assert r.status_code == 402
    detail = r.json()["detail"]
    assert (detail["error"], detail["required"], detail["balance"]) == ("insufficient_gold", 2000, 1999)
    assert own.decks.calls == [] and gold(own, ALPHA) == 1999
    assert int(q(own, "SELECT COUNT(*) FROM sea_ships")) == 1


@pytest.mark.parametrize("class_id, name, status, detail", [
    (COG, "Ласточка", 409, sea_owned.MSG_CLASS_INACTIVE),
    (999, "Ласточка", 404, sea_owned.MSG_CLASS_NOT_FOUND),
    (SLOOP, "Я", 400, sea_owned.MSG_BAD_NAME),
    (SLOOP, "<b>Я</b>", 400, sea_owned.MSG_BAD_NAME),
    (SLOOP, "Ж" * 41, 400, sea_owned.MSG_BAD_NAME),
])
def test_buy_refuses_bad_class_or_name(alpha, own, class_id, name, status, detail):
    r = _buy(alpha, class_id=class_id, name=name)
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    assert own.decks.calls == [] and gold(own, ALPHA) == 5000


def test_buy_name_is_cleaned_of_html(alpha, own):
    r = _buy(alpha, name="<script>x</script>Чайка")
    assert r.status_code == 201, r.text
    assert "<" not in r.json()["name"] and "Чайка" in r.json()["name"]


def test_buy_security_and_npc_context(client, own):
    assert _buy(client).status_code == 401                                    # no token
    as_user(USER_BETA)
    r = _buy(client)                                                          # someone else's character
    assert (r.status_code, r.json()["detail"]) == (403, sea_crud.MSG_NOT_OWNER)
    as_user(USER_ALPHA)
    r = _buy(client, npc=CAPTAIN)                                             # a captain, not a port owner
    assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_PORT_OWNER_NOT_FOUND)
    r = _buy(client, npc=OWNER_NPC_B)                                         # the port owner of another port
    assert (r.status_code, r.json()["detail"]) == (400, sea_owned.MSG_NOT_AT_PORT_OWNER)
    assert _buy(client, npc=0).status_code == 422
    assert client.post(f"/characters/sea/shipyard/{OWNER_NPC}/buy",
                       json={"character_id": ALPHA, "class_id": "1; DROP TABLE sea_ships", "name": "x"}
                       ).status_code == 422
    own.gate.return_value = False
    r = _buy(client)
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_GATE_CLOSED)
    own.gate.return_value = True
    exec_(own, "UPDATE characters SET current_location_id = :l WHERE id IN (:a, :n)", l=LAND, a=ALPHA, n=OWNER_NPC)
    r = _buy(client)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_PORT_OWNER_NOT_IN_PORT)
    assert own.decks.calls == [] and gold(own, ALPHA) == 5000
    assert int(q(own, "SELECT COUNT(*) FROM sea_ships")) == 1


# ===================================================================================================================
# P3 repair / P4 restore
# ===================================================================================================================

def test_repair_charges_per_point_once(alpha, own):
    before = money_total(own)
    sid = make_owned(own, hull=40)
    view = alpha.get(f"/characters/sea/shipyard/{OWNER_NPC}", params={"character_id": ALPHA}).json()
    assert view["my_ships"][0]["repair_cost"] == 300                          # (100 − 40) × 5
    r = _yard(alpha, OWNER_NPC, "repair", sid)
    assert r.status_code == 200, r.text
    assert r.json()["hull"] == 100 and gold(own, ALPHA) == 4700
    assert [op(own, i)[0] for i in ops_of(own, core.OP_SHIP_REPAIR)] == [core.OP_SHIP_REPAIR]
    r = _yard(alpha, OWNER_NPC, "repair", sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_HULL_FULL)
    assert gold(own, ALPHA) == 4700 and money_total(own) == before


def test_repair_refusals(alpha, own):
    sid = make_owned(own, hull=40, port=P_B)
    r = _yard(alpha, OWNER_NPC, "repair", sid)                                # docked in another port
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_HERE)
    other = make_owned(own, owner=BETA, deck=OWN_DECK2, hull=10)
    r = _yard(alpha, OWNER_NPC, "repair", other)
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER)
    r = _yard(alpha, OWNER_NPC, "repair", own.ship_id)                        # a line ship
    assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_OWNED_NOT_FOUND)
    r = _yard(alpha, OWNER_NPC, "repair", 99999)
    assert r.status_code == 404
    assert _yard(alpha, OWNER_NPC, "repair", 0).status_code == 422
    set_ship(own, sid, docked_port_id=P_A)
    set_gold(own, ALPHA, 10)
    assert _yard(alpha, OWNER_NPC, "repair", sid).status_code == 402
    assert ship(own, sid).hull == 40 and ship(own, other).hull == 10


def test_restore_at_the_home_port_and_the_pass_brings_it_back(alpha, own, stub_law_notify_send):
    before = money_total(own)
    sid = make_owned(own, status=oc.STATUS_SUNK, hull=0, docked_port_id=None, sink_count=1, sunk_at=now())
    place(own, ALPHA, P_B)                                                    # not the home port
    r = _yard(alpha, OWNER_NPC_B, "restore", sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_HOME_PORT)
    place(own, ALPHA, P_A)
    view = alpha.get(f"/characters/sea/shipyard/{OWNER_NPC}", params={"character_id": ALPHA}).json()
    assert view["my_ships"][0]["restore_cost"] == 600 and view["my_ships"][0]["here"] is True
    r = _yard(alpha, OWNER_NPC, "restore", sid)
    assert r.status_code == 200, r.text
    assert gold(own, ALPHA) == 4400                                           # ceil(2000 × 30 %)
    assert op_by_key(own, f"ship:s{sid}:restore:1")[1] == core.OP_SHIP_RESTORE
    s = ship(own, sid)
    assert s.status == oc.STATUS_SUNK and s.restore_ready_at is not None
    assert timedelta(hours=23, minutes=59) <= s.restore_ready_at - now() <= timedelta(hours=24)
    r = _yard(alpha, OWNER_NPC, "restore", sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_RESTORING)

    run_ship(own, s.restore_ready_at - timedelta(minutes=1), sid)
    assert ship(own, sid).status == oc.STATUS_SUNK                            # not yet
    out = run_ship(own, s.restore_ready_at + timedelta(minutes=1), sid)
    assert sop.EV_SHIP_RESTORED in out.events
    s = ship(own, sid)
    assert (s.status, s.docked_port_id, s.hull, s.sunk_at, s.restore_ready_at, s.current_zone_id) == (
        sea_core.STATUS_DOCKED, P_A, 100, None, None, Z1)
    assert len(events(stub_law_notify_send, sop.EV_SHIP_RESTORED)) == 1
    r = _yard(alpha, OWNER_NPC, "restore", sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_SUNK)
    assert money_total(own) == before


# ===================================================================================================================
# P5 / P7 settings / P15–P18 tickets, crew
# ===================================================================================================================

def test_settings_and_their_refusals(alpha, own):
    sid = make_owned(own)
    r = _settings(alpha, sid, voyage=P_B, price=50)
    assert r.status_code == 200, r.text
    assert (r.json()["voyage_port"]["id"], r.json()["ticket_price"], r.json()["npc_sailors"]) == (P_B, 50, 0)
    r = _settings(alpha, sid, npc=1)                                          # sloop: min crew 1 → no NPC sailors
    assert (r.status_code, r.json()["detail"]) == (400, sea_owned.MSG_NPC_SAILORS_MAX.format(n=0))
    r = _settings(alpha, sid, voyage=P_A)
    assert (r.status_code, r.json()["detail"]) == (400, sea_owned.MSG_VOYAGE_SAME)
    r = _settings(alpha, sid, voyage=LAND)
    assert (r.status_code, r.json()["detail"]) == (400, sea_owned.MSG_VOYAGE_NOT_PORT)
    assert _settings(alpha, sid, price=100001).status_code == 422
    assert _settings(alpha, sid, price=-1).status_code == 422
    r = _settings(alpha, sid, voyage=None, price=0)                           # free sailing
    assert r.status_code == 200 and r.json()["voyage_port"] is None
    brig = make_owned(own, code="brig", deck=OWN_DECK2, owner=ALPHA)
    assert _settings(alpha, brig, npc=1).json()["npc_sailors"] == 1           # brig: min crew 2 → 1 NPC
    sail(own, sid)
    r = _settings(alpha, sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_DOCKED)
    mine = alpha.get("/characters/sea/ships/mine", params={"character_id": ALPHA}).json()["ships"]
    assert sorted(s["id"] for s in mine) == [sid, brig]


def test_ticket_into_sea_escrow_and_refund_on_voyage_change(client, own, stub_law_notify_send):
    before = money_total(own)
    sid = make_owned(own)
    settings(own, sid, voyage=P_B, price=50)
    as_user(USER_BETA)
    r = _owned_post(client, sid, "ticket", BETA)
    assert r.status_code == 201, r.text
    (p,) = passes(own, sid, BETA)
    assert (p.kind, p.first_trip, p.last_trip, p.from_port_id, p.to_port_id, p.fare) == ("ticket", 1, 1, P_A, P_B, 50)
    assert op(own, p.fare_op_id)[0] == core.OP_SEA_OWNER_FARE
    assert [(r[0], r[2], r[4]) for r in postings(own, p.fare_op_id)] == [("character", "sea_escrow", 50)]
    assert gold(own, BETA) == 950 and sea_escrow(own) == 50
    escrows_ok(own)
    r = _owned_post(client, sid, "ticket", BETA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_crud.MSG_ALREADY_PASS)
    card = client.get(f"/characters/sea/owned/{sid}", params={"character_id": BETA}).json()
    assert card["my_pass"] == {"kind": "ticket", "status": "active"} and card["can_buy"] is False

    as_user(USER_ALPHA)
    assert _settings(client, sid, voyage=P_C, price=50).status_code == 200    # the captain changes the voyage
    p = pass_row(own, p.id)
    assert p.status == sea_core.PASS_REFUNDED and op(own, p.refund_op_id)[0] == core.OP_SEA_OWNER_REFUND
    assert gold(own, BETA) == 1000 and sea_escrow(own) == 0
    (n,) = events(stub_law_notify_send, "refund")
    assert n["ws_data"]["character_id"] == BETA
    settings(own, sid, voyage=P_C, price=60)                                  # same voyage: nothing refunded
    escrows_ok(own)
    assert money_total(own) == before


def test_ticket_refusals(client, own):
    sid = make_owned(own, capacity=1)
    as_user(USER_ALPHA)
    settings(own, sid, voyage=None)
    as_user(USER_BETA)
    r = _owned_post(client, sid, "ticket", BETA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NO_VOYAGE)
    settings(own, sid, voyage=P_B, price=50)
    set_gold(own, BETA, 10)
    assert _owned_post(client, sid, "ticket", BETA).status_code == 402
    set_gold(own, BETA, 1000)
    place(own, BETA, LAND)
    r = _owned_post(client, sid, "ticket", BETA)                              # not in the port
    assert (r.status_code, r.json()["detail"]) == (400, sea_owned.MSG_NOT_AT_SHIP)
    place(own, BETA, P_A)
    assert _owned_post(client, sid, "ticket", BETA).status_code == 201
    as_user(USER_GAMMA)
    r = _owned_post(client, sid, "ticket", GAMMA)                             # the only seat is sold
    assert (r.status_code, r.json()["detail"]) == (409, sea_crud.MSG_NO_SEATS)
    r = _owned_post(client, sid, "ticket", BETA)                              # someone else's character
    assert (r.status_code, r.json()["detail"]) == (403, sea_crud.MSG_NOT_OWNER)
    as_user(USER_ALPHA)
    r = _owned_post(client, sid, "ticket", ALPHA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_OWNER_SELF)
    r = _owned_post(client, own.ship_id, "ticket", ALPHA)                     # a line ship id
    assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_OWNED_NOT_FOUND)
    assert _owned_post(client, 0, "ticket", ALPHA).status_code == 422
    assert gold(own, GAMMA) == 1000 and sea_escrow(own) == 50
    escrows_ok(own)


def test_crew_join_leave_and_dismiss(client, own, stub_law_notify_send):
    sid = make_owned(own, crew_slots=1)
    as_user(USER_BETA)
    r = _owned_post(client, sid, "crew/join", BETA)
    assert r.status_code == 201, r.text
    (p,) = passes(own, sid, BETA)
    assert (p.kind, p.first_trip, p.last_trip, p.fare) == ("sailor", 1, oc.OPEN_TRIP, 0)
    r = _owned_post(client, sid, "crew/join", BETA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_IN_CREW)
    settings(own, sid, voyage=P_B, price=10)
    r = _owned_post(client, sid, "ticket", BETA)                              # a crew member needs no ticket
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_IN_CREW)
    as_user(USER_GAMMA)
    r = _owned_post(client, sid, "crew/join", GAMMA)                          # one crew slot only
    assert (r.status_code, r.json()["detail"]) == (409, sea_crud.MSG_NO_CREW_SLOTS)
    r = _owned_post(client, sid, "crew/leave", GAMMA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_IN_CREW)
    as_user(USER_ALPHA)
    r = _owned_post(client, sid, "crew/join", ALPHA)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_OWNER_SELF)
    mine = client.get("/characters/sea/ships/mine", params={"character_id": ALPHA}).json()["ships"][0]
    assert mine["crew"] == [{"character_id": BETA, "name": char(own, BETA).name, "aboard": False}]

    place(own, BETA, OWN_DECK)                                                # on the deck → put ashore on leave
    as_user(USER_BETA)
    r = _owned_post(client, sid, "crew/leave", BETA)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert pass_row(own, p.id).status == sea_core.PASS_COMPLETED and loc(own, BETA) == P_A
    own.left.assert_called_with(BETA, OWN_DECK)

    as_user(USER_GAMMA)
    assert _owned_post(client, sid, "crew/join", GAMMA).status_code == 201
    place(own, GAMMA, OWN_DECK)
    as_user(USER_BETA)
    r = client.post(f"/characters/sea/ships/{sid}/crew/{GAMMA}/dismiss", json={"character_id": BETA})
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER)
    as_user(USER_ALPHA)
    r = client.post(f"/characters/sea/ships/{sid}/crew/{BETA}/dismiss", json={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_NOT_CREW)
    r = client.post(f"/characters/sea/ships/{sid}/crew/{GAMMA}/dismiss", json={"character_id": ALPHA})
    assert r.status_code == 200 and r.json()["crew"] == []
    assert loc(own, GAMMA) == P_A and len(events(stub_law_notify_send, "crew_dismissed")) == 1


def test_owned_card_only_where_the_ship_is(client, own):
    sid = make_owned(own)
    settings(own, sid, voyage=P_B, price=25)
    as_user(USER_BETA)
    card = client.get(f"/characters/sea/owned/{sid}", params={"character_id": BETA}).json()
    assert (card["owner_name"], card["ticket_price"], card["seats_left"], card["can_buy"], card["can_join"],
            card["voyage_port"]["id"]) == (char(own, ALPHA).name, 25, 4, True, True, P_B)
    place(own, BETA, LAND)
    r = client.get(f"/characters/sea/owned/{sid}", params={"character_id": BETA})
    assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_SHIP_NOT_HERE)
    r = client.get(f"/characters/sea/owned/{own.ship_id}", params={"character_id": BETA})
    assert r.status_code == 404
    assert client.get(f"/characters/sea/owned/{sid}", params={"character_id": ALPHA}).status_code == 403


# ===================================================================================================================
# departure (P9 + the pass), D6, D7
# ===================================================================================================================

def test_departure_with_crew_npc_wage_tickets_and_sweep(own, stub_law_notify_send):
    before = money_total(own)
    sid = make_owned(own, code="brig")
    settings(own, sid, voyage=P_B, price=30, npc=1)
    tid = ticket(own, sid, GAMMA, USER_GAMMA)
    join(own, sid, BETA, USER_BETA)
    add_player(own, STRANGER, USER_STRANGER, OWN_DECK)                         # no right to sail
    for cid in (ALPHA, BETA, GAMMA):
        place(own, cid, OWN_DECK)
    when = depart_now(own, sid)
    s = ship(own, sid)
    assert (s.status, s.current_zone_id, s.leg_path, s.trip_no, s.npc_sailors, s.last_port_id, s.docked_port_id,
            s.departs_at, s.next_zone_at, s.voyage_port_id) == (
        sea_core.STATUS_SAILING, Z1, [Z1], 1, 0, P_A, None, None, None, P_B)
    assert [loc(own, c) for c in (ALPHA, BETA, GAMMA, STRANGER)] == [OWN_DECK, OWN_DECK, OWN_DECK, P_A]
    op_id, op_type = op_by_key(own, f"ship:s{sid}:wage:t1")
    assert op_type == core.OP_SEA_CREW_WAGE and gold(own, ALPHA) == 4980
    assert sum(int(r[4]) for r in postings(own, op_id) if (r[0], r[1]) == ("character", ALPHA)) == 20
    assert pass_row(own, tid).status == sea_core.PASS_ACTIVE and sea_escrow(own) == 30
    assert passes(own, sid, BETA)[0].status == sea_core.PASS_ACTIVE           # crew membership stays
    texts = [n["ws_data"]["event"] for n in events(stub_law_notify_send, sea_pass.EV_DEPARTED)]
    assert len(texts) == 3
    run_ship(own, when + timedelta(minutes=5), sid)                           # idle: no order, nothing moves
    assert ship(own, sid).current_zone_id == Z1 and ship(own, sid).autopilot is False
    escrows_ok(own)
    assert money_total(own) == before


def test_departure_order_refusals(alpha, own):
    sid = make_owned(own, code="brig")
    r = _ship_post(alpha, sid, "depart")                                      # owner in port, not on deck
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_CAPTAIN_OFF_DECK)
    place(own, ALPHA, OWN_DECK)
    r = _ship_post(alpha, sid, "depart")
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_NO_CREW.format(n=1, m=2))
    settings(own, sid, voyage=None, npc=1)
    set_gold(own, ALPHA, 19)                                                  # wage 20
    assert _ship_post(alpha, sid, "depart").status_code == 402
    set_gold(own, ALPHA, 5000)
    r = _ship_post(alpha, sid, "depart")
    assert r.status_code == 202 and r.json()["departs_requested"] is True
    assert _ship_post(alpha, sid, "depart").status_code == 202                # idempotent
    as_user(USER_BETA)
    r = _ship_post(alpha, sid, "depart", character=BETA)
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER)
    as_user(USER_ALPHA)
    sail(own, sid)
    r = _ship_post(alpha, sid, "depart")
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_DOCKED)
    set_ship(own, sid, status=oc.STATUS_SUNK)
    r = _ship_post(alpha, sid, "depart")
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_SUNK)


@pytest.mark.parametrize("change, event", [("owner_left", sop.EV_DEPART_REFUSED), ("no_money", sop.EV_WAGE_UNPAID),
                                           ("crew_left", sop.EV_DEPART_REFUSED)])
def test_departure_is_rechecked_by_the_pass(own, stub_law_notify_send, change, event):
    sid = make_owned(own, code="brig")
    join(own, sid, BETA, USER_BETA)
    settings(own, sid, voyage=None, npc=1 if change == "no_money" else 0)
    place(own, ALPHA, OWN_DECK)
    place(own, BETA, OWN_DECK)
    t = now()
    call(own, sop.request_departure, ALPHA, USER_ALPHA, sid, now=t)
    if change == "owner_left":
        place(own, ALPHA, P_A)
    elif change == "no_money":
        set_gold(own, ALPHA, 0)
    else:
        place(own, BETA, P_A)
    run_ship(own, t + timedelta(minutes=1), sid)
    s = ship(own, sid)
    assert (s.status, s.docked_port_id, s.departs_at, s.trip_no) == (sea_core.STATUS_DOCKED, P_A, None, 0)
    assert len(events(stub_law_notify_send, event)) == 1
    assert ops_of(own, core.OP_SEA_CREW_WAGE) == []


def test_storm_over_the_port_does_not_hold_an_own_ship_d6(own):
    sid = make_owned(own)
    add_storm(own, [Z1])
    place(own, ALPHA, OWN_DECK)
    depart_now(own, sid)
    assert ship(own, sid).status == sea_core.STATUS_SAILING


def test_missed_ticket_is_burnt_and_paid_to_the_owner_d7(own, stub_law_notify_send):
    before = money_total(own)
    sid = make_owned(own)
    settings(own, sid, voyage=P_B, price=40)
    tid = ticket(own, sid, BETA, USER_BETA)                                   # BETA stays in the port
    place(own, ALPHA, OWN_DECK)
    depart_now(own, sid)
    p = pass_row(own, tid)
    assert p.status == sea_core.PASS_BURNT and op(own, p.payout_op_id)[0] == core.OP_SEA_OWNER_PAYOUT
    assert [(r[0], r[2], r[3], r[4]) for r in postings(own, p.payout_op_id)] == [("sea_escrow", "character", ALPHA,
                                                                                    40)]
    assert gold(own, ALPHA) == 5040 and gold(own, BETA) == 960 and sea_escrow(own) == 0
    assert loc(own, BETA) == P_A and len(events(stub_law_notify_send, sea_pass.EV_BURNT)) == 1
    escrows_ok(own)
    assert money_total(own) == before


# ===================================================================================================================
# course, step, storm hull, docking
# ===================================================================================================================

def test_course_step_and_storm_hull(alpha, own):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    sail(own, sid, Z1)
    add_storm(own, [Z2])
    t = now()
    r = _ship_post(alpha, sid, "course", zone_id=Z2)
    assert r.status_code == 200, r.text
    s = ship(own, sid)
    assert (s.leg_path, s.leg_pos, s.next_port_id) == ([Z1, Z2], 0, None)
    assert timedelta(minutes=7) < s.next_zone_at - t <= timedelta(minutes=8, seconds=2)
    out = run_ship(own, s.next_zone_at + timedelta(minutes=1), sid)
    assert sea_pass.EV_STORM in out.events
    s = ship(own, sid)
    assert (s.status, s.current_zone_id, s.next_zone_at, s.hull) == (sea_core.STATUS_SAILING, Z2, None, 95)
    run_ship(own, t + timedelta(minutes=12), sid)                             # idle in the zone: no more damage
    assert ship(own, sid).hull == 95 and ship(own, sid).current_zone_id == Z2
    assert own.cas.ids == [ALPHA]                                             # the storm rocked the deck too
    bridge = _bridge(alpha, sid).json()
    assert sorted(n["zone_id"] for n in bridge["neighbours"]) == [Z1, Z3]
    assert {n["zone_id"]: n["storm"] for n in bridge["neighbours"]}[Z1] is False


def test_course_refusals_and_autopilot_cancel(alpha, own):
    sid = make_owned(own)
    r = _ship_post(alpha, sid, "course", zone_id=Z2)                          # docked
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_NOT_SAILING)
    sail(own, sid, Z1, autopilot=True, next_port_id=P_A)
    r = _ship_post(alpha, sid, "course", zone_id=Z2)                          # the owner is not on the deck
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_CAPTAIN_OFF_DECK)
    place(own, ALPHA, OWN_DECK)
    r = _ship_post(alpha, sid, "course", zone_id=Z3)
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_NOT_ADJACENT)
    assert _ship_post(alpha, sid, "course", zone_id=0).status_code == 422
    set_ship(own, sid, hold_until=now() + timedelta(minutes=5))
    r = _ship_post(alpha, sid, "course", zone_id=Z2)
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_HELD)
    set_ship(own, sid, hold_until=None)
    r = _ship_post(alpha, sid, "course", zone_id=Z2)
    assert r.status_code == 200 and r.json()["autopilot"] is False
    assert ship(own, sid).next_port_id is None


def test_dock_refused_for_a_wanted_captain_but_a_haven_accepts(alpha, own):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    sail(own, sid, Z3)
    set_wanted(own, ALPHA, 20, 100)                                           # region 20 → country 2 (port 200)
    ports = _bridge(alpha, sid).json()["ports_here"]
    assert ports == [{"id": P_B, "name": "Оазис", "refused": True, "haven": False}]
    r = _ship_post(alpha, sid, "dock", port_id=P_B)
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_PORT_REFUSES)
    r = _ship_post(alpha, sid, "dock", port_id=P_A)                           # not in this zone
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_PORT_NOT_HERE)
    exec_(own, "UPDATE Locations SET is_pirate_haven = 1 WHERE id = :p", p=P_B)
    assert _bridge(alpha, sid).json()["ports_here"][0]["refused"] is False
    assert _bridge(alpha, sid).json()["ports_here"][0]["haven"] is True
    r = _ship_post(alpha, sid, "dock", port_id=P_B)
    assert r.status_code == 202, r.text
    run_ship(own, now() + timedelta(seconds=30), sid)
    s = ship(own, sid)
    assert (s.status, s.docked_port_id, s.current_zone_id, s.autopilot) == (sea_core.STATUS_DOCKED, P_B, Z3, False)


def test_dock_refused_late_by_the_pass(own, stub_law_notify_send):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    sail(own, sid, Z3)
    t = now()
    call(own, sop.order_dock, ALPHA, USER_ALPHA, sid, P_B, now=t)
    set_wanted(own, ALPHA, 20, 100)                                           # wanted after the order
    run_ship(own, t + timedelta(minutes=1), sid)
    s = ship(own, sid)
    assert (s.status, s.current_zone_id, s.next_port_id, s.next_zone_at) == (sea_core.STATUS_SAILING, Z3, None, None)
    assert len(events(stub_law_notify_send, sop.EV_DOCK_REFUSED)) == 1


# ===================================================================================================================
# voyage end: payout / refund
# ===================================================================================================================

def _voyage_with_passenger(f, price=50):
    sid = make_owned(f)
    settings(f, sid, voyage=P_B, price=price)
    tid = ticket(f, sid, BETA, USER_BETA)
    place(f, ALPHA, OWN_DECK)
    place(f, BETA, OWN_DECK)
    depart_now(f, sid)
    assert loc(f, BETA) == OWN_DECK
    return sid, tid


def test_voyage_end_pays_the_owner_and_lands_the_passenger(own, stub_law_notify_send):
    before = money_total(own)
    sid, tid = _voyage_with_passenger(own)
    assert sea_escrow(own) == 50
    sail(own, sid, Z3)                                                        # sailed to the port zone of 200
    t = now()
    call(own, sop.order_dock, ALPHA, USER_ALPHA, sid, P_B, now=t)
    run_ship(own, t + timedelta(minutes=1), sid)
    s = ship(own, sid)
    assert (s.status, s.docked_port_id, s.voyage_port_id) == (sea_core.STATUS_DOCKED, P_B, None)
    p = pass_row(own, tid)
    assert p.status == sea_core.PASS_COMPLETED and op(own, p.payout_op_id)[0] == core.OP_SEA_OWNER_PAYOUT
    assert gold(own, ALPHA) == 5050 and sea_escrow(own) == 0
    assert loc(own, BETA) == P_B and loc(own, ALPHA) == OWN_DECK              # the owner stays aboard
    run_ship(own, t + timedelta(minutes=2), sid)                              # the next pass pays nothing twice
    assert gold(own, ALPHA) == 5050 and len(ops_of(own, core.OP_SEA_OWNER_PAYOUT)) == 1
    (paid,) = events(stub_law_notify_send, sop.EV_VOYAGE_PAID)
    assert paid["ws_data"]["paid"] == 50 and paid["ws_data"]["character_id"] == ALPHA
    escrows_ok(own)
    assert money_total(own) == before


def test_voyage_end_in_another_port_refunds_and_lands(own):
    before = money_total(own)
    sid, tid = _voyage_with_passenger(own)
    sail(own, sid, Z4)
    t = now()
    call(own, sop.order_dock, ALPHA, USER_ALPHA, sid, P_C, now=t)
    run_ship(own, t + timedelta(minutes=1), sid)
    p = pass_row(own, tid)
    assert p.status == sea_core.PASS_REFUNDED and op(own, p.refund_op_id)[0] == core.OP_SEA_OWNER_REFUND
    assert p.payout_op_id is None
    assert gold(own, BETA) == 1000 and gold(own, ALPHA) == 5000 and sea_escrow(own) == 0
    assert loc(own, BETA) == P_C and ship(own, sid).docked_port_id == P_C
    escrows_ok(own)
    assert money_total(own) == before


# ===================================================================================================================
# autopilot (owner off the deck / unconscious / idle D9)
# ===================================================================================================================

def test_autopilot_when_the_owner_leaves_the_deck(own, stub_law_notify_send):
    sid = make_owned(own)
    place(own, BETA, OWN_DECK)
    t = now()
    sail(own, sid, Z2, when=t)                                                # the owner is in the port, not aboard
    run_ship(own, t, sid)
    s = ship(own, sid)
    assert (s.autopilot, s.next_port_id, s.leg_path, s.leg_pos) == (True, P_A, [Z2, Z1], 0)   # tie → lower port id
    assert s.next_zone_at == t + timedelta(minutes=16)                        # 8 min × 2 (autopilot_slow_mult)
    notes = events(stub_law_notify_send, sop.EV_AUTOPILOT)
    assert {n["ws_data"]["character_id"] for n in notes} == {ALPHA, BETA}     # the deck + the owner ashore
    run_ship(own, t + timedelta(minutes=17), sid)
    assert ship(own, sid).current_zone_id == Z1 and ship(own, sid).status == sea_core.STATUS_SAILING
    run_ship(own, t + timedelta(minutes=33), sid)
    s = ship(own, sid)
    assert (s.status, s.docked_port_id, s.autopilot) == (sea_core.STATUS_DOCKED, P_A, False)
    assert loc(own, BETA) == OWN_DECK                                         # no ticket: stays on the deck


def test_autopilot_when_the_owner_is_unconscious_on_deck(own):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    exec_(own, "UPDATE characters SET unconscious_until = :u WHERE id = :c", u=now() + timedelta(hours=1), c=ALPHA)
    sail(own, sid, Z2)
    run_ship(own, now(), sid)
    assert ship(own, sid).autopilot is True


def test_idle_captain_hands_over_to_the_crew_d9(own, stub_law_notify_send):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    t = now()
    sail(own, sid, Z2, when=t - timedelta(minutes=59))
    run_ship(own, t, sid)
    assert ship(own, sid).autopilot is False                                  # 59 min < 60
    sail(own, sid, Z2, when=t - timedelta(minutes=60))
    run_ship(own, t, sid)
    s = ship(own, sid)
    assert s.autopilot is True and s.next_port_id == P_A
    (n,) = events(stub_law_notify_send, sop.EV_AUTOPILOT)
    assert "молчит" in n["message"]


def test_autopilot_avoids_ports_that_refuse_the_captain(own):
    sid = make_owned(own)
    set_wanted(own, ALPHA, 10, 100)                                           # country 1: ports 103 and 110 refuse
    sail(own, sid, Z2)
    run_ship(own, now(), sid)
    s = ship(own, sid)
    assert (s.autopilot, s.next_port_id, s.leg_path) == (True, P_B, [Z2, Z3])


# ===================================================================================================================
# cargo (FEAT-215 world): take / release / unload with freight to the owner / strand
# ===================================================================================================================

def _cargo_ship(f, code="sloop"):
    sid = make_owned(f, code=code)
    settings(f, sid, voyage=P_B, price=0)
    place(f, ALPHA, OWN_DECK)
    return sid


def test_cargo_take_sail_and_unload_with_freight_to_the_owner(client, own_sc):
    f = own_sc
    before = money_total(f)
    cid = _waiting(f)
    sid = _cargo_ship(f)
    as_user(USER_ALPHA)
    bridge = _bridge(client, sid).json()
    assert [c["caravan_id"] for c in bridge["cargo_waiting"]] == [cid]
    r = client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": ALPHA})
    assert r.status_code == 200, r.text
    assert r.json()["cargo_aboard"] == 1
    c = _row(f, cid)
    assert (c.sea_stage, c.sea_ship_id, c.current_location_id) == ("aboard", sid, OWN_DECK)
    run_ship(f, now(), sid)                                                   # docked pass: the cargo stays aboard
    assert _row(f, cid).sea_stage == "aboard"

    depart_now(f, sid)
    assert _row(f, cid).sea_stage == "aboard" and ship(f, sid).status == sea_core.STATUS_SAILING
    sail(f, sid, Z3)
    t = now()
    call(f, sop.order_dock, ALPHA, USER_ALPHA, sid, P_B, now=t)
    owner_before = gold(f, ALPHA)
    run_ship(f, t + timedelta(minutes=1), sid)
    c = _row(f, cid)
    assert (c.sea_stage, c.current_location_id) == ("landed", P_B)
    assert c.freight > 0 and c.freight_paid == c.freight
    assert op(f, c.freight_op_id)[0] == core.OP_CARAVAN_FREIGHT
    assert [(r[0], r[2], r[3], r[4]) for r in postings(f, c.freight_op_id)] == [
        ("caravan_escrow", "character", ALPHA, c.freight)]                    # the whole freight, no tax leg
    assert gold(f, ALPHA) == owner_before + c.freight
    _check(f)
    escrows_ok(f)
    when = now() + timedelta(hours=1)
    for i in range(3):
        _cpass(f, when + timedelta(minutes=30 * i))
    assert _row(f, cid).status == "delivered" and caravan_crud.escrow_balance(f()) == 0
    assert money_total(f) == before


def test_cargo_take_refusals_and_release(client, own_sc):
    f = own_sc
    cid = _waiting(f)
    sid = make_owned(f)
    as_user(USER_ALPHA)
    r = client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NO_VOYAGE)
    settings(f, sid, voyage=P_C)
    r = client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (409, sea_cargo.MSG_CARGO_WRONG_PORT)
    settings(f, sid, voyage=P_B)
    r = client.post(f"/characters/sea/ships/{sid}/cargo/99999", json={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (404, sea_cargo.MSG_CARGO_NOT_WAITING)
    set_ship(f, sid, cargo_capacity=0)
    r = client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (409, sea_cargo.MSG_HOLD_FULL)
    set_ship(f, sid, cargo_capacity=1)
    as_user(USER_BETA)
    r = client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": BETA})
    assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER)
    as_user(USER_ALPHA)
    assert client.post(f"/characters/sea/ships/{sid}/cargo/{cid}", json={"character_id": ALPHA}).status_code == 200
    r = client.delete(f"/characters/sea/ships/{sid}/cargo/99999", params={"character_id": ALPHA})
    assert (r.status_code, r.json()["detail"]) == (404, sea_cargo.MSG_CARGO_NOT_ABOARD)
    r = client.delete(f"/characters/sea/ships/{sid}/cargo/{cid}", params={"character_id": ALPHA})
    assert r.status_code == 200 and r.json()["cargo_aboard"] == 0
    c = _row(f, cid)
    assert (c.sea_stage, c.sea_ship_id, c.current_location_id, c.sea_boarded_at) == ("waiting", None, P_A, None)
    assert c.sea_waiting_since is not None
    _check(f)


def test_cargo_stranded_when_the_voyage_ends_elsewhere(own_sc):
    f = own_sc
    before = money_total(f)
    cid = _waiting(f)
    sid = _cargo_ship(f)
    call(f, sop.take_cargo, ALPHA, USER_ALPHA, sid, cid)
    depart_now(f, sid)
    sail(f, sid, Z4)
    t = now()
    call(f, sop.order_dock, ALPHA, USER_ALPHA, sid, P_C, now=t)
    run_ship(f, t + timedelta(minutes=1), sid)
    c = _row(f, cid)
    assert (c.sea_stage, c.current_location_id, c.freight_paid) == ("stranded", P_C, 0)
    owner = gold(f, ALPHA)
    _cpass(f, now() + timedelta(minutes=10))
    assert _row(f, cid).status == "cancelled" and gold(f, ALPHA) == owner     # no freight for a stranded load
    _check(f)
    escrows_ok(f)
    assert money_total(f) == before


# ===================================================================================================================
# hull: pending damage, sinking, restore
# ===================================================================================================================

def test_pending_hull_of_final_attacks_is_applied_once(own):
    sid = make_owned(own)
    place(own, ALPHA, OWN_DECK)
    sail(own, sid, Z2)
    add_raid(own, sid, "k1", sea_core.RAID_LOST, group_no=1)
    add_raid(own, sid, "k1", sea_core.RAID_WON, group_no=2)                   # monster: 10 % × 1/2 → 5
    add_raid(own, sid, "k2", sea_core.RAID_LOST, kind=oc.RAID_KIND_PIRATE)    # NPC pirates plunder: 15 %
    add_raid(own, sid, "k3", "fighting")                                      # not final: waits
    out = run_ship(own, now(), sid)
    assert sop.EV_HULL in out.events and ship(own, sid).hull == 80
    run_ship(own, now(), sid)
    assert ship(own, sid).hull == 80
    applied = dict(rows(own, "SELECT attack_key, MIN(hull_applied_at IS NOT NULL) FROM sea_raids GROUP BY attack_key"))
    assert {k: bool(v) for k, v in applied.items()} == {"k1": True, "k2": True, "k3": False}


def test_pending_hull_on_a_docked_line_ship_is_claimed_without_damage(own):
    add_raid(own, own.ship_id, "x1", sea_core.RAID_LOST)
    run_ship(own, now())
    s = ship(own)
    assert (s.status, s.hull) == (sea_core.STATUS_DOCKED, 300)
    assert q(own, "SELECT hull_applied_at FROM sea_raids WHERE attack_key = 'x1'") is not None


def test_pending_hull_sinks_an_own_ship(own, stub_law_notify_send):
    sid = make_owned(own, hull=10)
    place(own, ALPHA, OWN_DECK)
    sail(own, sid, Z2)
    add_raid(own, sid, "p1", sea_core.RAID_LOST, kind=oc.RAID_KIND_PIRATE)
    when = now()
    run_ship(own, when, sid)
    s = ship(own, sid)
    assert (s.status, s.hull, s.sink_count, s.restore_ready_at) == (oc.STATUS_SUNK, 0, 1, None)
    assert loc(own, ALPHA) == P_A and char(own, ALPHA).unconscious_until == when + timedelta(minutes=60)
    (n,) = events(stub_law_notify_send, sop.EV_SUNK)
    assert n["ws_data"]["location_id"] == P_A


def test_sinking_with_tickets_crew_and_cargo(own_sc, stub_law_notify_send):
    f = own_sc
    before = money_total(f)
    cid = _waiting(f)
    sid = _cargo_ship(f, code="brig")
    settings(f, sid, voyage=P_B, price=30)
    tid = ticket(f, sid, GAMMA, USER_GAMMA)
    crew_id = join(f, sid, BETA, USER_BETA)
    call(f, sop.take_cargo, ALPHA, USER_ALPHA, sid, cid)
    for c in (BETA, GAMMA):
        place(f, c, OWN_DECK)
    depart_now(f, sid)
    assert gold(f, GAMMA) == 970 and sea_escrow(f) == 30
    set_ship(f, sid, hull=1)
    add_storm(f, [Z2])
    t = now()
    call(f, sop.set_course, ALPHA, USER_ALPHA, sid, Z2, now=t)
    when = t + timedelta(minutes=11)
    out = run_ship(f, when, sid)
    assert sop.EV_SUNK in out.events
    s = ship(f, sid)
    assert (s.status, s.hull, s.sink_count, s.restore_ready_at, s.voyage_port_id, s.current_zone_id,
            s.docked_port_id, s.leg_path) == (oc.STATUS_SUNK, 0, 1, None, None, None, None, None)
    for c in (ALPHA, BETA, GAMMA):                                            # nearest port by sea from 502 → 103
        assert loc(f, c) == P_A
        assert char(f, c).unconscious_until == when + timedelta(minutes=60)
    p = pass_row(f, tid)
    assert p.status == sea_core.PASS_REFUNDED and op(f, p.refund_op_id)[0] == core.OP_SEA_OWNER_REFUND
    assert gold(f, GAMMA) == 1000 and sea_escrow(f) == 0
    assert pass_row(f, crew_id).status == sea_core.PASS_COMPLETED
    c = _row(f, cid)
    assert (c.sea_stage, c.current_location_id) == (oc.CARAVAN_SEA_STAGE_SUNK, P_A)
    assert Decimal(str(c.sunk_units)) == Decimal(str(c.units)) and c.freight_paid == 0
    assert int(q(f, "SELECT COUNT(*) FROM econ_caravan_sea_losses WHERE attack_key = :k",
                 k=sea_cargo.sink_key(sid, 1))) == 1
    sunk = events(stub_law_notify_send, sop.EV_SUNK)
    assert {n["ws_data"]["character_id"] for n in sunk} == {ALPHA, BETA, GAMMA}
    _check(f)
    escrows_ok(f)
    _cpass(f, when + timedelta(minutes=5))                                    # delivered with 0 units
    assert _row(f, cid).status == "delivered" and caravan_crud.escrow_balance(f()) == 0
    _check(f)
    run_ship(f, when + timedelta(hours=30), sid)                              # an own wreck waits for the owner
    assert ship(f, sid).status == oc.STATUS_SUNK
    assert money_total(f) == before


def test_sunk_own_ship_refuses_orders(alpha, own):
    sid = make_owned(own, status=oc.STATUS_SUNK, docked_port_id=None, hull=0)
    place(own, ALPHA, OWN_DECK)
    r = _ship_post(alpha, sid, "course", zone_id=Z2)
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_SUNK)
    r = _ship_post(alpha, sid, "dock", port_id=P_A)
    assert (r.status_code, r.json()["detail"]) == (409, sop.MSG_SUNK)
    r = _settings(alpha, sid)
    assert (r.status_code, r.json()["detail"]) == (409, sea_owned.MSG_NOT_DOCKED)


# ===================================================================================================================
# line ships: sinking + free restore; unchanged schedule; no sea_escrow
# ===================================================================================================================

def test_line_ship_sinks_and_comes_back_free_at_its_first_stop(own):
    before = money_total(own)
    pid = buy(own, ALPHA)
    place(own, ALPHA, DECK)
    _out, t = depart(own)
    assert ship(own).status == sea_core.STATUS_SAILING
    set_ship(own, hull=1)
    add_storm(own, [Z2])
    when = ship(own).next_zone_at + timedelta(minutes=1)
    run_ship(own, when)
    s = ship(own)
    assert (s.status, s.hull, s.sink_count) == (oc.STATUS_SUNK, 0, 1)
    assert s.restore_ready_at == when + timedelta(hours=24)
    assert loc(own, ALPHA) == P_A and char(own, ALPHA).unconscious_until == when + timedelta(minutes=60)
    p = passes(own, character_id=ALPHA)[0]
    assert p.id == pid and p.status == sea_core.PASS_REFUNDED and op(own, p.refund_op_id)[0] == core.OP_SEA_REFUND
    assert gold(own, ALPHA) == 5000 and sea_escrow(own) == 0
    out = run_ship(own, when + timedelta(hours=24, minutes=1))
    assert sop.EV_SHIP_RESTORED in out.events
    s = ship(own)
    assert (s.status, s.docked_port_id, s.stop_index, s.hull, s.sunk_at, s.restore_ready_at) == (
        sea_core.STATUS_DOCKED, P_A, 0, 300, None, None)
    assert s.departs_at is not None and s.departs_at > when + timedelta(hours=24)
    escrows_ok(own)
    assert money_total(own) == before


def test_line_ship_schedule_unchanged_and_repaired_at_docking(own):
    pid = buy(own, ALPHA)
    assert sea_escrow(own) == 0                                               # line fares never touch sea_escrow
    place(own, ALPHA, DECK)
    set_ship(own, hull=50)
    _out, t = depart(own)
    s = ship(own)
    assert (s.status, s.trip_no, s.leg_path, s.kind, s.hull) == (sea_core.STATUS_SAILING, 1, [Z1, Z2, Z3], "line",
                                                                  50)
    run_ship(own, t + timedelta(minutes=31))
    s = ship(own)
    assert (s.status, s.docked_port_id, s.stop_index, s.hull, s.autopilot) == (sea_core.STATUS_DOCKED, P_B, 1, 300,
                                                                               False)
    p = pass_row(own, pid)
    assert p.refund_op_id is None and p.payout_op_id is None and op(own, p.fare_op_id)[0] == core.OP_SEA_FARE
    assert ops_of(own, core.OP_SEA_OWNER_PAYOUT) == [] and sea_escrow(own) == 0
    escrows_ok(own)


# ===================================================================================================================
# security sweep
# ===================================================================================================================

def _endpoints(sid, character=ALPHA):
    body = {"character_id": character}
    return [
        ("GET", f"/characters/sea/shipyard/{OWNER_NPC}", None, {"character_id": character}),
        ("POST", f"/characters/sea/shipyard/{OWNER_NPC}/repair", {**body, "ship_id": sid}, None),
        ("POST", f"/characters/sea/shipyard/{OWNER_NPC}/restore", {**body, "ship_id": sid}, None),
        ("GET", "/characters/sea/ships/mine", None, {"character_id": character}),
        ("GET", f"/characters/sea/ships/{sid}/bridge", None, {"character_id": character}),
        ("PUT", f"/characters/sea/ships/{sid}/settings", {**body, "ticket_price": 0, "npc_sailors": 0}, None),
        ("POST", f"/characters/sea/ships/{sid}/crew/{BETA}/dismiss", body, None),
        ("POST", f"/characters/sea/ships/{sid}/depart", body, None),
        ("POST", f"/characters/sea/ships/{sid}/course", {**body, "zone_id": Z2}, None),
        ("POST", f"/characters/sea/ships/{sid}/dock", {**body, "port_id": P_B}, None),
        ("POST", f"/characters/sea/ships/{sid}/cargo/1", body, None),
        ("DELETE", f"/characters/sea/ships/{sid}/cargo/1", None, {"character_id": character}),
        ("GET", f"/characters/sea/owned/{sid}", None, {"character_id": character}),
        ("POST", f"/characters/sea/owned/{sid}/ticket", body, None),
        ("POST", f"/characters/sea/owned/{sid}/crew/join", body, None),
        ("POST", f"/characters/sea/owned/{sid}/crew/leave", body, None),
    ]


def test_every_endpoint_needs_a_token_and_the_characters_owner(client, own):
    sid = make_owned(own)
    for method, url, body, params in _endpoints(sid):
        assert client.request(method, url, json=body, params=params).status_code == 401, url
    as_user(USER_BETA)                                                        # BETA's user acting as ALPHA
    for method, url, body, params in _endpoints(sid):
        r = client.request(method, url, json=body, params=params)
        assert (r.status_code, r.json()["detail"]) == (403, sea_crud.MSG_NOT_OWNER), url
    assert ship(own, sid).status == sea_core.STATUS_DOCKED and gold(own, ALPHA) == 5000


def test_someone_elses_ship_is_403_for_owner_endpoints(client, own):
    sid = make_owned(own)
    as_user(USER_BETA)
    checked = 0
    for method, url, body, params in _endpoints(sid, character=BETA):
        if f"/sea/ships/{sid}/" not in url:
            continue
        r = client.request(method, url, json=body, params=params)
        assert (r.status_code, r.json()["detail"]) == (403, sea_owned.MSG_NOT_SHIP_OWNER), url
        checked += 1
    assert checked == 8                       # bridge, settings, dismiss, depart, course, dock, cargo POST / DELETE
    assert ship(own, sid).departs_at is None and ship(own, sid).voyage_port_id is None


@pytest.mark.parametrize("ship_id, status", [(0, 422), (99999, 404), ("abc", 422)])
def test_invalid_ship_ids(alpha, own, ship_id, status):
    for method, url, body, params in _endpoints(ship_id):
        if "/shipyard/" in url or url.endswith("/mine"):
            continue
        r = alpha.request(method, url, json=body, params=params)
        assert r.status_code == status, (url, r.text)


def test_line_ship_ids_are_not_own_ships(alpha, own):
    for method, url, body, params in _endpoints(own.ship_id):
        if "/shipyard/" in url or url.endswith("/mine"):
            continue
        r = alpha.request(method, url, json=body, params=params)
        assert (r.status_code, r.json()["detail"]) == (404, sea_owned.MSG_OWNED_NOT_FOUND), url
    assert ship(own).kind == oc.KIND_LINE and ship(own).owner_character_id is None
