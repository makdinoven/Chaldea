"""FEAT-271 «розыск за концовку»: internal ``POST /characters/internal/law/quest-crime``.

Shared law world (tests/law_world.py): country 1 = regions 10 «Ост», 11 «Пашни», 12 «Холмы»; country 2 = region 20.
Covers: token, scope validation (none / both), region scope, country scope (every region), level-up notice,
idempotency (same key = no second crime, no doubled wanted), a new key adds again, no infamy, NPC skipped, 404s.
"""

import pytest

import law_notify
from tests.law_world import (  # noqa: F401
    ALPHA, BETA, GUARD, INTERNAL, R_DUNY, R_HOLMY, R_OST, R_PASHNI, TOKEN, api, law_world, rep_world, rows,
    set_wanted, wanted,
)

URL = "/characters/internal/law/quest-crime"
KEY = "crime:quest:cq:501"


def _post(api, headers=INTERNAL, **body):
    payload = {"character_id": ALPHA, "points": 150, "event_key": KEY}
    payload.update(body)
    return api.post(URL, json={k: v for k, v in payload.items() if v is not None}, headers=headers)


def _crimes(f, character_id=ALPHA):
    return rows(f, "SELECT region_id, crime_type, wanted_points, status, event_key FROM law_crimes "
                   "WHERE character_id = :c ORDER BY region_id", c=character_id)


def _infamy(f, character_id=ALPHA):
    got = rows(f, "SELECT infamy FROM character_renown WHERE character_id = :c", c=character_id)
    return int(got[0][0] or 0) if got else 0


class TestAuthAndValidation:

    def test_missing_token_401(self, api):
        assert _post(api, headers={}, region_id=R_OST).status_code == 401

    def test_wrong_token_401_no_leak(self, api):
        r = _post(api, headers={"X-Internal-Token": "nope"}, region_id=R_OST)
        assert r.status_code == 401
        assert TOKEN not in r.text

    def test_no_scope_422(self, api):
        assert _post(api).status_code == 422

    def test_both_scopes_422(self, api):
        assert _post(api, region_id=R_OST, country_id=1).status_code == 422

    def test_zero_points_422(self, api):
        assert _post(api, region_id=R_OST, points=0).status_code == 422

    def test_unknown_region_404(self, api, law_world):
        r = _post(api, region_id=9999)
        assert r.status_code == 404
        assert _crimes(law_world) == []

    def test_country_without_regions_404(self, api):
        assert _post(api, country_id=999).status_code == 404

    def test_unknown_character_404(self, api):
        assert _post(api, character_id=987654, region_id=R_OST).status_code == 404


class TestRegionScope:

    def test_wanted_set_in_that_region_only(self, api, law_world):
        r = _post(api, region_id=R_OST)
        assert r.status_code == 200, r.text
        assert r.json() == {"applied_region_ids": [R_OST], "duplicate": False, "skipped": False}
        assert wanted(law_world, ALPHA, R_OST) == 150
        assert not wanted(law_world, ALPHA, R_PASHNI)
        crimes = _crimes(law_world)
        assert len(crimes) == 1
        region, crime_type, points, status, key = crimes[0]
        assert (region, crime_type, points, status, key) == (R_OST, "quest", 150, "reported", f"{KEY}:r{R_OST}")

    def test_adds_to_existing_wanted(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 200)
        assert _post(api, region_id=R_OST, points=100).status_code == 200
        assert wanted(law_world, ALPHA, R_OST) == 300

    def test_level_up_notice_published(self, api, law_world):
        law_notify._send.reset_mock()
        assert _post(api, region_id=R_OST).status_code == 200
        assert law_notify._send.called
        payloads = law_notify._send.call_args[0][0]
        assert any(p.get("ws_type") == law_notify.WS_WANTED or law_notify.WS_WANTED in str(p) for p in payloads)

    def test_no_infamy(self, api, law_world):
        before = _infamy(law_world)
        assert _post(api, region_id=R_OST, points=600).status_code == 200
        assert _infamy(law_world) == before


class TestCountryScope:

    def test_every_region_of_the_country(self, api, law_world):
        r = _post(api, country_id=1, points=300)
        assert r.status_code == 200, r.text
        assert r.json()["applied_region_ids"] == [R_OST, R_PASHNI, R_HOLMY]
        for region in (R_OST, R_PASHNI, R_HOLMY):
            assert wanted(law_world, ALPHA, region) == 300
        assert not wanted(law_world, ALPHA, R_DUNY)
        assert len(_crimes(law_world)) == 3


class TestIdempotency:

    def test_replay_same_key_is_noop(self, api, law_world):
        assert _post(api, country_id=1).status_code == 200
        r = _post(api, country_id=1)
        assert r.status_code == 200
        assert r.json() == {"applied_region_ids": [], "duplicate": True, "skipped": False}
        for region in (R_OST, R_PASHNI, R_HOLMY):
            assert wanted(law_world, ALPHA, region) == 150
        assert len(_crimes(law_world)) == 3

    def test_another_completion_adds_again(self, api, law_world):
        assert _post(api, region_id=R_OST).status_code == 200
        assert _post(api, region_id=R_OST, event_key="crime:quest:cq:502").status_code == 200
        assert wanted(law_world, ALPHA, R_OST) == 300


class TestNpc:

    def test_npc_is_skipped(self, api, law_world):
        r = _post(api, character_id=GUARD, region_id=R_OST)
        assert r.status_code == 200
        assert r.json()["skipped"] is True
        assert _crimes(law_world, GUARD) == []
