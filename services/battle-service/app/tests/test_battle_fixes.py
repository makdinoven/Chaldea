"""
Tests for battle bug fixes (FEAT-059, Tasks #1-#3):
  1. HP<=0 ends battle
  2. Cooldowns decrement correctly
  3. Enemy effects not duplicated

Uses the same mocking approach as test_endpoint_auth.py — patching modules
before importing main to avoid real Redis/Mongo/Celery connections.
"""

import sys
import os
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

# ──────────────────────────────────────────────────────────────────────────────
# Environment & module-level patches (same approach as test_endpoint_auth.py)
# ──────────────────────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

sys.modules.setdefault("motor", MagicMock())
sys.modules.setdefault("motor.motor_asyncio", MagicMock())
sys.modules.setdefault("aioredis", MagicMock())
sys.modules.setdefault("celery", MagicMock())

import database  # noqa: E402

database.engine = MagicMock()

for mod_name in [
    "redis_state",
    "mongo_client",
    "mongo_helpers",
    "tasks",
    "inventory_client",
    "character_client",
    "skills_client",
    "buffs",
]:
    if mod_name not in sys.modules:
        sys.modules[mod_name] = MagicMock()

# Configure redis_state mock
redis_state_mock = sys.modules["redis_state"]
redis_state_mock.ZSET_DEADLINES = "battle:deadlines"
redis_state_mock.KEY_BATTLE_TURNS = "battle:{id}:turns"
redis_state_mock.init_battle_state = AsyncMock()
redis_state_mock.load_state = AsyncMock(return_value=None)
redis_state_mock.save_state = AsyncMock()
redis_state_mock.get_redis_client = AsyncMock(return_value=AsyncMock())
redis_state_mock.cache_snapshot = AsyncMock()
redis_state_mock.get_cached_snapshot = AsyncMock(return_value=None)
redis_state_mock.state_key = MagicMock(return_value="battle:1:state")

# Configure tasks mock
tasks_mock = sys.modules["tasks"]
tasks_mock.save_log = MagicMock()
tasks_mock.save_log.delay = MagicMock()

# Configure buffs mock
buffs_mock = sys.modules["buffs"]
buffs_mock.decrement_durations = MagicMock()
buffs_mock.aggregate_modifiers = MagicMock(return_value={})
buffs_mock.apply_new_effects = MagicMock()
buffs_mock.evaluate_control = MagicMock(return_value=(None, set()))  # FEAT-143: no control by defaultbuffs_mock.build_percent_damage_buffs = MagicMock(return_value={})
buffs_mock.build_percent_resist_buffs = MagicMock(return_value={})

# Configure skills_client mock
skills_mock = sys.modules["skills_client"]
skills_mock.character_has_skill = AsyncMock(return_value=True)
skills_mock.get_resolved_skill = AsyncMock(return_value={})
skills_mock.get_item = AsyncMock(return_value={})
skills_mock.character_skills = AsyncMock(return_value=[])

# Configure mongo_helpers
mongo_mock = sys.modules["mongo_helpers"]
mongo_mock.save_snapshot = AsyncMock()
mongo_mock.load_snapshot = AsyncMock(return_value=None)

# Configure inventory_client
inv_mock = sys.modules["inventory_client"]
inv_mock.get_fast_slots = AsyncMock(return_value=[])

# Configure character_client
char_mock = sys.modules["character_client"]
char_mock.get_character_profile = AsyncMock(return_value={
    "character_name": "Test",
    "character_photo": "",
})

# Ensure the real battle_engine module is loaded (other test files may have
# replaced it with a MagicMock in sys.modules during collection).
import importlib
if isinstance(sys.modules.get("battle_engine"), MagicMock):
    # Remove the mock so importlib can load the real module
    del sys.modules["battle_engine"]
import battle_engine  # noqa: E402
if isinstance(battle_engine, MagicMock):
    # Fallback: force-reload the real module
    del sys.modules["battle_engine"]
    battle_engine = importlib.import_module("battle_engine")
    sys.modules["battle_engine"] = battle_engine

from battle_engine import decrement_cooldowns, set_cooldown  # noqa: E402
from main import app  # noqa: E402
import main  # noqa: E402
from database import get_db  # noqa: E402

# Clear startup handlers
app.router.on_startup.clear()

