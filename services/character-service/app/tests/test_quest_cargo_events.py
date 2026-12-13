"""FEAT-219 task #5 — ``deliver_cargo`` quest event for the captain of an own ship (features/FEAT-219 §3.4).

The captain unloading caravan cargo at its landing port (``sea_cargo.charge_freight`` owner branch) gets one
``deliver_cargo`` event after the pass commits, key ``cargo:{caravan id}:{created_at stamp}``; a stranded load emits
nothing. No HTTP: ``location_arrivals`` (conftest) records what would have been posted.
"""

from datetime import timedelta

from sqlalchemy import text as sa_text

import location_events
import sea_cargo
from tests.sea_storm_world import add_player, add_storm, set_params, storm, ws_events  # noqa: F401
from tests.sea_world import (  # noqa: F401  (fixtures)
    ALPHA, BETA, CAPTAIN, DECK, DECK2, DECK_FREE, GAMMA, LAND, P_A, P_B, P_C, SEA_EIDO, SEA_INNER, USER_ALPHA,
    USER_BETA, USER_GAMMA, Z1, Z2, Z3, Z4, api, as_user, buy, client, depart, exec_, gold, law_world, loc, money_total,
    now, op, passes, place, postings, q, rep_world, rows, run_ship, sea, set_gold, set_ship, ship,
)
from tests.test_econ_tick_events import calendar  # noqa: F401  (autouse: no calendar HTTP)
from tests.test_sea_caravans import _check, _cpass, _row, _waiting, sc  # noqa: F401
from tests.test_sea_owned_flows import _cargo_ship, own_sc, sail, depart_now, call, sop  # noqa: F401


def _quest_events(sent, event_type):
    return [e for batch in sent for e in batch if e["event_type"] == event_type]


def _port_region(f, port):
    db = f()
    try:
        return db.execute(sa_text("SELECT region_id FROM Locations WHERE id = :l"), {"l": int(port)}).scalar()
    finally:
        db.close()


# ---------------------------------------------------------------------------------------------------------------------
# deliver_cargo (own ship)
# ---------------------------------------------------------------------------------------------------------------------

def test_own_ship_unload_emits_deliver_cargo_for_the_captain(own_sc, location_arrivals):
    f = own_sc
    cid = _waiting(f)
    sid = _cargo_ship(f)
    call(f, sop.take_cargo, ALPHA, USER_ALPHA, sid, cid)
    depart_now(f, sid)
    sail(f, sid, Z3)
    t = now()
    call(f, sop.order_dock, ALPHA, USER_ALPHA, sid, P_B, now=t)
    assert _quest_events(location_arrivals, "deliver_cargo") == []
    run_ship(f, t + timedelta(minutes=1), sid)
    c = _row(f, cid)
    assert c.sea_stage == "landed" and c.freight_paid == c.freight
    [event] = _quest_events(location_arrivals, sea_cargo.QUEST_EVENT_CARGO)
    region = _port_region(f, P_B)
    assert event == {"character_id": ALPHA, "event_type": "deliver_cargo", "target_id": None, "increment": 1,
                     "meta": {"to_region_id": region, "port_location_id": P_B},
                     "source_key": f"cargo:{cid}:{location_events.stamp(c.created_at)}"}


def test_stranded_own_cargo_emits_nothing(own_sc, location_arrivals):
    f = own_sc
    cid = _waiting(f)
    sid = _cargo_ship(f)
    call(f, sop.take_cargo, ALPHA, USER_ALPHA, sid, cid)
    depart_now(f, sid)
    sail(f, sid, Z4)
    t = now()
    call(f, sop.order_dock, ALPHA, USER_ALPHA, sid, P_C, now=t)
    run_ship(f, t + timedelta(minutes=1), sid)
    assert _row(f, cid).sea_stage == "stranded"
    assert _quest_events(location_arrivals, "deliver_cargo") == []


# ---------------------------------------------------------------------------------------------------------------------
# task #10 (QA)
# ---------------------------------------------------------------------------------------------------------------------

from tests.test_sea_caravans import _set_row  # noqa: E402
from tests.sea_world import depart  # noqa: E402,F401


def test_line_ship_unload_emits_no_deliver_cargo(sc, location_arrivals):
    """A caravan carried by a line (non-player) ship: freight to the treasury, no captain, no quest event."""
    cid = _waiting(sc)
    _out, t = depart(sc)
    run_ship(sc, t + timedelta(minutes=30))
    c = _row(sc, cid)
    assert c.sea_stage == "landed" and c.freight_paid == c.freight
    assert _quest_events(location_arrivals, sea_cargo.QUEST_EVENT_CARGO) == []


def test_zero_freight_own_ship_still_emits_deliver_cargo(own_sc, location_arrivals):
    f = own_sc
    cid = _waiting(f)
    sid = _cargo_ship(f)
    call(f, sop.take_cargo, ALPHA, USER_ALPHA, sid, cid)
    _set_row(f, cid, freight=0)
    depart_now(f, sid)
    sail(f, sid, Z3)
    t = now()
    call(f, sop.order_dock, ALPHA, USER_ALPHA, sid, P_B, now=t)
    run_ship(f, t + timedelta(minutes=1), sid)
    c = _row(f, cid)
    assert c.sea_stage == "landed" and (c.freight_paid or 0) == 0
    [event] = _quest_events(location_arrivals, sea_cargo.QUEST_EVENT_CARGO)
    assert event["character_id"] == ALPHA
    assert event["source_key"] == f"cargo:{cid}:{location_events.stamp(c.created_at)}"
    # nothing more on later passes (the caravan is landed)
    run_ship(f, t + timedelta(minutes=30), sid)
    assert len(_quest_events(location_arrivals, sea_cargo.QUEST_EVENT_CARGO)) == 1
