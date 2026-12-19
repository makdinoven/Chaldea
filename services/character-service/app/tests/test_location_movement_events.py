"""FEAT-250 task #8 — character-service reports committed moves to the movement feed (``location_events``).

The HTTP post is replaced by the ``location_moves`` recorder from conftest (one list per commit). Covered: the walk of
``update_location`` (with ``announced`` for a move-and-post), the kinds of teleport / admin move / jail / flee /
eject / put ashore, untagged → ``appear``, the hidden moves (caravan escorts by ORM and by raw SQL, a slip past the
guards) and the single policy set, NPCs, rollback, move-and-back, the quest events unchanged, a failing dispatcher.
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import crud
import law_crud
import location_events as le
import models
from main import app, get_db
from tests.test_admin_move_character import (  # noqa: F401  (fixtures)
    LOC_FROM, LOC_TO, _move as _admin_move, _reload, admin_client, character, cleanup_mocks, db_session,
)

TOKEN = "feat250-token"
HEADERS = {"X-Internal-Token": TOKEN}


def _mv(cid, src, dst, kind, announced=False):
    return {"character_id": cid, "from_location_id": src, "to_location_id": dst, "kind": kind,
            "announced": announced}


def _npc(db_session):
    npc = models.Character(name="Стражник", id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                           is_npc=True, npc_role="guard", current_location_id=LOC_FROM,
                           level=1, stat_points=0, currency_balance=0)
    db_session.add(npc)
    db_session.commit()
    return npc


@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------------------------------------------------
# the hook itself
# ---------------------------------------------------------------------------------------------------------------------

def test_untagged_move_is_reported_as_appear(db_session, character, location_moves):
    character.current_location_id = LOC_TO
    assert location_moves == []
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "appear")]]


def test_tag_kind_and_announced(db_session, character, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_WALK, announced=True)
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "walk", announced=True)]]


def test_last_kind_wins_and_hidden_is_sticky(db_session, character, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_WALK)
    le.tag_move(db_session, character.id, hidden_reason=le.HIDE_SLIPPED_PAST_GUARDS)
    le.tag_move(db_session, character.id, kind=le.KIND_TELEPORT)
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == []


def test_moved_and_back_reports_nothing(db_session, character, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_WALK)
    character.current_location_id = LOC_TO
    character.current_location_id = LOC_FROM
    db_session.commit()
    assert location_moves == []


def test_rollback_drops_moves_and_tags(db_session, character, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_TELEPORT)
    character.current_location_id = LOC_TO
    db_session.rollback()
    assert le.MOVES_TAG_KEY not in db_session.info
    character = _reload(db_session, character.id)
    character.current_location_id = LOC_TO  # a later, untagged move is not coloured by the dropped tag
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "appear")]]


def test_tag_without_a_move_is_ignored_and_cleared(db_session, character, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_WALK)
    db_session.commit()
    assert location_moves == [] and le.MOVES_TAG_KEY not in db_session.info


def test_npcs_are_not_reported(db_session, character, location_moves):
    npc = _npc(db_session)
    npc.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == []


def test_quest_events_are_unchanged(db_session, character, location_arrivals, location_moves):
    le.tag_move(db_session, character.id, kind=le.KIND_WALK)
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_arrivals == [[{"character_id": character.id, "event_type": "visit_location",
                                   "target_id": LOC_TO, "increment": 1}]]
    assert len(location_moves) == 1


def test_a_failing_dispatcher_never_breaks_the_move(db_session, character, monkeypatch):
    monkeypatch.setattr(le, "_dispatch_moves", MagicMock(side_effect=RuntimeError("boom")))
    character.current_location_id = LOC_TO
    db_session.commit()
    assert _reload(db_session, character.id).current_location_id == LOC_TO


def test_tag_move_never_raises():
    le.tag_move(None, 1, kind="walk")
    le.tag_move(SimpleNamespace(info=None), 1, kind="walk")
    le.tag_move(MagicMock(), "not-a-number")


def test_post_moves_chunks_and_swallows_errors(monkeypatch):
    posted = []

    def fake_post(url, json, headers, timeout):
        posted.append((url, json, headers))
        raise RuntimeError("down")

    monkeypatch.setattr(le.httpx, "post", fake_post)
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    moves = [_mv(i, 1, 2, "walk") for i in range(1, le.MAX_EVENTS_PER_BATCH + 2)]
    le._post_moves(moves)
    assert len(posted) == 2
    url, body, headers = posted[0]
    assert url.endswith("/locations/internal/movements/batch") and headers == HEADERS
    assert len(body["moves"]) == 500 and len(posted[1][1]["moves"]) == 1


# ---------------------------------------------------------------------------------------------------------------------
# hidden moves — one policy
# ---------------------------------------------------------------------------------------------------------------------

def test_policy_lists_exactly_the_two_reasons():
    assert le.FEED_HIDDEN_REASONS == frozenset({le.HIDE_SLIPPED_PAST_GUARDS, le.HIDE_CARAVAN_ESCORT})
    assert le.is_hidden_from_feed({"hidden": {le.HIDE_CARAVAN_ESCORT}})
    assert not le.is_hidden_from_feed({"hidden": {"something_else"}})
    assert not le.is_hidden_from_feed(None)


def test_changing_the_policy_shows_the_move(db_session, character, location_moves, monkeypatch):
    monkeypatch.setattr(le, "FEED_HIDDEN_REASONS", frozenset())
    le.tag_move(db_session, character.id, kind=le.KIND_WALK, hidden_reason=le.HIDE_SLIPPED_PAST_GUARDS)
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "walk")]]


def test_escort_orm_move_is_hidden(db_session, character, location_moves, location_arrivals):
    character.escort_caravan_id = 9
    db_session.commit()
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == []
    assert location_arrivals  # the quest visit is still reported


def test_escort_raw_move_is_hidden(db_session, character, location_moves, location_arrivals):
    import caravan_escort_crud
    with patch.object(caravan_escort_crud, "_locked", side_effect=lambda q, db: q), \
            patch.object(caravan_escort_crud, "_lock_characters"):
        db_session.execute(sa_text("UPDATE characters SET escort_caravan_id = 9 WHERE id = :c"), {"c": character.id})
        db_session.add(models.EconCaravanEscort(caravan_id=9, character_id=character.id,
                                                status=caravan_escort_crud.STATUS_ACTIVE,
                                                joined_at=datetime.utcnow()))
        db_session.commit()
        location_arrivals.clear()
        caravan_escort_crud.move_escorts(db_session, SimpleNamespace(id=9, current_location_id=LOC_TO))
        db_session.commit()
    assert location_moves == []
    assert location_arrivals  # quests unchanged


def test_slip_past_the_guards_is_hidden(db_session, character, location_moves):
    with patch.object(law_crud, "_check", return_value=law_crud.EntryResult(None, slipped=True)):
        result = law_crud.check_entry(db_session, character, LOC_TO, "move", from_location_id=LOC_FROM)
    assert result.slipped
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == []


def test_detected_entry_is_not_hidden(db_session, character, location_moves):
    with patch.object(law_crud, "_check", return_value=law_crud.EntryResult(None, slipped=False)):
        law_crud.check_entry(db_session, character, LOC_TO, "move", from_location_id=LOC_FROM)
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "appear")]]


# ---------------------------------------------------------------------------------------------------------------------
# the tag sites
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("source, announced", [("quick_move", False), ("move", True), (None, True)])
def test_update_location_is_a_walk(client, db_session, character, location_moves, source, announced):
    body = {"new_location_id": LOC_TO}
    if source is not None:
        body["source"] = source
    r = client.put(f"/characters/internal/{character.id}/update_location", json=body, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "walk", announced=announced)]]


def test_update_location_same_place_reports_nothing(client, db_session, character, location_moves):
    r = client.put(f"/characters/internal/{character.id}/update_location", json={"new_location_id": LOC_FROM},
                   headers=HEADERS)
    assert r.status_code == 200, r.text
    assert location_moves == []


def test_admin_move_is_a_teleport(admin_client, db_session, character, cleanup_mocks, location_moves):
    r = _admin_move(admin_client, character.id)
    assert r.status_code == 200, r.text
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "teleport")]]


@pytest.mark.parametrize("event_type, kind", [
    ("jail", "jail"), ("law_flee", "flee"), ("faction_eject", "eject"),
    ("home_teleport", "teleport"), ("npc_teleport", "teleport"), ("admin_teleport", "teleport"),
])
def test_apply_admin_move_kind_by_event_type(db_session, character, location_moves, event_type, kind):
    crud.apply_admin_move(db_session, character_id=character.id, from_location_id=LOC_FROM,
                          from_location_name="Пирс", to_location_id=LOC_TO, to_location_name="Бар",
                          event_type=event_type, description="тест")
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, kind)]]


def test_put_ashore_is_ashore(db_session, character, location_moves):
    import sea_crud
    with patch.object(sea_crud, "_log"):
        sea_crud.put_ashore(db_session, character, LOC_TO, LOC_FROM, "test", law_check=False)
    db_session.commit()
    assert location_moves == [[_mv(character.id, LOC_FROM, LOC_TO, "ashore")]]


def test_execute_teleport_tags_teleport():
    import inspect
    src = inspect.getsource(crud.execute_teleport)
    assert "tag_move(db, character.id, kind=location_events.KIND_TELEPORT)" in src