from fastapi.testclient import TestClient  # noqa: E402


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _mock_response(status_code: int, json_data: dict = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    return resp


def _make_battle_state(
    hp_p1: float = 100,
    hp_p2: float = 100,
    next_actor: int = 1,
    cooldowns_p1: dict = None,
    cooldowns_p2: dict = None,
    active_effects: dict = None,
) -> dict:
    """Build a minimal battle state dict for two participants."""
    return {
        "turn_number": 1,
        "next_actor": next_actor,
        "first_actor": 1,
        "turn_order": [1, 2],
        "total_turns": 0,
        "last_turn": None,
        "deadline_at": "2026-01-01T00:00:00",
        "participants": {
            "1": {
                "character_id": 10,
                "team": 0,
                "hp": hp_p1,
                "mana": 50,
                "energy": 50,
                "stamina": 50,
                "max_hp": 100,
                "max_mana": 100,
                "max_energy": 100,
                "max_stamina": 100,
                "cooldowns": cooldowns_p1 or {},
                "fast_slots": [],
            },
            "2": {
                "character_id": 20,
                "team": 1,
                "hp": hp_p2,
                "mana": 50,
                "energy": 50,
                "stamina": 50,
                "max_hp": 100,
                "max_mana": 100,
                "max_energy": 100,
                "max_stamina": 100,
                "cooldowns": cooldowns_p2 or {},
                "fast_slots": [],
            },
        },
        "active_effects": active_effects or {},
    }


ACTION_PAYLOAD = {
    "participant_id": 1,
    "skills": {
        "attack_skill_id": 1,
        "defense_skill_id": None,
        "support_skill_id": None,
        "item_id": None,
    },
}


def _make_mock_db(char_owner_map: dict = None):
    """Return an async mock DB session."""
    mock_db = AsyncMock()

    async def _execute(query, params=None):
        result = MagicMock()
        if char_owner_map and params and "cid" in params:
            cid = params["cid"]
            uid = char_owner_map.get(cid)
            if uid is not None:
                result.fetchone.return_value = (uid,)
            else:
                result.fetchone.return_value = None
        else:
            result.fetchone.return_value = None
            result.scalar_one_or_none.return_value = None
        return result

    mock_db.execute = AsyncMock(side_effect=_execute)
    mock_db.commit = AsyncMock()
    mock_db.add = MagicMock()
    mock_db.flush = AsyncMock()
    mock_db.refresh = AsyncMock()
    return mock_db


# All patches that every action-endpoint test needs.
# main.py imports symbols directly, so we must patch them on "main.*".
_COMMON_PATCHES = [
    # Redis-related (imported from redis_state)
    ("main.get_redis_client", AsyncMock),
    ("main.save_state", AsyncMock),
    ("main.state_key", None),  # regular MagicMock
    # CRUD (imported from crud)
    ("main.write_turn", AsyncMock),
    ("main.finish_battle", AsyncMock),
    ("main.get_battle", AsyncMock),
    # State loader (imported from redis_state)
    ("main.load_state", AsyncMock),
    # Engine helpers (imported from battle_engine)
    ("main.fetch_full_attributes", AsyncMock),
    ("main.fetch_main_weapon", AsyncMock),
    ("main.fetch_character_class_id", AsyncMock),
    ("main.compute_damage_with_rolls", AsyncMock),
    # PvE rewards
    ("main._distribute_pve_rewards", AsyncMock),
    # Auth
    ("auth_http.requests.get", None),
    # Celery task
    ("main.save_log", None),
]


def _build_common_patches(
    battle_state,
    attack_rank,
    damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
    battle_finished_in_db=False,
):
    """Return a dict of target -> configured mock for a standard action test."""
    mock_redis = AsyncMock()

    mock_battle = None
    if battle_finished_in_db:
        mock_battle = MagicMock()
        mock_battle.status = MagicMock()
        mock_battle.status.value = "finished"

    mock_save_log = MagicMock()
    mock_save_log.delay = MagicMock()

    attrs = {
        "damage": 5, "dodge": 0, "critical_hit_chance": 0,
        "critical_damage": 100, "current_health": 100,
        "current_mana": 50, "current_energy": 50, "current_stamina": 50,
    }

    return {
        "main.get_redis_client": AsyncMock(return_value=mock_redis),
        "main.save_state": AsyncMock(),
        "main.state_key": MagicMock(return_value="battle:1:state"),
        "main.write_turn": AsyncMock(),
        "main.finish_battle": AsyncMock(),
        "main.get_battle": AsyncMock(return_value=mock_battle),
        "main.load_state": AsyncMock(return_value=battle_state),
        "main.fetch_full_attributes": AsyncMock(return_value=attrs),
        "main.fetch_main_weapon": AsyncMock(return_value=None),
        "main.fetch_weapons": AsyncMock(return_value={"main_weapon": None, "additional_weapons": None}),
        "main.fetch_character_class_id": AsyncMock(return_value=1),
        "main.compute_damage_with_rolls": AsyncMock(return_value=damage_result),
        "main._distribute_pve_rewards": AsyncMock(return_value=None),
        "auth_http.requests.get": MagicMock(return_value=_mock_response(
            200, {"id": 5, "username": "player", "role": "user", "permissions": []}
        )),
        "main.save_log": mock_save_log,
        "main.character_has_skill": AsyncMock(return_value=True),
        "main.get_resolved_skill": AsyncMock(return_value=attack_rank),
    }


class _PatchContext:
    """Context manager that applies all patches from a dict."""

    def __init__(self, patches_dict):
        self._patchers = []
        self.mocks = {}
        for target, mock_val in patches_dict.items():
            if isinstance(mock_val, AsyncMock) or isinstance(mock_val, MagicMock):
                p = patch(target, mock_val)
            else:
                p = patch(target)
            self._patchers.append((target, p))

    def __enter__(self):
        for target, p in self._patchers:
            self.mocks[target] = p.start()
        return self

    def __exit__(self, *args):
        for _, p in self._patchers:
            p.stop()


def _run_action(patches_dict, payload=None):
    """Apply patches, send action request, return response."""
    if payload is None:
        payload = ACTION_PAYLOAD

    mock_db = _make_mock_db({10: 5, 20: 6})

    async def _fake_get_db():
        yield mock_db

    with _PatchContext(patches_dict) as ctx:
        app.dependency_overrides[get_db] = _fake_get_db
        try:
            with TestClient(app) as client:
                response = client.post(
                    "/battles/1/action",
                    json=payload,
                    headers={"Authorization": "Bearer fake-token"},
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
    return response, ctx


# ══════════════════════════════════════════════════════════════════════════════
# Test Group 1: HP<=0 ends battle (Task #1)
# ══════════════════════════════════════════════════════════════════════════════


class TestBattleEndsOnHpZero:
    """Verify that when a participant's HP drops to 0 or below,
    the battle finishes with battle_finished=True and winner_team set."""

    def test_hp_zero_finishes_battle(self):
        """When defender HP drops to 0, response includes battle_finished=True."""
        state = _make_battle_state(hp_p1=100, hp_p2=5)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 10, "chance": 100}
            ],
            "effects": [],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(10.0, {"damage_type": "physical", "final": 10.0}),
        )
        response, ctx = _run_action(patches)
        assert response.status_code == 200
        data = response.json()
        assert data["battle_finished"] is True
        assert data["winner_team"] == 0  # attacker's team

    def test_hp_negative_finishes_battle(self):
        """When defender HP drops below 0 (overkill), battle still finishes."""
        state = _make_battle_state(hp_p1=100, hp_p2=3)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 10, "chance": 100}
            ],
            "effects": [],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(50.0, {"damage_type": "physical", "final": 50.0}),
        )
        response, _ = _run_action(patches)
        assert response.status_code == 200
        data = response.json()
        assert data["battle_finished"] is True
        assert data["winner_team"] == 0

    def test_finished_battle_returns_400(self):
        """Attempting an action on a finished battle returns 400."""
        state = _make_battle_state()
        attack_rank = {
            "id": 1, "damage_entries": [], "effects": [],
            "cooldown": 0, "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(
            state, attack_rank, battle_finished_in_db=True,
        )
        response, _ = _run_action(patches)
        assert response.status_code == 400

    def test_no_damage_no_finish(self):
        """When HP stays above 0, battle continues (battle_finished is None)."""
        state = _make_battle_state(hp_p1=100, hp_p2=100)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 5, "chance": 100}
            ],
            "effects": [],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )
        response, _ = _run_action(patches)
        assert response.status_code == 200
        data = response.json()
        assert data.get("battle_finished") is None
        assert data.get("winner_team") is None

    def test_participant_defeated_event_in_events(self):
        """When battle finishes, events list includes 'participant_defeated'
        and 'battle_finished' events."""
        state = _make_battle_state(hp_p1=100, hp_p2=1)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 5, "chance": 100}
            ],
            "effects": [],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )
        response, _ = _run_action(patches)
        assert response.status_code == 200
        events = response.json()["events"]
        event_types = [e["event"] for e in events]
        assert "participant_defeated" in event_types
        assert "battle_finished" in event_types


