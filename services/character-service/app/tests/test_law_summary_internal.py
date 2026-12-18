"""FEAT-246 QA (Q1): internal ``GET /characters/internal/{character_id}/law-summary?region_id=``.

Uses the shared law world (tests/law_world.py: real ORM schema via ``create_all`` + the 5 levels of migration 039,
decay 50/day by the LawSettings default). Wanted rows are inserted by the test itself (``set_wanted`` sets
``updated_at`` explicitly — the column has no default).

Covers: X-Internal-Token (missing / wrong -> 401, no token echo), 404 unknown character, 422 without / with a bad
region_id, not wanted -> level 0, every level boundary -> its 1-based position and name, region isolation, lazy
decay computed on read and NOT written back, jailed via ``jailed_until`` / a serving term / expired, NPC -> 0.
"""

from datetime import timedelta

import pytest

import models
from tests.law_world import (  # noqa: F401
    ALPHA, BETA, GUARD, INTERNAL, R_OST, R_PASHNI, TOKEN, api, exec_, jail_character, law_world, load_migration,
    now, q, rep_world, rows, set_wanted, wanted,
)

URL = "/characters/internal/{cid}/law-summary"


def _get(api, cid, region_id=R_OST, headers=INTERNAL):
    params = {} if region_id is None else {"region_id": region_id}
    return api.get(URL.format(cid=cid), params=params, headers=headers)


def _summary(api, cid, region_id=R_OST):
    r = _get(api, cid, region_id)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------------------------------------- auth

class TestAuth:

    def test_missing_token_401(self, api):
        r = _get(api, ALPHA, headers={})
        assert r.status_code == 401

    def test_wrong_token_401_no_leak(self, api):
        r = _get(api, ALPHA, headers={"X-Internal-Token": "wrong-token"})
        assert r.status_code == 401
        assert TOKEN not in r.text and "wrong-token" not in r.text

    def test_empty_token_401(self, api):
        assert _get(api, ALPHA, headers={"X-Internal-Token": ""}).status_code == 401

    def test_valid_token_ok(self, api):
        assert _get(api, ALPHA).status_code == 200


# ---------------------------------------------------------------------------------------------------- validation

class TestValidation:

    def test_unknown_character_404(self, api):
        r = _get(api, 999999)
        assert r.status_code == 404
        assert TOKEN not in r.text

    def test_region_required_422(self, api):
        assert _get(api, ALPHA, region_id=None).status_code == 422

    @pytest.mark.parametrize("bad", [0, -1, "abc", "1 OR 1=1", "10; DROP TABLE character_wanted"])
    def test_bad_region_422(self, api, law_world, bad):
        set_wanted(law_world, ALPHA, R_OST, 350)
        r = _get(api, ALPHA, region_id=bad)
        assert r.status_code == 422
        assert TOKEN not in r.text
        assert wanted(law_world, ALPHA, R_OST) == 350  # table intact

    def test_non_numeric_character_422(self, api):
        assert api.get("/characters/internal/abc/law-summary", params={"region_id": R_OST},
                       headers=INTERNAL).status_code == 422


# ------------------------------------------------------------------------------------------------------- levels

class TestLevels:

    def test_not_wanted_level_zero(self, api):
        assert _summary(api, ALPHA) == {"jailed": False, "wanted_level": 0, "wanted_label": None}

    def test_zero_value_row_is_level_zero(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 0)
        assert _summary(api, ALPHA)["wanted_level"] == 0

    @pytest.mark.parametrize("value, level, label", [
        (1, 1, "Подозреваемый"),
        (99, 1, "Подозреваемый"),
        (100, 2, "Нарушитель"),
        (350, 3, "Преступник"),
        (600, 4, "Злодей"),
        (900, 5, "Враг края"),
        (1000, 5, "Враг края"),
    ])
    def test_value_maps_to_level(self, api, law_world, value, level, label):
        set_wanted(law_world, ALPHA, R_OST, value)
        body = _summary(api, ALPHA)
        assert body == {"jailed": False, "wanted_level": level, "wanted_label": label}

    def test_levels_match_migration_order(self):
        mig = load_migration()
        assert [row[2] for row in sorted(mig.LEVELS, key=lambda r: r[1])] == [
            "Подозреваемый", "Нарушитель", "Преступник", "Злодей", "Враг края"]

    def test_region_isolation(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 350)
        assert _summary(api, ALPHA, R_OST)["wanted_level"] == 3
        other = _summary(api, ALPHA, R_PASHNI)
        assert other["wanted_level"] == 0 and other["wanted_label"] is None

    def test_other_character_unaffected(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 600)
        assert _summary(api, BETA)["wanted_level"] == 0

    def test_unknown_region_is_zero(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 600)
        assert _summary(api, ALPHA, 987654)["wanted_level"] == 0

    def test_npc_always_level_zero(self, api, law_world):
        set_wanted(law_world, GUARD, R_OST, 900)
        body = _summary(api, GUARD)
        assert body["wanted_level"] == 0 and body["wanted_label"] is None


