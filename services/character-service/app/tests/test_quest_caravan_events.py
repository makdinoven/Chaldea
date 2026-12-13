"""FEAT-219 task #5 — character-service quest emitters (features/FEAT-219 §3.4).

* ``location_events.note_quest_event``: queued events ride the same after-commit batch as ``visit_location``
  arrivals; a rollback drops them; ``stamp`` formats row timestamps for per-event source keys.
* ``escort_caravan`` from ``caravan_escort_crud.reward_one`` — normal and smuggling runs, once per claimed row,
  key ``escort:{row id}:{joined_at stamp}``.
* ``deliver_cargo`` (own ship) — ``test_quest_cargo_events.py`` (the sea world has its own fixture set).

No HTTP: ``location_arrivals`` (conftest) records what would have been posted.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import caravan_escort_crud as escorts
import econ_sim
import location_events
from tests.test_admin_move_character import LOC_TO, character, cleanup_mocks, db_session  # noqa: F401
from tests.test_caravan_escorts import (  # noqa: F401  (fixtures)
    _hire_ok, _rows, _scalar, _walk, api, calendar, esc, factory, rw, world,
)
from tests.test_caravan_raids import MATE, RAIDER
from tests.test_caravan_smugglers import FENCE, _hire_url, smug  # noqa: F401
from tests.test_econ_tick_caravans import _exec
from tests.test_physical_caravans import START


def _quest_events(sent, event_type):
    return [e for batch in sent for e in batch if e["event_type"] == event_type]


# ---------------------------------------------------------------------------------------------------------------------
# location_events plumbing
# ---------------------------------------------------------------------------------------------------------------------

def test_stamp_formats():
    assert location_events.stamp(datetime(2026, 12, 13, 9, 5, 7)) == "20261213090507"
    assert location_events.stamp("2026-12-13 09:05:07.123456") == "20261213090507"
    assert location_events.stamp(None) == "0"


def test_queued_event_rides_the_arrival_batch_after_commit(db_session, character, location_arrivals):
    character.current_location_id = LOC_TO
    location_events.note_quest_event(db_session, {
        "character_id": character.id, "event_type": "escort_caravan", "meta": {"contraband": False},
        "source_key": "escort:1:20261213000000"})
    assert location_arrivals == []                                        # nothing before the commit
    db_session.commit()
    assert location_arrivals == [[
        {"character_id": character.id, "event_type": "visit_location", "target_id": LOC_TO, "increment": 1},
        {"character_id": character.id, "event_type": "escort_caravan", "target_id": None, "increment": 1,
         "meta": {"contraband": False}, "source_key": "escort:1:20261213000000"}]]
    db_session.commit()
    assert len(location_arrivals) == 1                                    # sent once


def test_rollback_drops_queued_events(db_session, character, location_arrivals):
    location_events.note_quest_event(db_session, {"character_id": character.id, "event_type": "deliver_cargo"})
    db_session.rollback()
    db_session.commit()
    assert location_arrivals == []


def test_invalid_event_is_ignored_and_long_key_trimmed(db_session, character, location_arrivals):
    location_events.note_quest_event(db_session, {"character_id": None, "event_type": "deliver_cargo"})
    location_events.note_quest_event(db_session, {"character_id": character.id, "event_type": ""})
    location_events.note_quest_event(db_session, {"character_id": character.id, "event_type": "deliver_cargo",
                                                  "source_key": "k" * 300})
    db_session.commit()
    [batch] = location_arrivals
    assert len(batch) == 1 and len(batch[0]["source_key"]) == location_events.SOURCE_KEY_MAX_LENGTH


# ---------------------------------------------------------------------------------------------------------------------
# escort_caravan
# ---------------------------------------------------------------------------------------------------------------------

def _escort_keys(rw):
    return {int(r[0]): escorts.escort_quest_key(int(r[1]), r[2])
            for r in _rows(rw, "SELECT character_id, id, joined_at FROM econ_caravan_escorts")}


def test_delivered_escorts_emit_escort_caravan_once(esc, rw, location_arrivals):
    _hire_ok(esc, rw, RAIDER, MATE)
    _walk(rw, 4)                                                          # arrived + delivered + rewarded
    keys = _escort_keys(rw)
    events = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert sorted((e["character_id"], e["source_key"]) for e in events) == sorted(keys.items())
    for e in events:
        assert e["target_id"] is None and e["increment"] == 1
        assert e["meta"] == {"from_region_id": 1, "to_region_id": 2, "contraband": False,
                             "group_ref": _caravan_ref(rw)}
        assert e["source_key"].startswith("escort:") and not e["source_key"].endswith(":0")
    _exec(rw, "UPDATE econ_caravan_escorts SET rewards_done = 0")        # a re-run re-sends the SAME keys
    assert escorts.escort_rewards(rw, START + timedelta(hours=3), econ_sim.SimParams()) == 2
    again = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)[len(events):]
    assert sorted(e["source_key"] for e in again) == sorted(keys.values())
    assert escorts.escort_rewards(rw, START + timedelta(hours=3), econ_sim.SimParams()) == 0
    assert len(_quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)) == len(events) + 2


def test_smuggling_escort_counts_too(smug, rw, location_arrivals):
    from tests.test_caravan_escorts import _as_user
    from tests.test_caravan_raids import USER
    _as_user(USER)
    assert smug.post(_hire_url(rw.cid), json={"character_id": RAIDER, "npc_id": FENCE}).status_code == 201
    _exec(rw, "UPDATE econ_caravan_escorts SET status = 'delivered' WHERE character_id = :c", c=RAIDER)
    escort_id = _scalar(rw, "SELECT id FROM econ_caravan_escorts WHERE character_id = :c", c=RAIDER)
    db = rw()
    try:
        params = SimpleNamespace(caravan_escort_defense_fame=0)
        assert escorts.reward_one(db, escort_id, datetime.utcnow(), params) is True
        assert escorts.reward_one(db, escort_id, datetime.utcnow(), params) is False   # claimed once
    finally:
        db.close()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["character_id"] == RAIDER
    assert event["meta"]["contraband"] is True
    assert event["source_key"] == _escort_keys(rw)[RAIDER]


# ---------------------------------------------------------------------------------------------------------------------
# task #10 (QA)
# ---------------------------------------------------------------------------------------------------------------------

import re  # noqa: E402

import pytest  # noqa: E402

import econ_ledger  # noqa: E402
import reputation_crud  # noqa: E402
import sea_cargo  # noqa: E402

STAMP_RE = r"\d{14}"


def test_key_formats():
    t = datetime(2026, 12, 13, 9, 5, 7, 999)
    assert escorts.escort_quest_key(5, t) == "escort:5:20261213090507"
    assert sea_cargo.cargo_quest_key(9, t) == "cargo:9:20261213090507"
    assert escorts.escort_quest_key("5", "2026-12-13T09:05:07") == "escort:5:20261213090507"
    assert re.fullmatch(rf"escort:\d+:{STAMP_RE}", escorts.escort_quest_key(1, datetime.utcnow()))
    # a different row with the same id but another timestamp → another key (no AUTO_INCREMENT-only keys)
    assert escorts.escort_quest_key(5, t) != escorts.escort_quest_key(5, t + timedelta(seconds=1))


def test_stamp_trims_to_14_digits_and_ignores_junk():
    assert location_events.stamp("2026-12-13 09:05:07.123456+00:00") == "20261213090507"
    assert location_events.stamp("'; DROP TABLE x; --") == "0"
    assert location_events.stamp("") == "0"


def test_note_quest_event_normalises_and_copies(db_session, character, location_arrivals):
    meta = {"contraband": False}
    location_events.note_quest_event(db_session, {
        "character_id": str(character.id), "event_type": "escort_caravan", "target_id": "7", "increment": -5,
        "meta": meta, "source_key": "escort:1:1"})
    location_events.note_quest_event(db_session, {"character_id": "abc", "event_type": "escort_caravan"})
    location_events.note_quest_event(db_session, {"character_id": True, "event_type": "escort_caravan"})
    meta["contraband"] = True                                                # mutation after queuing
    db_session.commit()
    events = _quest_events(location_arrivals, "escort_caravan")
    assert events == [{"character_id": character.id, "event_type": "escort_caravan", "target_id": 7,
                       "increment": 1, "meta": {"contraband": False}, "source_key": "escort:1:1"}]


def test_injection_like_values_travel_verbatim(db_session, character, location_arrivals):
    """Security: the emitter never interprets meta / keys; locations-service validates and parameterises."""
    evil = "1' OR '1'='1; DROP TABLE quests --<script>"
    location_events.note_quest_event(db_session, {
        "character_id": character.id, "event_type": "deliver_cargo", "meta": {"x": evil}, "source_key": evil})
    db_session.commit()
    [event] = _quest_events(location_arrivals, "deliver_cargo")
    assert event["meta"] == {"x": evil} and event["source_key"] == evil


def test_note_quest_event_never_raises(db_session, location_arrivals):
    location_events.note_quest_event(db_session, {"character_id": 1, "event_type": "x", "meta": object()})
    location_events.note_quest_event(db_session, None)  # type: ignore[arg-type]
    db_session.commit()
    assert location_arrivals == []


def test_events_without_arrivals_are_sent_alone_and_chunked(db_session, character, monkeypatch, location_arrivals):
    posted = []
    monkeypatch.setattr(location_events, "MAX_EVENTS_PER_BATCH", 2)
    for i in range(5):
        location_events.note_quest_event(db_session, {"character_id": character.id, "event_type": "deliver_cargo",
                                                      "source_key": f"cargo:{i}:0"})
    db_session.commit()
    [batch] = location_arrivals                                              # one hand-off per commit
    assert [e["source_key"] for e in batch] == [f"cargo:{i}:0" for i in range(5)]

    class _Resp:
        status_code = 200

    monkeypatch.setattr(location_events.httpx, "post", lambda url, **kw: posted.append(kw) or _Resp())
    location_events._post_batch(batch)
    assert [len(kw["json"]["events"]) for kw in posted] == [2, 2, 1]
    assert all("X-Internal-Token" in kw["headers"] for kw in posted)


# ---- charge_freight (unit) ------------------------------------------------------------------------------------------

def _caravan(**kw):
    base = dict(id=41, freight=0, freight_paid=0, sea_alight_port_id=300, to_region_id=2,
                created_at=datetime(2026, 12, 1, 8, 0, 0), sea_board_port_id=200)
    base.update(kw)
    return SimpleNamespace(**base)


def test_charge_freight_zero_freight_owner_queues_event(db_session, character, monkeypatch, location_arrivals):
    monkeypatch.setattr(econ_ledger, "resolve_location", lambda db, loc: (5, 1) if loc == 300 else (None, None))
    assert sea_cargo.charge_freight(db_session, _caravan(), 1, datetime.utcnow(), owner_id=character.id) is None
    db_session.commit()
    [event] = _quest_events(location_arrivals, "deliver_cargo")
    assert event == {"character_id": character.id, "event_type": "deliver_cargo", "target_id": None,
                     "increment": 1, "meta": {"to_region_id": 5, "port_location_id": 300},
                     "source_key": "cargo:41:20261201080000"}


def test_charge_freight_port_without_region_falls_back_to_destination(db_session, character, monkeypatch,
                                                                     location_arrivals):
    monkeypatch.setattr(econ_ledger, "resolve_location", lambda db, loc: (None, None))
    sea_cargo.charge_freight(db_session, _caravan(to_region_id=8), 1, datetime.utcnow(), owner_id=character.id)
    db_session.commit()
    [event] = _quest_events(location_arrivals, "deliver_cargo")
    assert event["meta"] == {"to_region_id": 8, "port_location_id": 300}


@pytest.mark.parametrize("owner,freight,paid", [(None, 0, 0), (0, 0, 0), ("owner", 50, 50)])
def test_charge_freight_no_event(db_session, character, monkeypatch, location_arrivals, owner, freight, paid):
    """Line ship (no owner) or an already-charged freight (replayed unload) → nothing queued."""
    monkeypatch.setattr(econ_ledger, "resolve_location", lambda db, loc: (5, 1))
    owner_id = character.id if owner == "owner" else owner
    result = sea_cargo.charge_freight(db_session, _caravan(freight=freight, freight_paid=paid), 1,
                                      datetime.utcnow(), owner_id=owner_id)
    assert result is None
    db_session.commit()
    assert _quest_events(location_arrivals, "deliver_cargo") == []


def test_charge_freight_rollback_drops_event(db_session, character, monkeypatch, location_arrivals):
    monkeypatch.setattr(econ_ledger, "resolve_location", lambda db, loc: (5, 1))
    sea_cargo.charge_freight(db_session, _caravan(), 1, datetime.utcnow(), owner_id=character.id)
    db_session.rollback()
    db_session.commit()
    assert location_arrivals == []


def test_charge_freight_region_lookup_failure_is_swallowed(db_session, character, monkeypatch, location_arrivals):
    def _boom(db, loc):
        raise RuntimeError("db gone")

    monkeypatch.setattr(econ_ledger, "resolve_location", _boom)
    assert sea_cargo.charge_freight(db_session, _caravan(), 1, datetime.utcnow(), owner_id=character.id) is None
    db_session.commit()
    assert _quest_events(location_arrivals, "deliver_cargo") == []


def test_replayed_cargo_note_has_the_same_key(db_session, character, monkeypatch, location_arrivals):
    monkeypatch.setattr(econ_ledger, "resolve_location", lambda db, loc: (5, 1))
    for _ in range(2):
        sea_cargo.charge_freight(db_session, _caravan(), 1, datetime.utcnow(), owner_id=character.id)
        db_session.commit()
    keys = [e["source_key"] for e in _quest_events(location_arrivals, "deliver_cargo")]
    assert keys == ["cargo:41:20261201080000"] * 2


# ---- escort_caravan: the normal branch rolls back → no event ---------------------------------------------------------

def test_escort_failure_after_claim_drops_the_event_and_retry_sends_same_key(esc, rw, location_arrivals, monkeypatch):
    _hire_ok(esc, rw, RAIDER)
    _exec(rw, "UPDATE econ_caravan_escorts SET status = 'delivered' WHERE character_id = :c", c=RAIDER)
    escort_id = _scalar(rw, "SELECT id FROM econ_caravan_escorts WHERE character_id = :c", c=RAIDER)
    real = reputation_crud.apply_reputation

    def _boom(*a, **kw):
        raise RuntimeError("reputation down")

    monkeypatch.setattr(reputation_crud, "apply_reputation", _boom)
    db = rw()
    try:
        with pytest.raises(RuntimeError):
            escorts.reward_one(db, escort_id, datetime.utcnow(), econ_sim.SimParams())
    finally:
        db.close()
    assert _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT) == []
    assert _scalar(rw, "SELECT rewards_done FROM econ_caravan_escorts WHERE id = :i", i=escort_id) == 0

    monkeypatch.setattr(reputation_crud, "apply_reputation", real)
    db = rw()
    try:
        assert escorts.reward_one(db, escort_id, datetime.utcnow(), econ_sim.SimParams()) is True
    finally:
        db.close()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["source_key"] == _escort_keys(rw)[RAIDER]
    assert re.fullmatch(rf"escort:{escort_id}:{STAMP_RE}", event["source_key"])
    assert event["meta"]["contraband"] is False


def test_undelivered_escort_sends_nothing(esc, rw, location_arrivals):
    _hire_ok(esc, rw, RAIDER)                                                # active, not delivered
    escort_id = _scalar(rw, "SELECT id FROM econ_caravan_escorts WHERE character_id = :c", c=RAIDER)
    db = rw()
    try:
        assert escorts.reward_one(db, escort_id, datetime.utcnow(), econ_sim.SimParams()) is False
    finally:
        db.close()
    assert _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT) == []


# ---------------------------------------------------------------------------------------------------------------------
# FEAT-221 task #4: meta.group_ref — one escorted caravan run is ONE shared deed
# ---------------------------------------------------------------------------------------------------------------------

def _caravan_ref(rw):
    [(car_id, created)] = _rows(rw, "SELECT c.id, c.created_at FROM econ_caravans c "
                                    "WHERE c.id IN (SELECT caravan_id FROM econ_caravan_escorts)")
    return escorts.escort_group_ref(int(car_id), created)


def test_escort_group_ref_format():
    t = datetime(2026, 12, 13, 9, 5, 7)
    assert escorts.escort_group_ref(7, t) == "caravan:7:20261213090507"
    assert escorts.escort_group_ref("7", "2026-12-13 09:05:07") == "caravan:7:20261213090507"
    assert escorts.escort_group_ref(7, t) != escorts.escort_group_ref(7, t + timedelta(seconds=1))
    assert escorts.escort_group_ref(7, None) == "caravan:7:0"
    assert len(escorts.escort_group_ref(2 ** 63, t)) <= 100


def test_escorts_of_one_caravan_share_the_group_ref(esc, rw, location_arrivals):
    """Two escorts of one caravan: different per-row source keys, ONE group_ref; a re-run keeps it stable."""
    _hire_ok(esc, rw, RAIDER, MATE)
    _walk(rw, 4)
    events = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert len(events) == 2
    assert len({e["source_key"] for e in events}) == 2                   # per-row keys unchanged
    ref = _caravan_ref(rw)
    assert re.fullmatch(rf"caravan:\d+:{STAMP_RE}", ref) and not ref.endswith(":0")
    assert {e["meta"]["group_ref"] for e in events} == {ref}
    _exec(rw, "UPDATE econ_caravan_escorts SET rewards_done = 0")
    assert escorts.escort_rewards(rw, START + timedelta(hours=3), econ_sim.SimParams()) == 2
    again = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)[2:]
    assert {e["meta"]["group_ref"] for e in again} == {ref}


def test_smuggling_escort_carries_group_ref(smug, rw, location_arrivals):
    from tests.test_caravan_escorts import _as_user
    from tests.test_caravan_raids import USER
    _as_user(USER)
    assert smug.post(_hire_url(rw.cid), json={"character_id": RAIDER, "npc_id": FENCE}).status_code == 201
    _exec(rw, "UPDATE econ_caravan_escorts SET status = 'delivered' WHERE character_id = :c", c=RAIDER)
    escort_id = _scalar(rw, "SELECT id FROM econ_caravan_escorts WHERE character_id = :c", c=RAIDER)
    db = rw()
    try:
        assert escorts.reward_one(db, escort_id, datetime.utcnow(),
                                  SimpleNamespace(caravan_escort_defense_fame=0)) is True
    finally:
        db.close()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["meta"]["group_ref"] == _caravan_ref(rw)
    assert event["meta"]["contraband"] is True


# ---------------------------------------------------------------------------------------------------------------------
# FEAT-221 task #8 (QA): group_ref edge cases
# ---------------------------------------------------------------------------------------------------------------------

def _info(caravan_id=41, created_at=datetime(2026, 12, 1, 8, 0, 0), joined_at=datetime(2026, 12, 1, 9, 0, 0),
          contraband=False, from_region=1, to_region=2):
    """The ``reward_one`` SELECT row: character_id, caravan_id, in_raid, from, to, group_code, is_contraband,
    joined_at, created_at."""
    return (0, caravan_id, 0, from_region, to_region, "g", contraband, joined_at, created_at)


def test_normal_and_smuggling_branches_of_one_caravan_share_the_ref(esc, rw, location_arrivals):
    """The ref depends on the caravan run only: an escort rewarded by the normal branch and one rewarded by the
    smuggling branch of the SAME caravan carry the same ref (and keep their own per-row source keys)."""
    _hire_ok(esc, rw, RAIDER, MATE)
    _exec(rw, "UPDATE econ_caravan_escorts SET status = 'delivered'")
    ids = {c: _scalar(rw, "SELECT id FROM econ_caravan_escorts WHERE character_id = :c", c=c) for c in (RAIDER, MATE)}
    ref = _caravan_ref(rw)
    db = rw()
    try:
        assert escorts.reward_one(db, ids[RAIDER], datetime.utcnow(), econ_sim.SimParams()) is True     # normal
    finally:
        db.close()
    _exec(rw, "UPDATE econ_caravans SET is_contraband = 1 "
              "WHERE id IN (SELECT caravan_id FROM econ_caravan_escorts)")
    db = rw()
    try:
        assert escorts.reward_one(db, ids[MATE], datetime.utcnow(),
                                  SimpleNamespace(caravan_escort_defense_fame=0)) is True               # smuggling
    finally:
        db.close()
    events = {e["character_id"]: e for e in _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)}
    assert events[RAIDER]["meta"]["contraband"] is False and events[MATE]["meta"]["contraband"] is True
    assert events[RAIDER]["meta"]["group_ref"] == events[MATE]["meta"]["group_ref"] == ref
    keys = _escort_keys(rw)
    assert events[RAIDER]["source_key"] == keys[RAIDER] and events[MATE]["source_key"] == keys[MATE]
    assert keys[RAIDER] != keys[MATE]


def test_ref_independent_of_escort_row_and_character(db_session, character, location_arrivals):
    """Same caravan, different escort rows / joined_at / characters → one ref, different source keys."""
    escorts._note_escort_quest_event(db_session, 5, character.id, _info(joined_at=datetime(2026, 12, 1, 9, 0, 0)))
    escorts._note_escort_quest_event(db_session, 6, character.id + 1, _info(joined_at=datetime(2026, 12, 1, 9, 30)))
    db_session.commit()
    events = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert [e["meta"]["group_ref"] for e in events] == ["caravan:41:20261201080000"] * 2
    assert [e["source_key"] for e in events] == ["escort:5:20261201090000", "escort:6:20261201093000"]


def test_missing_created_at_gives_zero_stamp_and_keeps_source_key(db_session, character, location_arrivals):
    escorts._note_escort_quest_event(db_session, 5, character.id, _info(created_at=None))
    db_session.commit()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["meta"]["group_ref"] == "caravan:41:0"
    assert event["source_key"] == "escort:5:20261201090000"                 # unaffected by the caravan stamp


def test_missing_joined_at_does_not_touch_the_ref(db_session, character, location_arrivals):
    escorts._note_escort_quest_event(db_session, 5, character.id, _info(joined_at=None))
    db_session.commit()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["meta"]["group_ref"] == "caravan:41:20261201080000"
    assert event["source_key"] == "escort:5:0"


def test_str_and_int_caravan_ids_and_raw_sql_stamps_give_the_same_ref(db_session, character, location_arrivals):
    """SQLite / raw SELECTs may hand back strings — the ref must equal the datetime / int variant."""
    escorts._note_escort_quest_event(db_session, 5, character.id, _info())
    escorts._note_escort_quest_event(db_session, 5, character.id,
                                     _info(caravan_id="41", created_at="2026-12-01 08:00:00.000000"))
    db_session.commit()
    refs = [e["meta"]["group_ref"] for e in _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)]
    assert refs == ["caravan:41:20261201080000"] * 2


def test_ref_present_without_regions(db_session, character, location_arrivals):
    escorts._note_escort_quest_event(db_session, 5, character.id, _info(from_region=None, to_region=None))
    db_session.commit()
    [event] = _quest_events(location_arrivals, escorts.QUEST_EVENT_ESCORT)
    assert event["meta"] == {"from_region_id": None, "to_region_id": None, "contraband": False,
                             "group_ref": "caravan:41:20261201080000"}


def test_different_runs_get_different_refs():
    t = datetime(2026, 12, 1, 8, 0, 0)
    assert escorts.escort_group_ref(41, t) != escorts.escort_group_ref(42, t)
    # a re-used caravan id (new run, new created_at) is a new deed
    assert escorts.escort_group_ref(41, t) != escorts.escort_group_ref(41, t + timedelta(days=1))


def test_ref_length_and_injection_like_stamp():
    """Security / limits: the stamp keeps digits only (≤14), so the ref stays ``caravan:<int>:<digits>`` and ≤100
    chars whatever the timestamp value looks like."""
    evil = "2026'; DROP TABLE quest_party_runs; --<script>12"
    ref = escorts.escort_group_ref(2 ** 63 - 1, evil)
    assert re.fullmatch(r"caravan:\d+:\d{1,14}", ref)
    assert ref == f"caravan:{2 ** 63 - 1}:202612"
    assert len(escorts.escort_group_ref(2 ** 63 - 1, "9" * 500)) <= 100