# ══════════════════════════════════════════════════════════════════════════════
# Test Group 2: Cooldown decrement (Task #2)
# ══════════════════════════════════════════════════════════════════════════════


class TestCooldownDecrement:
    """decrement_cooldowns ticks ONLY the given participant's cooldowns
    (own-turn semantics) and removes them when they reach 0."""

    def test_cooldowns_decrement_by_one(self):
        """One call reduces the acting participant's values by 1; others untouched."""
        state = _make_battle_state(
            cooldowns_p1={"10": 3, "20": 1},
            cooldowns_p2={"30": 2},
        )
        decrement_cooldowns(state, 1)

        assert state["participants"]["1"]["cooldowns"]["10"] == 2
        assert "20" not in state["participants"]["1"]["cooldowns"]
        # The other participant's cooldown does not tick on p1's turn.
        assert state["participants"]["2"]["cooldowns"]["30"] == 2

    def test_cooldowns_removed_at_zero(self):
        """Cooldowns reaching 0 are removed from the dict entirely."""
        state = _make_battle_state(
            cooldowns_p1={"10": 1, "20": 1},
        )
        decrement_cooldowns(state, 1)
        assert state["participants"]["1"]["cooldowns"] == {}

    def test_multiple_decrements(self):
        """Successive calls correctly decrement each time."""
        state = _make_battle_state(cooldowns_p1={"10": 3})

        decrement_cooldowns(state, 1)
        assert state["participants"]["1"]["cooldowns"]["10"] == 2

        decrement_cooldowns(state, 1)
        assert state["participants"]["1"]["cooldowns"]["10"] == 1

        decrement_cooldowns(state, 1)
        assert state["participants"]["1"]["cooldowns"] == {}

    def test_empty_cooldowns_no_error(self):
        """Decrementing with no cooldowns does not raise."""
        state = _make_battle_state()
        decrement_cooldowns(state, 1)
        decrement_cooldowns(state, 2)
        assert state["participants"]["1"]["cooldowns"] == {}
        assert state["participants"]["2"]["cooldowns"] == {}

    def test_unknown_participant_is_noop(self):
        state = _make_battle_state(cooldowns_p1={"10": 2})
        decrement_cooldowns(state, 999)
        assert state["participants"]["1"]["cooldowns"] == {"10": 2}

    def test_set_cooldown_then_decrement(self):
        """set_cooldown + decrement_cooldowns work together."""
        state = _make_battle_state()
        set_cooldown(state, 1, 42, 2)
        assert state["participants"]["1"]["cooldowns"]["42"] == 2

        decrement_cooldowns(state, 2)  # opponent's turn: no tick
        assert state["participants"]["1"]["cooldowns"]["42"] == 2

        decrement_cooldowns(state, 1)
        assert state["participants"]["1"]["cooldowns"]["42"] == 1

        decrement_cooldowns(state, 1)
        assert "42" not in state["participants"]["1"]["cooldowns"]

    def test_skill_on_cooldown_returns_400(self):
        """Using a skill that is on cooldown returns HTTP 400."""
        # Skill 1 has 2 own turns of cooldown left: this turn is blocked
        # (the check reads the value before the own-turn tick).
        state = _make_battle_state(cooldowns_p1={"1": 2})
        attack_rank = {
            "id": 1,
            "damage_entries": [],
            "effects": [],
            "cooldown": 2,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        patches = _build_common_patches(state, attack_rank)
        response, _ = _run_action(patches)
        assert response.status_code == 400
        assert "перезарядке" in response.json()["detail"].lower()


# ══════════════════════════════════════════════════════════════════════════════
# Test Group 3: Enemy effects not duplicated (Task #3)
# ══════════════════════════════════════════════════════════════════════════════


class TestEffectsNotDuplicated:
    """Verify that enemy effects from attack skills are applied exactly
    once per turn, not duplicated."""

    def test_attack_enemy_effects_applied_once(self):
        """Enemy effects from attack rank are applied exactly once."""
        state = _make_battle_state(hp_p1=100, hp_p2=100)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 5, "chance": 100}
            ],
            "effects": [
                {
                    "effect_name": "Buff:fire",
                    "attribute_key": None,
                    "magnitude": 10,
                    "duration": 3,
                    "target_side": "enemy",
                }
            ],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }

        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )

        # Patch apply_new_effects on main module (where it was imported)
        mock_apply = MagicMock()
        patches["main.apply_new_effects"] = mock_apply

        response, _ = _run_action(patches)
        assert response.status_code == 200

        # apply_new_effects should be called exactly once for the defender
        # from the attack enemy effects
        enemy_effect_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 2  # pid=2 (defender)
        ]
        assert len(enemy_effect_calls) == 1, (
            f"Expected exactly 1 apply_new_effects call for defender, "
            f"got {len(enemy_effect_calls)}"
        )

        events = response.json()["events"]
        attack_effect_events = [
            e for e in events
            if e.get("event") == "apply_effects"
            and e.get("kind") == "attack"
        ]
        assert len(attack_effect_events) == 1, (
            f"Expected exactly 1 apply_effects(attack) event, "
            f"got {len(attack_effect_events)}"
        )

    def test_support_and_attack_effects_each_once(self):
        """When using both support and attack with enemy effects,
        each applies exactly once."""
        state = _make_battle_state(hp_p1=100, hp_p2=100)

        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 5, "chance": 100}
            ],
            "effects": [
                {
                    "effect_name": "Buff:fire",
                    "attribute_key": None,
                    "magnitude": 10,
                    "duration": 3,
                    "target_side": "enemy",
                }
            ],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        support_rank = {
            "id": 2,
            "effects": [
                {
                    "effect_name": "Resist:physical",
                    "attribute_key": None,
                    "magnitude": -5,
                    "duration": 2,
                    "target_side": "enemy",
                }
            ],
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }

        async def _get_resolved_skill_side_effect(skill_id, character_id=None):
            if skill_id == 1:
                return attack_rank
            elif skill_id == 2:
                return support_rank
            return {}

        mock_apply = MagicMock()

        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )
        # Override get_resolved_skill to return different ranks
        patches["main.get_resolved_skill"] = AsyncMock(side_effect=_get_resolved_skill_side_effect)
        patches["main.character_has_skill"] = AsyncMock(return_value=True)
        patches["main.apply_new_effects"] = mock_apply

        payload = {
            "participant_id": 1,
            "skills": {
                "attack_skill_id": 1,
                "defense_skill_id": None,
                "support_skill_id": 2,
                "item_id": None,
            },
        }

        response, _ = _run_action(patches, payload=payload)
        assert response.status_code == 200

        # Calls on defender (pid=2): once from support, once from attack
        enemy_effect_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 2
        ]
        assert len(enemy_effect_calls) == 2, (
            f"Expected 2 apply_new_effects calls on defender "
            f"(support + attack), got {len(enemy_effect_calls)}"
        )

        events = response.json()["events"]
        apply_events = [
            e for e in events if e.get("event") == "apply_effects"
        ]
        kinds = [e["kind"] for e in apply_events]
        assert kinds.count("attack") == 1
        assert kinds.count("support") == 1

    def test_no_effects_no_apply_call(self):
        """When attack rank has no effects, apply_new_effects is not called
        for the defender."""
        state = _make_battle_state(hp_p1=100, hp_p2=100)
        attack_rank = {
            "id": 1,
            "damage_entries": [
                {"damage_type": "physical", "amount": 5, "chance": 100}
            ],
            "effects": [],  # No effects
            "cooldown": 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }
        mock_apply = MagicMock()

        patches = _build_common_patches(
            state, attack_rank,
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )
        patches["main.apply_new_effects"] = mock_apply

        response, _ = _run_action(patches)
        assert response.status_code == 200

        enemy_effect_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 2
        ]
        assert len(enemy_effect_calls) == 0


