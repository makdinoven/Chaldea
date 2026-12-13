"""FEAT-219 task #4 — dungeon-service `complete_dungeon` quest emitter.

* the boss chest (the only run-completion point) sends ONE batch with one
  `complete_dungeon` event per session member, each with its own stable key
  `dungeon:{session_id}:{created_at YYYYMMDDHHMMSS}:{character_id}`;
* a treasure chest sends nothing;
* `http_clients.send_quest_events` posts to the locations batch route with the
  internal token and never raises (non-200 / transport errors -> WARNING);
* a failure while building the events does not break the chest.
"""

import logging

import pytest
from sqlalchemy import select

import gameplay
import http_clients
from models import DungeonSession, DungeonSessionMember
from dungeon_harness import (  # noqa: F401
    fake_redis, world, build_dungeon, enter_solo,
)

BATCH_PATH = "/locations/quests/internal/auto-progress/batch"


async def _clear_dungeon(db, cors, sid):
    r = await gameplay.move_to_room(db, sid, 10, cors["c1"].id)
    await gameplay.process_battle_callback(db, sid, r.room_event["battle_id"], 1, [], False)
    r = await gameplay.move_to_room(db, sid, 10, cors["c2"].id)
    await gameplay.process_battle_callback(db, sid, r.room_event["battle_id"], 1, [], False)


async def _stamp(db, sid):
    db.expire_all()
    created = (await db.execute(select(DungeonSession.created_at).where(DungeonSession.id == sid))).scalar()
    return created.strftime("%Y%m%d%H%M%S")


async def test_boss_chest_sends_one_event_per_member_with_stable_keys(db_session, world):
    d, rooms, cors = await build_dungeon(db_session, location_id=100)
    st = await enter_solo(db_session, d)
    sid = st.session_id
    await _clear_dungeon(db_session, cors, sid)
    # a second member (party votes are out of scope here) — fallen members count too
    db_session.add(DungeonSessionMember(session_id=sid, character_id=11, user_id=2, status="dead"))
    await db_session.commit()
    assert world.quest_batches == [], "beating the boss alone is not a completion"

    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")

    assert len(world.quest_batches) == 1
    stamp = await _stamp(db_session, sid)
    events = sorted(world.quest_batches[0], key=lambda e: e["character_id"])
    assert events == [
        {"event_type": "complete_dungeon", "character_id": cid, "target_id": d.id,
         "meta": {"location_id": 100, "group_ref": f"dungeon:{sid}:{stamp}"},
         "source_key": f"dungeon:{sid}:{stamp}:{cid}"}
        for cid in (10, 11)
    ]
    s = (await db_session.execute(select(DungeonSession).where(DungeonSession.id == sid))).scalar_one()
    assert s.status == "completed"


