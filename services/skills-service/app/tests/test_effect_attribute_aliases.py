"""FEAT-270: aliases of one stat merge in a resolved skill.

The admin forms have written the same characteristic under two names
(`crit_chance` / `critical_hit_chance`, `dodge_chance` / `dodge`,
`crit_damage` / `critical_damage`). battle-service treats each pair as one
stat, so a perk that cuts a skill's crit chance must merge into the skill's
own crit effect, not stand beside it as a second one.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

import crud  # noqa: E402


def _stat(key, magnitude, duration=2, side="self"):
    return {"effect_name": "StatModifier", "target_side": side, "attribute_key": key,
            "magnitude": magnitude, "duration": duration, "chance": 100,
            "secondary_magnitude": None}


class TestAttributeAliasesMerge:

    @pytest.mark.parametrize("base_key, perk_key", [
        ("crit_chance", "critical_hit_chance"),
        ("critical_hit_chance", "crit_chance"),
        ("dodge_chance", "dodge"),
        ("crit_damage", "critical_damage"),
    ])
    def test_aliases_merge_into_one_effect(self, base_key, perk_key):
        merged = crud._merge_resolved_effects([_stat(base_key, 10, 2), _stat(perk_key, -10, 0)])
        assert len(merged) == 1
        assert merged[0]["magnitude"] == 0
        assert merged[0]["duration"] == 2
        # The merged effect keeps the first row's spelling.
        assert merged[0]["attribute_key"] == base_key

    def test_skill_56_case(self):
        """«Лёгкое тело»: +10 crit for 2 turns, a perk −10, another +5 for 2 turns."""
        merged = crud._merge_resolved_effects([
            _stat("crit_chance", 10, 2),
            _stat("dodge_chance", 20, 2),
            _stat("critical_hit_chance", -10, 0),
            _stat("critical_hit_chance", 5, 2),
        ])
        crit = [e for e in merged if crud._canonical_attribute(e["attribute_key"]) == "critical_hit_chance"]
        assert len(crit) == 1
        assert crit[0]["magnitude"] == 5
        assert len(merged) == 2

    def test_different_stats_stay_apart(self):
        merged = crud._merge_resolved_effects([_stat("crit_chance", 10), _stat("crit_damage", 5)])
        assert len(merged) == 2

    def test_different_sides_stay_apart(self):
        merged = crud._merge_resolved_effects([_stat("crit_chance", 10), _stat("critical_hit_chance", 5, side="enemy")])
        assert len(merged) == 2

    def test_unknown_key_unchanged(self):
        merged = crud._merge_resolved_effects([_stat("hp", 10), _stat("hp", 5)])
        assert len(merged) == 1
        assert merged[0]["magnitude"] == 15