# ══════════════════════════════════════════════════════════════════════════════
# Test Group 4: Group battles — targeting, team win condition, dead-skip (Phase 1)
# ══════════════════════════════════════════════════════════════════════════════


def _make_group_state(specs, next_actor=1, turn_order=None):
    """Build a battle state for N participants.

    specs: list of (participant_id, character_id, team, hp).
    Actor in these tests is participant 1 / character 10 (owned by user 5,
    matching the mocked auth identity).
    """
    participants = {}
    order = []
    for pid, cid, team, hp in specs:
        participants[str(pid)] = {
            "character_id": cid, "team": team, "hp": hp,
            "mana": 50, "energy": 50, "stamina": 50,
            "max_hp": 100, "max_mana": 100, "max_energy": 100, "max_stamina": 100,
            "cooldowns": {}, "fast_slots": [],
        }
        order.append(pid)
    return {
        "turn_number": 1, "next_actor": next_actor, "first_actor": 1,
        "turn_order": turn_order or order, "total_turns": 0, "last_turn": None,
        "deadline_at": "2026-01-01T00:00:00",
        "participants": participants, "active_effects": {},
    }


def _attack_rank(amount=10):
    return {
        "id": 1,
        "damage_entries": [{"damage_type": "physical", "amount": amount, "chance": 100}],
        "effects": [],
        "cooldown": 0,
        "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
    }


def _attack_payload(target_id=None):
    payload = {
        "participant_id": 1,
        "skills": {
            "attack_skill_id": 1, "defense_skill_id": None,
            "support_skill_id": None, "item_id": None,
        },
    }
    if target_id is not None:
        payload["target_id"] = target_id
    return payload


