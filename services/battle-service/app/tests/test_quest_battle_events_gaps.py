"""FEAT-218 (QA #16): gaps in the battle-service quest emitter and the
internal dialogue battle, complementing `test_quest_battle_events.py`.

  * a mob resolved BEFORE the despawning callbacks still counts as `kill_mob`
    after its `active_mobs` row is gone (sea raid / caravan guard / boarding
    mobs), while a late resolution would degrade it to `defeat_npc`;
  * every tier is forwarded in `meta.tier`; NPC without a mob row -> defeat_npc;
  * winners on team 1, alive enemies are not counted, partial lookup failure;
  * winners x enemies events, fallen allies included, one batch;
  * the same battle replayed sends the same `source_key`;
  * dialogue battle: unknown / knocked-out mob, malformed and injection-ish
    payloads, token checked before any DB work.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests import test_quest_battle_events as base  # noqa: E402  (sets env + imports main)
from tests.test_quest_battle_events import (  # noqa: E402
    BATCH_PATH, PAYLOAD, MOB, PLAYER, TOKEN, _batches, _chars, _db, _p, _post, _state,
    _transport,
)

main = base.main
app = base.app
auth_http = base.auth_http


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


# ===========================================================================
# 1. early resolution survives the despawn
# ===========================================================================

class TestDespawnedMobs:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("source", ["sea_raid", "caravan_guard", "boarding"])
    async def test_resolved_mob_counts_after_despawn(self, monkeypatch, source):
        calls = _transport(monkeypatch)
        mobs = {20: (8, "normal")}
        db = _db({10: (0, 5), 20: (1, 6)}, mobs=mobs)
        state = _state(_p(10, 0), _p(20, 1, 0))

        resolved = await main._resolve_defeated_enemies(state, 0, db)
        mobs.clear()  # the _notify_* callback despawned the mob (active_mobs row deleted)

        await main._track_cumulative_stats(state, 0, "pve", 2, db,
                                           defeated_enemies=resolved, battle_id=31)

        events = _batches(calls)[0]["json"]["events"]
        assert events == [{"event_type": "kill_mob", "character_id": 10, "target_id": 8,
                           "meta": {"tier": "normal", "group_ref": "battle:31:2"}}]

    @pytest.mark.asyncio
    async def test_late_resolution_would_lose_the_mob(self, monkeypatch):
        """Documents why the order matters: resolving after the despawn sees a
        plain NPC and emits defeat_npc instead of kill_mob."""
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 6)}, mobs={})
        await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 2, db,
                                           battle_id=32)
        assert _batches(calls)[0]["json"]["events"] == [
            {"event_type": "defeat_npc", "character_id": 10, "target_id": 20,
             "meta": {"group_ref": "battle:32:2"}}]

    @pytest.mark.asyncio
    async def test_pre_resolved_list_skips_db_lookups_for_enemies(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5)})
        resolved = [{"character_id": 20, "is_npc": True, "level": 4,
                     "mob_template_id": 3, "tier": "boss"}]
        await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 1, db,
                                           defeated_enemies=resolved, battle_id=33)
        queries = [str(c.args[0]) for c in db.execute.call_args_list]
        assert not any("active_mobs" in q for q in queries)
        assert _batches(calls)[0]["json"]["events"][0]["meta"] == {"tier": "boss"}


# ===========================================================================
# 2. resolution details
# ===========================================================================

class TestResolution:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("tier", ["normal", "elite", "boss"])
    async def test_tier_forwarded(self, tier):
        db = _db({20: (1, 6)}, mobs={20: (5, tier)})
        enemies = await main._resolve_defeated_enemies(_state(_p(10, 0), _p(20, 1, 0)), 0, db)
        assert enemies == [{"character_id": 20, "participant_id": "2", "is_npc": True,
                            "level": 6, "mob_template_id": 5, "tier": tier}]

    @pytest.mark.asyncio
    async def test_draw_resolves_nothing(self):
        db = _db({20: (1, 6)}, mobs={20: (5, "normal")})
        assert await main._resolve_defeated_enemies(_state(_p(10, 0, 0), _p(20, 1, 0)), None, db) == []
        db.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_alive_enemies_and_own_team_not_resolved(self):
        db = _db({11: (0, 5), 20: (1, 6), 21: (1, 6)},
                 mobs={20: (5, "normal"), 21: (5, "normal")})
        # 11 fell on the winning side, 21 is still standing on the losing side
        state = _state(_p(10, 0), _p(11, 0, 0), _p(20, 1, 0), _p(21, 1, 30))
        enemies = await main._resolve_defeated_enemies(state, 0, db)
        assert [e["character_id"] for e in enemies] == [20]

    @pytest.mark.asyncio
    async def test_winner_on_team_one(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 6)}, mobs={20: (5, "normal")})
        state = _state(_p(20, 0, 0), _p(10, 1))
        await main._track_cumulative_stats(state, 1, "pve", 2, db, battle_id=40)
        assert _batches(calls)[0]["json"]["events"] == [
            {"event_type": "kill_mob", "character_id": 10, "target_id": 5,
             "meta": {"tier": "normal", "group_ref": "battle:40:1"}}]

    @pytest.mark.asyncio
    async def test_partial_lookup_failure_only_degrades_that_enemy(self):
        good = _db({21: (1, 6)}, mobs={21: (5, "elite")})

        async def _execute(query, params=None):
            if (params or {}).get("cid") == 20:
                raise RuntimeError("timeout")
            return await good.execute(query, params)

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=_execute)
        enemies = await main._resolve_defeated_enemies(
            _state(_p(10, 0), _p(20, 1, 0), _p(21, 1, 0)), 0, db)
        by_id = {e["character_id"]: e for e in enemies}
        assert by_id[20]["is_npc"] is False and by_id[20]["mob_template_id"] is None
        assert by_id[21]["mob_template_id"] == 5 and by_id[21]["tier"] == "elite"


# ===========================================================================
# 3. credit fan-out and replay key
# ===========================================================================

class TestCreditAndReplay:
    @pytest.mark.asyncio
    async def test_every_winner_alive_or_fallen_gets_every_enemy(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 11: (0, 5), 12: (0, 5), 20: (1, 6), 30: (1, 9), 40: (0, 3)},
                 mobs={20: (5, "normal")})
        state = _state(_p(10, 0), _p(11, 0, 0), _p(12, 0, 0),
                       _p(20, 1, 0), _p(30, 1, 0), _p(40, 1, 0))
        await main._track_cumulative_stats(state, 0, "pve", 3, db, battle_id=50)

        batches = _batches(calls)
        assert len(batches) == 1
        events = batches[0]["json"]["events"]
        assert len(events) == 9  # 3 winners x 3 enemies
        for cid in (10, 11, 12):
            mine = sorted(e["event_type"] for e in events if e["character_id"] == cid)
            assert mine == ["defeat_any", "defeat_npc", "kill_mob"]
        # the losing players never appear as the credited character
        assert not {e["character_id"] for e in events} & {20, 30, 40}

    @pytest.mark.asyncio
    async def test_replayed_battle_end_reuses_source_key(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 6)}, mobs={20: (5, "normal")})
        state = _state(_p(10, 0), _p(20, 1, 0))
        for _ in range(2):
            await main._track_cumulative_stats(state, 0, "pve", 1, db, battle_id=60)
        keys = [b["json"]["source_key"] for b in _batches(calls)]
        assert keys == ["battle:60", "battle:60"]

    @pytest.mark.asyncio
    async def test_no_defeated_enemies_sends_no_batch(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 6)})
        await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 1, db,
                                           defeated_enemies=[], battle_id=61)
        assert _batches(calls) == []


# ===========================================================================
# 4. dialogue battle — more validations and security
# ===========================================================================

class TestDialogueBattleGaps:
    def test_unknown_mob(self):
        chars = _chars()
        del chars[MOB]
        r, assemble, _ = _post(chars)
        assert r.status_code == 404
        assert r.json()["detail"] == "Моб не найден"
        assemble.assert_not_called()

    def test_knocked_out_mob(self, monkeypatch):
        monkeypatch.setattr(main, "_ensure_npc_available",
                            AsyncMock(side_effect=base.HTTPException(409, "Моб без сознания")))
        r, assemble, _ = _post(_chars())
        assert r.status_code == 409
        assemble.assert_not_called()

    def test_attacker_cannot_be_the_mob_itself(self):
        payload = dict(PAYLOAD, character_id=MOB)
        r, assemble, _ = _post(_chars(), payload=payload)
        assert r.status_code == 400
        assemble.assert_not_called()

    @pytest.mark.parametrize("payload", [
        {"character_id": "12; DROP TABLE battles", "mob_character_id": MOB, "location_id": 10},
        {"character_id": PLAYER, "mob_character_id": "' OR 1=1 --", "location_id": 10},
        {"character_id": PLAYER, "mob_character_id": MOB, "location_id": None},
        {"character_id": [PLAYER], "mob_character_id": MOB, "location_id": 10},
    ])
    def test_malformed_payloads_rejected(self, payload):
        r, assemble, _ = _post(_chars(), payload=payload)
        assert r.status_code == 422
        assemble.assert_not_called()

    def test_token_checked_before_any_db_work(self):
        db = AsyncMock()

        async def override_get_db():
            yield db

        app.dependency_overrides[base.get_db] = override_get_db
        from fastapi.testclient import TestClient
        r = TestClient(app).post("/battles/internal/dialogue-battle", json=PAYLOAD,
                                 headers={"X-Internal-Token": ""})
        assert r.status_code == 401
        db.execute.assert_not_called()
