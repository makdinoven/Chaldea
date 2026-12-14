"""FEAT-228: «тень» from quests — ``POST /characters/internal/infamy/apply`` (locations-service, after its commit).

* the points land on ``character_renown.infamy`` (fame untouched), journal row ``(key, "infamy", "quest", delta)``
  with ``ref_id``; tier changes are SILENT (FEAT-199 Q3: no infamy notifications);
* idempotent by ``idempotency_key`` (``infamy:quest:cq:{id}``) — the retry of locations-service adds nothing;
* positive only (1..1000), NPC skipped, unknown character 404, internal token required, injection-ish input 422.
"""

import pytest

from tests.law_world import (  # noqa: F401  (fixtures)
    ALPHA, MERCHANT, INTERNAL, api, law_world, q, rep_world,
)
from tests.shadow_world import renown, renown_log, set_renown

PATH = "/characters/internal/infamy/apply"


def _infamy(api, headers=INTERNAL, **body):
    payload = {"character_id": ALPHA, "points": 40, "idempotency_key": "infamy:quest:cq:1"}
    payload.update(body)
    return api.post(PATH, json=payload, headers=headers)


def test_quest_shadow_is_applied_to_infamy(api, law_world, stub_law_notify_send):
    resp = _infamy(api, ref_id=1)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"applied": True, "duplicate": False, "tier_changed": False}
    assert renown(law_world, ALPHA) == (0, 40)                       # (fame, infamy)
    assert renown_log(law_world, ALPHA)[0][:4] == ("infamy:quest:cq:1", "infamy", "quest", 40)
    assert q(law_world, "SELECT ref_id FROM renown_log") == 1
    assert stub_law_notify_send.call_count == 0


def test_adds_to_existing_infamy_and_crosses_a_tier_silently(api, law_world, stub_law_notify_send):
    set_renown(law_world, ALPHA, fame=7, infamy=70)
    resp = _infamy(api, points=60)
    assert resp.json() == {"applied": True, "duplicate": False, "tier_changed": True}   # 130 -> «whispers»
    assert renown(law_world, ALPHA) == (7, 130)
    assert stub_law_notify_send.call_count == 0                      # infamy is never announced


def test_retry_with_the_same_key_is_idempotent(api, law_world):
    assert _infamy(api).json()["applied"] is True
    replay = _infamy(api)
    assert replay.status_code == 200
    assert replay.json() == {"applied": False, "duplicate": True, "tier_changed": False}
    assert renown(law_world, ALPHA) == (0, 40)
    # another completion (another key) adds again
    assert _infamy(api, idempotency_key="infamy:quest:cq:2", points=10).json()["applied"] is True
    assert renown(law_world, ALPHA) == (0, 50)


def test_npc_is_skipped(api, law_world):
    resp = _infamy(api, character_id=MERCHANT)
    assert resp.json() == {"applied": False, "duplicate": False, "tier_changed": False}
    assert q(law_world, "SELECT COUNT(*) FROM renown_log") == 0


def test_unknown_character(api, law_world):
    assert _infamy(api, character_id=99999).status_code == 404


@pytest.mark.parametrize("body", [
    {"points": 0}, {"points": -5}, {"points": 1001}, {"points": None}, {"idempotency_key": ""},
    {"idempotency_key": "k" * 192}, {"character_id": 0}, {"character_id": "1; DROP TABLE characters"},
    {"points": "10' OR '1'='1"},
])
def test_validation(api, law_world, body):
    assert _infamy(api, **body).status_code == 422
    assert q(law_world, "SELECT COUNT(*) FROM renown_log") == 0
    assert q(law_world, "SELECT COUNT(*) FROM characters") > 0


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}])
def test_requires_the_internal_token(api, law_world, headers):
    assert _infamy(api, headers=headers).status_code == 401
    assert renown(law_world, ALPHA) == (0, 0)