class TestGroupTargeting:
    """target_id resolution: explicit/auto target, ally/dead/missing guards."""

    def test_explicit_target_takes_the_hit(self):
        # team0: p1. team1: p2, p3 — both full HP. Attack p3 explicitly.
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 100), (3, 30, 1, 100)])
        patches = _build_common_patches(
            state, _attack_rank(10),
            damage_result=(10.0, {"damage_type": "physical", "final": 10.0}),
        )
        response, _ = _run_action(patches, _attack_payload(target_id=3))
        assert response.status_code == 200
        dmg = [e for e in response.json()["events"] if e["event"] == "damage"]
        assert dmg and dmg[0]["target"] == 3
        assert response.json().get("battle_finished") is None  # p2 still alive

    def test_auto_target_when_omitted(self):
        # Backward compat: no target_id -> first alive enemy is hit.
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(
            state, _attack_rank(10),
            damage_result=(10.0, {"damage_type": "physical", "final": 10.0}),
        )
        response, _ = _run_action(patches, _attack_payload())
        assert response.status_code == 200
        dmg = [e for e in response.json()["events"] if e["event"] == "damage"]
        assert dmg and dmg[0]["target"] == 2

    def test_cannot_target_ally(self):
        state = _make_group_state([(1, 10, 0, 100), (4, 40, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        response, _ = _run_action(patches, _attack_payload(target_id=4))
        assert response.status_code == 400
        assert "союзник" in response.json()["detail"].lower()

    def test_cannot_target_dead(self):
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 0), (3, 30, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        response, _ = _run_action(patches, _attack_payload(target_id=2))
        assert response.status_code == 400
        assert "поверж" in response.json()["detail"].lower()

    def test_unknown_target_rejected(self):
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        response, _ = _run_action(patches, _attack_payload(target_id=999))
        assert response.status_code == 400
        assert "не найдена" in response.json()["detail"].lower()


class TestTeamWinCondition:
    """Battle ends only when an entire team is down."""

    def test_killing_one_of_two_enemies_continues(self):
        # team1 has p2 (about to die) and p3 (healthy) -> battle goes on.
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 5), (3, 30, 1, 100)])
        patches = _build_common_patches(
            state, _attack_rank(10),
            damage_result=(10.0, {"damage_type": "physical", "final": 10.0}),
        )
        response, _ = _run_action(patches, _attack_payload(target_id=2))
        assert response.status_code == 200
        data = response.json()
        assert data.get("battle_finished") is None
        defeated = [e for e in data["events"] if e["event"] == "participant_defeated"]
        assert defeated and defeated[0]["who"] == 2

    def test_killing_last_enemy_finishes_with_team_winner(self):
        state = _make_group_state([(1, 10, 0, 100), (2, 20, 1, 5)])
        patches = _build_common_patches(
            state, _attack_rank(10),
            damage_result=(10.0, {"damage_type": "physical", "final": 10.0}),
        )
        response, _ = _run_action(patches, _attack_payload(target_id=2))
        assert response.status_code == 200
        data = response.json()
        assert data["battle_finished"] is True
        assert data["winner_team"] == 0


class TestDeadSkip:
    """The dead never become the next actor."""

    def test_next_actor_skips_dead(self):
        # order [1,2,3]; p2 already dead. After p1 acts, next alive is p3.
        state = _make_group_state(
            [(1, 10, 0, 100), (2, 20, 1, 0), (3, 30, 1, 100)],
            turn_order=[1, 2, 3],
        )
        patches = _build_common_patches(
            state, _attack_rank(5),
            damage_result=(5.0, {"damage_type": "physical", "final": 5.0}),
        )
        response, _ = _run_action(patches, _attack_payload(target_id=3))
        assert response.status_code == 200
        assert response.json()["next_actor"] == 3


