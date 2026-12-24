"""FEAT-262 — public world chronicle `GET /locations/world/chronicle` (home page).

Only `world_quest_closed` / `unique_mob_killed`, newest first, `limit` 1..30 (default 8), no auth, no
staff-only fields. Real aiosqlite harness (`quest219_sqlite`) + the world tables of `test_world_quests.py`
for the query; the mocked-DB `client` for the HTTP contract.
"""

import json
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import quest_world  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import CHAR, LOC_A, OTHER_CHAR, db, event_loop, scalar  # noqa: E402,F401
from test_world_quests import wdb  # noqa: E402,F401

STAFF_FIELDS = {"closed_by", "staff_notified_at", "quest_id", "mob_template_id", "source_key", "total",
                "actor_user_id", "character_id"}
BASE = datetime(2026, 12, 20, 10, 0, 0)


async def _ev(db, eid, event_type, minutes, **cols):
    values = {"id": eid, "event_type": event_type, "source_key": f"t:{eid}",
              "created_at": BASE + timedelta(minutes=minutes), **cols}
    if "participant_ids" in values:
        values["participant_ids"] = json.dumps(values["participant_ids"])
    columns = sorted(values)
    await db.execute(text(f"INSERT INTO world_events ({', '.join(columns)}) "
                          f"VALUES ({', '.join(':' + c for c in columns)})"), values)
    await db.commit()


async def _seed(db):
    await _ev(db, 1, "world_quest_closed", 1, quest_id=500, quest_title="Змеиное логово", character_name="Ашари",
              participant_ids=[CHAR, OTHER_CHAR], ending_title="Мирный исход", closed_by="turn_in",
              location_id=LOC_A)
    await _ev(db, 2, "world_quest_reset", 2, quest_id=500, quest_title="Змеиное логово", closed_by="admin",
              actor_user_id=1)
    await _ev(db, 3, "unique_mob_killed", 3, mob_template_id=7, mob_name="Кербер", character_name="Ашари",
              participant_ids=[CHAR], location_id=LOC_A)
    await _ev(db, 4, "unique_mob_reset", 4, mob_template_id=7, mob_name="Кербер", actor_user_id=1)


# ------------------------------------------------------------------------------------------- the query

@pytest.mark.asyncio
async def test_only_public_types_newest_first(wdb):
    await _seed(wdb)
    result = await quest_world.public_chronicle(wdb)
    assert [i["id"] for i in result["items"]] == [3, 1]
    assert [i["event_type"] for i in result["items"]] == ["unique_mob_killed", "world_quest_closed"]
    schemas.WorldChronicleResponse(**result)


@pytest.mark.asyncio
async def test_same_timestamp_breaks_by_id_desc(wdb):
    await _ev(wdb, 10, "unique_mob_killed", 0, mob_name="A")
    await _ev(wdb, 11, "unique_mob_killed", 0, mob_name="B")
    assert [i["id"] for i in (await quest_world.public_chronicle(wdb))["items"]] == [11, 10]


@pytest.mark.asyncio
async def test_row_mapping_names_and_location(wdb):
    await _seed(wdb)
    items = {i["id"]: i for i in (await quest_world.public_chronicle(wdb))["items"]}
    quest_row = items[1]
    assert quest_row["quest_title"] == "Змеиное логово" and quest_row["mob_name"] is None
    assert quest_row["ending_title"] == "Мирный исход"
    assert quest_row["location_id"] == LOC_A
    loc_name = await scalar(wdb, "SELECT name FROM Locations WHERE id = :l", l=LOC_A)
    assert quest_row["location_name"] == loc_name
    char_names = [await scalar(wdb, "SELECT name FROM characters WHERE id = :c", c=c) for c in (CHAR, OTHER_CHAR)]
    assert quest_row["participant_names"] == char_names
    assert items[3]["mob_name"] == "Кербер" and items[3]["quest_title"] is None


@pytest.mark.asyncio
async def test_no_staff_fields_in_rows(wdb):
    await _seed(wdb)
    for item in (await quest_world.public_chronicle(wdb))["items"]:
        assert not STAFF_FIELDS & set(item)
    payload = schemas.WorldChronicleResponse(**(await quest_world.public_chronicle(wdb))).dict()
    assert set(payload) == {"items"}
    for item in payload["items"]:
        assert not STAFF_FIELDS & set(item)


@pytest.mark.asyncio
async def test_limit_default_and_cap(wdb):
    for n in range(1, 41):
        await _ev(wdb, n, "unique_mob_killed", n, mob_name=f"M{n}")
    assert len((await quest_world.public_chronicle(wdb))["items"]) == quest_world.PUBLIC_CHRONICLE_DEFAULT == 8
    assert [i["id"] for i in (await quest_world.public_chronicle(wdb, 3))["items"]] == [40, 39, 38]
    assert len((await quest_world.public_chronicle(wdb, 500))["items"]) == quest_world.PUBLIC_CHRONICLE_MAX


@pytest.mark.asyncio
async def test_empty_chronicle(wdb):
    assert await quest_world.public_chronicle(wdb) == {"items": []}


# ------------------------------------------------------------------------------------------- HTTP

SAMPLE = {"items": [{"id": 1, "event_type": "unique_mob_killed", "created_at": BASE, "quest_title": None,
                     "mob_name": "Кербер", "character_name": "Ашари", "participant_names": ["Ашари"],
                     "ending_title": None, "location_id": 1, "location_name": "Хопфенау",
                     "closed_by": "kill", "quest_id": 5, "mob_template_id": 7}]}


def test_route_is_public_and_strips_staff_fields(client):
    with patch.object(quest_world, "public_chronicle", AsyncMock(return_value=SAMPLE)) as fn:
        resp = client.get("/locations/world/chronicle")
    assert resp.status_code == 200
    assert fn.await_args.args[1] == 8
    body = resp.json()
    assert set(body) == {"items"}
    item = body["items"][0]
    assert item["mob_name"] == "Кербер" and item["location_id"] == 1
    assert not STAFF_FIELDS & set(item)


def test_route_passes_limit(client):
    with patch.object(quest_world, "public_chronicle", AsyncMock(return_value={"items": []})) as fn:
        assert client.get("/locations/world/chronicle", params={"limit": 30}).status_code == 200
        assert client.get("/locations/world/chronicle", params={"limit": 1}).status_code == 200
    assert [c.args[1] for c in fn.await_args_list] == [30, 1]


@pytest.mark.parametrize("limit", [0, 31, -1, "abc", "8 OR 1=1"])
def test_route_rejects_bad_limit(client, limit):
    with patch.object(quest_world, "public_chronicle", AsyncMock(return_value={"items": []})) as fn:
        assert client.get("/locations/world/chronicle", params={"limit": limit}).status_code == 422
    fn.assert_not_awaited()


def test_route_is_registered_once_and_not_shadowed():
    import main
    paths = [(r.path, tuple(sorted(r.methods))) for r in main.app.routes if hasattr(r, "methods")]
    assert paths.count(("/locations/world/chronicle", ("GET",))) == 1