# -------------------------------------------------------------------------------------------------------- decay

class TestDecayReadOnly:

    def test_decay_computed_not_written(self, api, law_world):
        anchor = now() - timedelta(days=2)  # 50/day default -> 350 - 100 = 250
        set_wanted(law_world, ALPHA, R_OST, 350, decay_at=anchor)
        before = rows(law_world, "SELECT value, decay_at, updated_at FROM character_wanted "
                                 "WHERE character_id = :c AND region_id = :r", c=ALPHA, r=R_OST)
        body = _summary(api, ALPHA)
        assert body["wanted_level"] == 2 and body["wanted_label"] == "Нарушитель"
        after = rows(law_world, "SELECT value, decay_at, updated_at FROM character_wanted "
                                "WHERE character_id = :c AND region_id = :r", c=ALPHA, r=R_OST)
        assert after == before
        assert wanted(law_world, ALPHA, R_OST) == 350

    def test_fully_decayed_is_zero_row_kept(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 50, decay_at=now() - timedelta(days=3))
        assert _summary(api, ALPHA)["wanted_level"] == 0
        assert wanted(law_world, ALPHA, R_OST) == 50

    def test_no_log_or_encounter_written(self, api, law_world):
        set_wanted(law_world, ALPHA, R_OST, 350, decay_at=now() - timedelta(days=1))
        counts = lambda: (q(law_world, "SELECT COUNT(*) FROM law_log"),  # noqa: E731
                          q(law_world, "SELECT COUNT(*) FROM law_encounters"),
                          q(law_world, "SELECT COUNT(*) FROM character_wanted"))
        before = counts()
        _summary(api, ALPHA)
        _summary(api, ALPHA, R_PASHNI)
        assert counts() == before


# ------------------------------------------------------------------------------------------------------- jailed

class TestJailed:

    def test_jailed_until_in_future(self, api, law_world):
        exec_(law_world, "UPDATE characters SET jailed_until = :u WHERE id = :c",
              u=now() + timedelta(hours=3), c=ALPHA)
        assert _summary(api, ALPHA)["jailed"] is True

    def test_jailed_until_in_past_free(self, api, law_world):
        exec_(law_world, "UPDATE characters SET jailed_until = :u WHERE id = :c",
              u=now() - timedelta(hours=1), c=ALPHA)
        assert _summary(api, ALPHA)["jailed"] is False

    def test_serving_term_jailed(self, api, law_world):
        jail_character(law_world, ALPHA, hours=12)
        body = _summary(api, ALPHA)
        assert body["jailed"] is True

    def test_serving_term_without_jailed_until(self, api, law_world):
        jail_character(law_world, ALPHA, hours=12)
        exec_(law_world, "UPDATE characters SET jailed_until = NULL WHERE id = :c", c=ALPHA)
        assert _summary(api, ALPHA)["jailed"] is True

    def test_jailed_in_any_region_and_wanted_together(self, api, law_world):
        jail_character(law_world, ALPHA, hours=12)
        set_wanted(law_world, ALPHA, R_OST, 100)
        assert _summary(api, ALPHA, R_PASHNI) == {"jailed": True, "wanted_level": 0, "wanted_label": None}
        assert _summary(api, ALPHA, R_OST) == {"jailed": True, "wanted_level": 2, "wanted_label": "Нарушитель"}

    def test_jail_read_does_not_release(self, api, law_world):
        jail_character(law_world, ALPHA, hours=12)
        _summary(api, ALPHA)
        assert q(law_world, "SELECT status FROM law_jail_terms WHERE character_id = :c", c=ALPHA) == "serving"
        assert q(law_world, "SELECT jailed_until FROM characters WHERE id = :c", c=ALPHA) is not None