class TestAllyTargeting:
    """FEAT-143: support/defense/attack effects with target_side 'ally' apply to
    the chosen teammate (self allowed / default)."""

    _SUPPORT_ALLY_RANK = {
        "id": 1,
        "damage_entries": [],
        "cooldown": 0,
        "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        "effects": [{
            "target_side": "ally", "effect_type": "buff",
            "attribute": "strength", "amount": 5, "duration": 2, "chance": 100,
        }],
    }

    @staticmethod
    def _support_payload(ally_target_id=None):
        p = {
            "participant_id": 1,
            "skills": {
                "attack_skill_id": None, "defense_skill_id": None,
                "support_skill_id": 1, "item_id": None,
            },
            "target_id": 2,  # enemy still resolved for the offensive side
        }
        if ally_target_id is not None:
            p["ally_target_id"] = ally_target_id
        return p

    def test_ally_effect_applies_to_chosen_teammate(self):
        # team0: p1 (actor), p4 (ally). team1: p2 (enemy). Buff p4.
        state = _make_group_state([(1, 10, 0, 100), (4, 40, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        patches["main.get_resolved_skill"] = AsyncMock(return_value=self._SUPPORT_ALLY_RANK)
        mock_apply = MagicMock()
        patches["main.apply_new_effects"] = mock_apply
        response, _ = _run_action(patches, self._support_payload(ally_target_id=4))
        assert response.status_code == 200
        ally_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 4 and c[0][2] and c[0][2][0].get("target_side") == "ally"
        ]
        assert len(ally_calls) == 1

    def test_ally_effect_defaults_to_self_when_no_target(self):
        state = _make_group_state([(1, 10, 0, 100), (4, 40, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        patches["main.get_resolved_skill"] = AsyncMock(return_value=self._SUPPORT_ALLY_RANK)
        mock_apply = MagicMock()
        patches["main.apply_new_effects"] = mock_apply
        response, _ = _run_action(patches, self._support_payload())  # no ally_target_id
        assert response.status_code == 200
        self_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 1 and c[0][2] and c[0][2][0].get("target_side") == "ally"
        ]
        assert len(self_calls) == 1

    def test_ally_effect_falls_back_to_self_for_enemy_target(self):
        # Passing an enemy as ally_target_id is rejected -> falls back to self.
        state = _make_group_state([(1, 10, 0, 100), (4, 40, 0, 100), (2, 20, 1, 100)])
        patches = _build_common_patches(state, _attack_rank())
        patches["main.get_resolved_skill"] = AsyncMock(return_value=self._SUPPORT_ALLY_RANK)
        mock_apply = MagicMock()
        patches["main.apply_new_effects"] = mock_apply
        response, _ = _run_action(patches, self._support_payload(ally_target_id=2))
        assert response.status_code == 200
        self_calls = [c for c in mock_apply.call_args_list if c[0][1] == 1]
        enemy_ally_calls = [
            c for c in mock_apply.call_args_list
            if c[0][1] == 2 and c[0][2] and c[0][2][0].get("target_side") == "ally"
        ]
        assert len(self_calls) >= 1 and len(enemy_ally_calls) == 0

    _SUPPORT_ALL_ALLIES_RANK = {
        "id": 1,
        "damage_entries": [],
        "cooldown": 0,
        "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        "effects": [{
            "target_side": "all_allies", "effect_type": "buff",
            "attribute": "strength", "amount": 5, "duration": 2, "chance": 100,
        }],
    }

    def test_all_allies_effect_hits_every_living_teammate(self):
        # team0: p1 (actor), p4 (alive ally), p5 (DEAD ally). team1: p2 (enemy).
        state = _make_group_state(
            [(1, 10, 0, 100), (4, 40, 0, 100), (5, 50, 0, 0), (2, 20, 1, 100)]
        )
        patches = _build_common_patches(state, _attack_rank())
        patches["main.get_resolved_skill"] = AsyncMock(return_value=self._SUPPORT_ALL_ALLIES_RANK)
        mock_apply = MagicMock()
        patches["main.apply_new_effects"] = mock_apply
        response, _ = _run_action(patches, self._support_payload())
        assert response.status_code == 200
        targeted = {
            c[0][1] for c in mock_apply.call_args_list
            if c[0][2] and c[0][2][0].get("target_side") == "all_allies"
        }
        # self + alive ally only; dead teammate and enemy excluded
        assert targeted == {1, 4}


# ══════════════════════════════════════════════════════════════════════════════
# Party group mob-attack (FEAT-144 Ф3)
# ══════════════════════════════════════════════════════════════════════════════

def _httpx_active_members(data):
    """Mock main.httpx.AsyncClient so the active-members GET returns `data`."""
    resp = MagicMock()
    resp.status_code = 200
    resp.json = MagicMock(return_value=data)
    client = AsyncMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.get = AsyncMock(return_value=resp)
    return MagicMock(return_value=client)


def _run_party_mob_attack(active_members_data, payload):
    patches = {
        "auth_http.requests.get": MagicMock(return_value=_mock_response(
            200, {"id": 5, "username": "p", "role": "user", "permissions": []})),
        "main._get_character_info": AsyncMock(return_value={
            "user_id": 5, "current_location_id": 100, "character_id": 5}),
        "main.httpx.AsyncClient": _httpx_active_members(active_members_data),
    }
    async def _fake_get_db():
        yield AsyncMock()
    with _PatchContext(patches):
        app.dependency_overrides[get_db] = _fake_get_db
        try:
            with TestClient(app) as client:
                return client.post(
                    "/battles/party/mob-attack", json=payload,
                    headers={"Authorization": "Bearer x"},
                )
        finally:
            app.dependency_overrides.pop(get_db, None)


class TestPartyMobAttack:
    _PAYLOAD = {"leader_character_id": 5, "mob_character_id": 99}

    def test_not_in_party_rejected(self):
        r = _run_party_mob_attack({"party_id": None, "member_character_ids": []}, self._PAYLOAD)
        assert r.status_code == 400
        assert "отряд" in r.json()["detail"].lower()

    def test_no_squadmates_here_rejected(self):
        # In a party but no co-located members available → nothing to group with.
        data = {"party_id": 1, "leader_character_id": 5, "member_character_ids": []}
        r = _run_party_mob_attack(data, self._PAYLOAD)
        assert r.status_code == 400
        assert "соотрядц" in r.json()["detail"].lower()


# ══════════════════════════════════════════════════════════════════════════════
# Party-vs-party PvP roster (FEAT-144 Ф4)
# ══════════════════════════════════════════════════════════════════════════════

class TestPvpSideRoster:
    @pytest.mark.asyncio
    async def test_solo_when_not_a_party_leader(self):
        data = {"party_id": 1, "leader_character_id": 99, "member_character_ids": [5, 6]}
        with patch("main._party_active_members_data", AsyncMock(return_value=data)):
            roster = await main._pvp_side_roster(None, 5, 100)
        assert roster == [5]  # char 5 isn't the leader → fights solo

    @pytest.mark.asyncio
    async def test_solo_when_no_party(self):
        with patch("main._party_active_members_data", AsyncMock(return_value={})):
            roster = await main._pvp_side_roster(None, 5, 100)
        assert roster == [5]

    @pytest.mark.asyncio
    async def test_leader_brings_available_squad(self):
        data = {"party_id": 1, "leader_character_id": 5, "member_character_ids": [5, 6, 7]}
        with patch("main._party_active_members_data", AsyncMock(return_value=data)), \
             patch("main._filter_available", AsyncMock(return_value=[6, 7])):
            roster = await main._pvp_side_roster(None, 5, 100)
        assert roster == [5, 6, 7]  # leader + co-located available mates


# ══════════════════════════════════════════════════════════════════════════════
# Mob-attack combat gate (FEAT-145)
# ══════════════════════════════════════════════════════════════════════════════

class TestMobAttackGate:
    def _run(self, patches, payload):
        async def _fake_get_db():
            yield AsyncMock()
        with _PatchContext(patches):
            app.dependency_overrides[get_db] = _fake_get_db
            try:
                with TestClient(app) as client:
                    return client.post("/battles/mob-attack", json=payload,
                                       headers={"Authorization": "Bearer x"})
            finally:
                app.dependency_overrides.pop(get_db, None)

    def test_attack_rejected_without_combat_gate(self):
        patches = {
            "auth_http.requests.get": MagicMock(return_value=_mock_response(
                200, {"id": 5, "username": "p", "role": "user", "permissions": []})),
            "main._get_character_info": AsyncMock(return_value={
                "user_id": 5, "current_location_id": 100, "character_id": 5}),
            "main._validate_location_mob": AsyncMock(return_value=None),
            "main.get_active_battle_for_character": AsyncMock(return_value=None),
            "main._consume_combat_gate": AsyncMock(return_value=False),
        }
        r = self._run(patches, {"character_id": 5, "mob_character_id": 99})
        assert r.status_code == 403
        assert "боевой пост" in r.json()["detail"].lower()


# ══════════════════════════════════════════════════════════════════════════════
# Forced PvP gate + admin request (FEAT-145 §7)
# ══════════════════════════════════════════════════════════════════════════════

class TestForcedPvpGate:
    def _run(self, patches, payload):
        mock_db = _make_mock_db()
        async def _fake_get_db():
            yield mock_db
        with _PatchContext(patches):
            app.dependency_overrides[get_db] = _fake_get_db
            try:
                with TestClient(app) as client:
                    return client.post("/battles/pvp/forced-request", json=payload,
                                       headers={"Authorization": "Bearer x"})
            finally:
                app.dependency_overrides.pop(get_db, None)

    def test_forced_request_rejected_without_pvp_gate(self):
        async def _ginfo(db, cid):
            return {"user_id": 5 if cid == 5 else 999,
                    "current_location_id": 100, "character_id": cid}
        patches = {
            "auth_http.requests.get": MagicMock(return_value=_mock_response(
                200, {"id": 5, "username": "p", "role": "user", "permissions": []})),
            "main._get_character_info": AsyncMock(side_effect=_ginfo),
            "main.get_active_battle_for_character": AsyncMock(return_value=None),
            "main._consume_pvp_gate": AsyncMock(return_value=False),
        }
        r = self._run(patches, {"attacker_character_id": 5, "victim_character_id": 99})
        assert r.status_code == 403
        # FEAT-237 stage 3: the message names the composer action
        assert r.json()["detail"] == "Нужен пост с действием «Нападение на игрока» с этим персонажем"


# ══════════════════════════════════════════════════════════════════════════════
# FEAT-146 — AoE attack target resolution
# ══════════════════════════════════════════════════════════════════════════════
class TestAoeTargets:
    def test_single(self):
        assert main.resolve_aoe_targets("single", 1, [1, 2, 3]) == [(1, 1.0)]

    def test_all_hits_everyone_with_falloff(self):
        r = main.resolve_aoe_targets("all", 2, [1, 2, 3], falloff_pct=50)
        assert r[0] == (2, 1.0)                      # primary full
        assert {p for p, _ in r} == {1, 2, 3}
        assert all(m == 0.5 for p, m in r if p != 2)  # others at falloff

    def test_splash_hits_both_neighbours(self):
        r = main.resolve_aoe_targets("splash", 2, [1, 2, 3], falloff_pct=50)
        assert (2, 1.0) in r and (1, 0.5) in r and (3, 0.5) in r
        assert len(r) == 3

    def test_splash_at_edge_hits_one_neighbour(self):
        r = main.resolve_aoe_targets("splash", 1, [1, 2, 3], falloff_pct=40)
        assert (1, 1.0) in r and (2, 0.4) in r
        assert len(r) == 2

    def test_cleave_hits_next_only(self):
        r = main.resolve_aoe_targets("cleave", 1, [1, 2, 3])
        assert (1, 1.0) in r and (2, 0.5) in r
        assert len(r) == 2

    def test_random_n_capped(self):
        r = main.resolve_aoe_targets("random_n", 1, [1, 2, 3, 4], falloff_pct=50, max_targets=3)
        assert r[0] == (1, 1.0)
        assert len(r) == 3                            # primary + 2 random
        assert all(m == 0.5 for p, m in r if p != 1)
        assert all(p in {1, 2, 3, 4} for p, _ in r)

    def test_falls_back_to_single_when_alone(self):
        assert main.resolve_aoe_targets("all", 1, [1]) == [(1, 1.0)]


# ══════════════════════════════════════════════════════════════════════════════
# Own-turn cooldowns: CD N = exactly N following OWN turns blocked,
# available on the (N+1)-th, independent of the number of fighters.
# ══════════════════════════════════════════════════════════════════════════════

def _cd_state(pids):
    return {"participants": {str(p): {"cooldowns": {}} for p in pids}}


def _ready(state, pid, sid):
    return state["participants"][str(pid)]["cooldowns"].get(str(sid), 0) <= 0


def _own_turn(state, pid, use=None):
    """Mirror _make_action_core's order: check -> own tick -> set_cooldown.

    use: (skill_id, cooldown) or None. Returns False if the skill was on
    cooldown (the action is rejected and nothing changes), True otherwise.
    """
    if use is not None and not _ready(state, pid, use[0]):
        return False
    decrement_cooldowns(state, pid)
    if use is not None and use[1]:
        set_cooldown(state, pid, use[0], use[1])
    return True


def _round(state, order, actor, use=None):
    """One full round over `order`; only `actor` tries to use the skill.
    A rejected attempt is retried without it (the own turn still happens)."""
    result = None
    for pid in order:
        if pid == actor:
            result = _own_turn(state, pid, use)
            if not result:
                _own_turn(state, pid)
        else:
            _own_turn(state, pid)
    return result


class TestOwnTurnCooldownSemantics:

    @pytest.mark.parametrize("order", [[1, 2], [1, 2, 3, 4], [1, 4, 2, 5, 3, 6]])
    def test_cd3_blocks_three_own_turns_any_roster(self, order):
        """1v1, 1v3 and 3v3 interleaved: used on own turn 1 with CD 3 ->
        blocked on own turns 2, 3, 4 -> usable on own turn 5."""
        state = _cd_state(order)
        skill = (7, 3)
        assert _round(state, order, 1, skill) is True            # own turn 1
        for own_turn in (2, 3, 4):
            assert _round(state, order, 1, skill) is False, own_turn
        assert _round(state, order, 1, skill) is True             # own turn 5

    def test_other_participants_turns_do_not_tick(self):
        state = _cd_state([1, 2, 3, 4])
        _own_turn(state, 1, (7, 3))
        for pid in (2, 3, 4, 2, 3, 4):
            _own_turn(state, pid)
        assert state["participants"]["1"]["cooldowns"] == {"7": 3}

    def test_teammates_tick_independently_in_3v3(self):
        order = [1, 4, 2, 5, 3, 6]
        state = _cd_state(order)
        _own_turn(state, 1, (7, 2))
        _own_turn(state, 4)
        _own_turn(state, 2, (7, 2))  # teammate uses the same skill id
        assert state["participants"]["1"]["cooldowns"] == {"7": 2}
        assert state["participants"]["2"]["cooldowns"] == {"7": 2}
        _own_turn(state, 5)
        _own_turn(state, 3)
        _own_turn(state, 6)
        _own_turn(state, 1)
        assert state["participants"]["1"]["cooldowns"] == {"7": 1}
        assert state["participants"]["2"]["cooldowns"] == {"7": 2}

    def test_newly_used_skill_not_decremented_same_turn(self):
        state = _cd_state([1, 2])
        # An older cooldown ticks, the skill used now keeps its full value.
        state["participants"]["1"]["cooldowns"] = {"5": 2}
        _own_turn(state, 1, (7, 3))
        assert state["participants"]["1"]["cooldowns"] == {"5": 1, "7": 3}

    def test_cd0_is_always_available(self):
        state = _cd_state([1, 2])
        for _ in range(3):
            assert _round(state, [1, 2], 1, (7, 0)) is True
        assert state["participants"]["1"]["cooldowns"] == {}

    def test_cd1_blocks_exactly_the_next_own_turn(self):
        order = [1, 2, 3]
        state = _cd_state(order)
        assert _round(state, order, 1, (7, 1)) is True
        assert _round(state, order, 1, (7, 1)) is False
        assert _round(state, order, 1, (7, 1)) is True

    def test_turn_without_the_skill_still_counts(self):
        """A turn spent on other skills / stunned / skipped is an own turn."""
        state = _cd_state([1, 2])
        _own_turn(state, 1, (7, 2))
        _own_turn(state, 1)   # own turn 2: did something else (or stunned)
        assert not _ready(state, 1, 7)
        _own_turn(state, 1)   # own turn 3
        assert _ready(state, 1, 7)


class TestOwnTurnCooldownViaActionEndpoint:
    """End-to-end through POST /battles/{id}/action with the real engine
    helpers: the cooldown only ticks on the actor's own accepted turns."""

    CD_SKILL, FREE_SKILL = 1, 2

    def _rank(self, sid, _cid=None):
        return {
            "id": sid, "skill_id": sid,
            "damage_entries": [{"damage_type": "physical", "amount": 1, "chance": 100}],
            "effects": [],
            "cooldown": 3 if sid == self.CD_SKILL else 0,
            "cost_energy": 0, "cost_mana": 0, "cost_stamina": 0,
        }

    def _play(self, state, moves):
        """moves: list of (participant_id, skill_id). Returns status codes."""
        patches = _build_common_patches(
            state, self._rank(self.CD_SKILL),
            damage_result=(1.0, {"damage_type": "physical", "final": 1.0}),
        )
        patches["main.get_resolved_skill"] = AsyncMock(side_effect=self._rank)
        patches["main.decrement_cooldowns"] = MagicMock(side_effect=decrement_cooldowns)
        patches["main.set_cooldown"] = MagicMock(side_effect=set_cooldown)
        owners = {p["character_id"]: 5 for p in state["participants"].values()}
        mock_db = _make_mock_db(owners)

        async def _fake_get_db():
            yield mock_db

        codes = []
        with _PatchContext(patches):
            app.dependency_overrides[get_db] = _fake_get_db
            try:
                with TestClient(app) as client:
                    for pid, sid in moves:
                        r = client.post(
                            "/battles/1/action",
                            json={"participant_id": pid, "skills": {
                                "attack_skill_id": sid, "defense_skill_id": None,
                                "support_skill_id": None, "item_id": None}},
                            headers={"Authorization": "Bearer fake-token"},
                        )
                        codes.append((r.status_code, r.json()))
            finally:
                app.dependency_overrides.pop(get_db, None)
        return codes

    def test_1v3_cd3_blocked_three_own_turns(self):
        state = _make_group_state(
            [(1, 10, 0, 100), (2, 20, 1, 100), (3, 30, 1, 100), (4, 40, 1, 100)])
        F, C = self.FREE_SKILL, self.CD_SKILL
        enemies = [(2, F), (3, F), (4, F)]
        moves = [(1, C)] + enemies
        for _ in range(3):  # own turns 2..4: try CD skill (400), then act
            moves += [(1, C), (1, F)] + enemies
        moves += [(1, C)]   # own turn 5
        codes = self._play(state, moves)

        assert codes[0][0] == 200
        assert all(c == 200 for c, _ in codes[1:4])
        idx = 4
        for own_turn in (2, 3, 4):
            rejected, accepted = codes[idx], codes[idx + 1]
            assert rejected[0] == 400, (own_turn, rejected)
            assert "перезарядке" in rejected[1]["detail"].lower()
            assert accepted[0] == 200, (own_turn, accepted)
            idx += 5
        assert codes[idx][0] == 200, codes[idx]

    def test_rejected_cooldown_action_does_not_tick(self):
        state = _make_battle_state(cooldowns_p1={"1": 2})
        codes = self._play(state, [(1, self.CD_SKILL), (1, self.CD_SKILL)])
        assert [c for c, _ in codes] == [400, 400]
        assert state["participants"]["1"]["cooldowns"] == {"1": 2}

    def test_enemy_turns_leave_my_cooldown_untouched(self):
        state = _make_battle_state()
        codes = self._play(state, [(1, self.CD_SKILL), (2, self.FREE_SKILL)])
        assert [c for c, _ in codes] == [200, 200]
        assert state["participants"]["1"]["cooldowns"] == {"1": 3}