async def test_treasure_chest_sends_nothing(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    st = await enter_solo(db_session, d)
    await gameplay.move_to_room(db_session, st.session_id, 10, cors["c4"].id)
    await gameplay.interact_with_room(db_session, st.session_id, 10, "open_chest")
    assert world.quest_batches == []


async def test_event_build_failure_does_not_break_the_chest(db_session, world, monkeypatch):
    d, rooms, cors = await build_dungeon(db_session)
    st = await enter_solo(db_session, d)
    sid = st.session_id
    await _clear_dungeon(db_session, cors, sid)

    class _BrokenDungeon:
        @property
        def id(self):
            raise RuntimeError("boom")

    real = gameplay._dungeon_complete_quest_events

    async def _events(db, session_obj, dungeon):
        return await real(db, session_obj, _BrokenDungeon())

    monkeypatch.setattr(gameplay, "_dungeon_complete_quest_events", _events)
    resp = await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert resp.success is True
    assert world.quest_batches == [[]]  # nothing collected, the run still completes
    db_session.expire_all()
    s = (await db_session.execute(select(DungeonSession).where(DungeonSession.id == sid))).scalar_one()
    assert s.status == "completed"


# ---------------------------------------------------------------- transport

class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code


def _fake_client(monkeypatch, calls, status=200, exc=None):
    class _Client:
        def __init__(self, *a, **kw):
            calls.append(("timeout", kw.get("timeout", a[0] if a else None)))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if exc is not None:
                raise exc
            return _Resp(status)

    monkeypatch.setattr(http_clients.httpx, "AsyncClient", _Client)


async def test_send_posts_batch_with_internal_token(monkeypatch):
    monkeypatch.setattr(http_clients.settings, "INTERNAL_SERVICE_TOKEN", "tok")
    calls = []
    _fake_client(monkeypatch, calls)
    events = [{"event_type": "complete_dungeon", "character_id": 1, "target_id": 2,
               "meta": {"location_id": 3}, "source_key": "dungeon:1:0:1"}]
    await http_clients.send_quest_events(events)
    posts = [c for c in calls if c[0] != "timeout"]
    assert len(posts) == 1
    url, kw = posts[0]
    assert url.endswith(BATCH_PATH)
    assert kw["json"] == {"events": events}
    assert kw["headers"] == {"X-Internal-Token": "tok"}


async def test_send_empty_does_nothing(monkeypatch):
    calls = []
    _fake_client(monkeypatch, calls)
    await http_clients.send_quest_events([])
    assert calls == []


@pytest.mark.parametrize("status,exc", [(500, None), (None, RuntimeError("down"))])
async def test_send_failures_logged_not_raised(monkeypatch, caplog, status, exc):
    calls = []
    _fake_client(monkeypatch, calls, status=status, exc=exc)
    with caplog.at_level(logging.WARNING, logger="dungeon-service.http_clients"):
        await http_clients.send_quest_events([{"event_type": "complete_dungeon", "character_id": 1}])
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# ---------------------------------------------------------------- task #10 (QA)

async def _boss_ready(db, location_id=100):
    d, rooms, cors = await build_dungeon(db, location_id=location_id)
    st = await enter_solo(db, d)
    await _clear_dungeon(db, cors, st.session_id)
    return d, st.session_id


async def test_every_member_status_gets_an_event(db_session, world):
    """Alive, dead and any other recorded member of the session — one event each, no duplicates."""
    d, sid = await _boss_ready(db_session)
    db_session.add(DungeonSessionMember(session_id=sid, character_id=11, user_id=2, status="dead"))
    db_session.add(DungeonSessionMember(session_id=sid, character_id=12, user_id=3, status="alive"))
    await db_session.commit()

    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")

    [batch] = world.quest_batches
    assert sorted(e["character_id"] for e in batch) == [10, 11, 12]
    assert len({e["source_key"] for e in batch}) == 3
    stamp = await _stamp(db_session, sid)
    assert all(e["target_id"] == d.id
               and e["meta"] == {"location_id": 100, "group_ref": f"dungeon:{sid}:{stamp}"}
               for e in batch)
    assert all("increment" not in e for e in batch)  # default 1 on the locations side


async def test_keys_are_stable_on_rebuild_and_not_id_only(db_session, world):
    """A replay (same session) yields byte-identical keys; each key carries the session's created_at stamp."""
    d, sid = await _boss_ready(db_session)
    s = await gameplay._get_session(db_session, sid)
    first = await gameplay._dungeon_complete_quest_events(db_session, s, d)
    second = await gameplay._dungeon_complete_quest_events(db_session, s, d)
    assert first == second
    stamp = await _stamp(db_session, sid)
    assert len(stamp) == 14 and stamp.isdigit()
    [event] = first
    assert event["source_key"] == f"dungeon:{sid}:{stamp}:10"
    assert len(event["source_key"]) <= 128


async def test_sent_only_after_the_commit(db_session, world, monkeypatch):
    order = []
    real_commit = db_session.commit

    async def _commit():
        order.append("commit")
        await real_commit()

    async def _send(events):
        order.append(("send", len(events)))

    d, sid = await _boss_ready(db_session)
    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(http_clients, "send_quest_events", _send)

    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")

    assert ("send", 1) in order
    assert "commit" in order[:order.index(("send", 1))]


async def test_failed_commit_sends_nothing(db_session, world, monkeypatch):
    d, sid = await _boss_ready(db_session)

    async def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(db_session, "commit", _boom)
    with pytest.raises(Exception):
        await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert world.quest_batches == []


async def test_second_open_is_refused_and_sends_nothing(db_session, world):
    d, sid = await _boss_ready(db_session)
    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    with pytest.raises(Exception):
        await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert len(world.quest_batches) == 1


async def test_boss_alive_chest_refused_and_silent(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    st = await enter_solo(db_session, d)
    sid = st.session_id
    r = await gameplay.move_to_room(db_session, sid, 10, cors["c1"].id)
    await gameplay.process_battle_callback(db_session, sid, r.room_event["battle_id"], 1, [], False)
    r = await gameplay.move_to_room(db_session, sid, 10, cors["c2"].id)  # boss fight started, not won
    with pytest.raises(Exception):
        await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert world.quest_batches == []


async def test_event_carries_the_dungeon_location(db_session, world):
    """``meta.location_id`` is the dungeon's entrance location (dungeons.location_id is NOT NULL)."""
    world.characters[10]["location"] = 777
    d, sid = await _boss_ready(db_session, location_id=777)
    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    [[event]] = world.quest_batches
    assert event["meta"]["location_id"] == 777 and event["target_id"] == d.id


async def test_transport_failure_does_not_break_the_chest(db_session, world, monkeypatch):
    """The real sender with a dead locations-service: chest opens, run completes."""
    import httpx
    calls = []
    _fake_client(monkeypatch, calls, exc=httpx.ConnectError("down"))
    d, sid = await _boss_ready(db_session)
    monkeypatch.setattr(http_clients, "send_quest_events", _REAL_SEND)
    resp = await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert resp.success is True
    assert [c for c in calls if c[0] != "timeout"], "the real sender was used"
    db_session.expire_all()
    s = (await db_session.execute(select(DungeonSession).where(DungeonSession.id == sid))).scalar_one()
    assert s.status == "completed"


async def test_missing_token_sends_empty_header_never_raises(monkeypatch, caplog):
    monkeypatch.setattr(http_clients.settings, "INTERNAL_SERVICE_TOKEN", "")
    calls = []
    _fake_client(monkeypatch, calls, status=401)
    with caplog.at_level(logging.WARNING, logger="dungeon-service.http_clients"):
        await _REAL_SEND([{"event_type": "complete_dungeon", "character_id": 1}])
    [(url, kw)] = [c for c in calls if c[0] != "timeout"]
    assert kw["headers"] == {"X-Internal-Token": ""}
    assert any("401" in r.getMessage() for r in caplog.records)


async def test_transport_error_log_has_type_only(monkeypatch, caplog):
    monkeypatch.setattr(http_clients.settings, "INTERNAL_SERVICE_TOKEN", "secret-tok")
    calls = []
    _fake_client(monkeypatch, calls, exc=RuntimeError("secret-tok leaked"))
    with caplog.at_level(logging.WARNING, logger="dungeon-service.http_clients"):
        await _REAL_SEND([{"event_type": "complete_dungeon", "character_id": 1}])
    text_ = " ".join(r.getMessage() for r in caplog.records)
    assert "RuntimeError" in text_ and "secret-tok" not in text_


_REAL_SEND = http_clients.send_quest_events  # captured at import, before the `world` fixture patches it


# ---------------------------------------------------------------------------
# FEAT-221 task #4: meta.group_ref — one cleared run is ONE shared deed
# ---------------------------------------------------------------------------

async def test_group_ref_shared_by_members_and_stable(db_session, world):
    """Every member's event carries the same ``dungeon:{session}:{stamp}`` ref
    (per-member ``source_key`` unchanged); a rebuild yields the same ref."""
    d, sid = await _boss_ready(db_session)
    db_session.add(DungeonSessionMember(session_id=sid, character_id=11, user_id=2, status="alive"))
    await db_session.commit()
    s = await gameplay._get_session(db_session, sid)
    first = await gameplay._dungeon_complete_quest_events(db_session, s, d)
    second = await gameplay._dungeon_complete_quest_events(db_session, s, d)
    stamp = await _stamp(db_session, sid)
    refs = {e["meta"]["group_ref"] for e in first + second}
    assert refs == {f"dungeon:{sid}:{stamp}"}
    assert sorted(e["source_key"] for e in first) == [
        f"dungeon:{sid}:{stamp}:10", f"dungeon:{sid}:{stamp}:11"]
    assert len(f"dungeon:{sid}:{stamp}") <= 100


async def test_group_ref_differs_between_sessions(db_session, world):
    d1, sid1 = await _boss_ready(db_session)
    s1 = await gameplay._get_session(db_session, sid1)
    [e1] = await gameplay._dungeon_complete_quest_events(db_session, s1, d1)
    other = DungeonSession(dungeon_id=d1.id, leader_character_id=10, status="active")
    db_session.add(other)
    await db_session.flush()
    db_session.add(DungeonSessionMember(session_id=other.id, character_id=10, user_id=1, status="alive"))
    await db_session.commit()
    s2 = await gameplay._get_session(db_session, other.id)
    [e2] = await gameplay._dungeon_complete_quest_events(db_session, s2, d1)
    assert e1["meta"]["group_ref"] != e2["meta"]["group_ref"]
    assert e2["meta"]["group_ref"].startswith(f"dungeon:{other.id}:")


# ---------------------------------------------------------------------------
# FEAT-221 task #8 (QA): group_ref edge cases
# ---------------------------------------------------------------------------

import re  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import update  # noqa: E402


class _ScalarDB:
    """Minimal AsyncSession stand-in: every execute() returns ``value`` as the scalar."""

    def __init__(self, value):
        self.value = value

    async def execute(self, *_a, **_kw):
        return SimpleNamespace(scalar=lambda: self.value)


def _fake_session(sid, *cids):
    return SimpleNamespace(id=sid, members=[SimpleNamespace(character_id=c) for c in cids])


async def test_group_ref_is_the_source_key_prefix_without_character(db_session, world):
    """``source_key`` == ``{group_ref}:{character_id}`` — the per-member key is unchanged and
    the shared ref never carries a member id."""
    d, sid = await _boss_ready(db_session)
    db_session.add(DungeonSessionMember(session_id=sid, character_id=11, user_id=2, status="dead"))
    await db_session.commit()
    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    [batch] = world.quest_batches
    for e in batch:
        ref = e["meta"]["group_ref"]
        assert re.fullmatch(rf"dungeon:{sid}:\d{{14}}", ref)
        assert e["source_key"] == f"{ref}:{e['character_id']}"
        assert set(e["meta"]) == {"location_id", "group_ref"}


async def test_missing_created_at_falls_back_to_zero_stamp(db_session, world):
    """A session row without ``created_at`` still completes; ref/key use the ``0`` stamp."""
    d, sid = await _boss_ready(db_session)
    db_session.add(DungeonSessionMember(session_id=sid, character_id=11, user_id=2, status="alive"))
    await db_session.execute(update(DungeonSession).where(DungeonSession.id == sid).values(created_at=None))
    await db_session.commit()

    resp = await gameplay.interact_with_room(db_session, sid, 10, "open_chest")

    assert resp.success is True
    [batch] = world.quest_batches
    assert {e["meta"]["group_ref"] for e in batch} == {f"dungeon:{sid}:0"}
    assert sorted(e["source_key"] for e in batch) == [f"dungeon:{sid}:0:10", f"dungeon:{sid}:0:11"]


async def test_duplicate_member_rows_one_event_each_same_ref():
    db = _ScalarDB(datetime(2026, 12, 13, 9, 5, 7, 123456))
    dungeon = SimpleNamespace(id=3, location_id=100)
    events = await gameplay._dungeon_complete_quest_events(db, _fake_session(55, 10, 11, 10), dungeon)
    assert [e["character_id"] for e in events] == [10, 11]
    assert {e["meta"]["group_ref"] for e in events} == {"dungeon:55:20261213090507"}  # seconds only


async def test_group_ref_fits_contract_for_max_session_id():
    sid = 2 ** 63 - 1
    events = await gameplay._dungeon_complete_quest_events(
        _ScalarDB(datetime(2026, 12, 13)), _fake_session(sid, 2 ** 31), SimpleNamespace(id=1, location_id=1))
    [e] = events
    assert e["meta"]["group_ref"] == f"dungeon:{sid}:20261213000000"
    assert len(e["meta"]["group_ref"]) <= 100 and len(e["source_key"]) <= 128


async def test_db_failure_yields_no_events_no_partial_ref():
    class _Broken:
        async def execute(self, *_a, **_kw):
            raise RuntimeError("db gone")

    events = await gameplay._dungeon_complete_quest_events(
        _Broken(), _fake_session(1, 10), SimpleNamespace(id=1, location_id=1))
    assert events == []
