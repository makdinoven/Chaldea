"""FEAT-277: «Урон по игрокам» (character_attributes.pvp_damage_bonus, %) — multiplies the damage a character deals
to a PLAYER character, after the normal calculation; mobs and NPCs (`is_npc` True) never take it.

Unit tests of `pvp_bonus` plus end-to-end turns through the real `POST /battles/{id}/action` (the FEAT-189 harness).
"""
import pytest

import pvp_bonus
from tests.test_passives_wave1_integration import ATT, CHAR, DEF, RAW, _duel, _pl, _run, _skill


class TestBonusPct:
    def test_player_target_gets_the_bonus(self):
        assert pvp_bonus.bonus_pct({"pvp_damage_bonus": 15}, {"is_npc": False}) == 15.0

    @pytest.mark.parametrize("target", [{"is_npc": True}, {}, {"is_npc": None}, None, "x"])
    def test_mob_npc_or_unknown_target_gets_nothing(self, target):
        assert pvp_bonus.bonus_pct({"pvp_damage_bonus": 15}, target) == 0.0

    @pytest.mark.parametrize("attrs", [None, {}, {"pvp_damage_bonus": 0}, {"pvp_damage_bonus": -5},
                                       {"pvp_damage_bonus": None}, {"pvp_damage_bonus": "abc"}])
    def test_no_positive_bonus_gets_nothing(self, attrs):
        assert pvp_bonus.bonus_pct(attrs, {"is_npc": False}) == 0.0

    def test_apply_is_multiplicative(self):
        assert pvp_bonus.apply(40.0, 25.0) == pytest.approx(50.0)

    @pytest.mark.parametrize("dealt,pct", [(0.0, 25.0), (40.0, 0.0), (-3.0, 25.0)])
    def test_apply_leaves_zero_cases(self, dealt, pct):
        assert pvp_bonus.apply(dealt, pct) == dealt


def _attack(de_npc, bonus):
    state = _duel(att={"mana": 50}, de={"is_npc": de_npc})
    return _run(state, _pl(attack=1), skills={1: _skill()}, attrs={CHAR[ATT]: {"pvp_damage_bonus": bonus}})


class TestInBattle:
    def test_player_target_takes_more(self):
        r = _attack(False, 20)
        ev, = r.dmg
        assert ev["final"] == pytest.approx(RAW * 1.2)
        assert ev[pvp_bonus.PVP_BONUS_LOG_KEY] == 20
        assert r.hp(DEF) == pytest.approx(1000 - RAW * 1.2)

    def test_mob_or_npc_target_takes_the_normal_damage(self):
        r = _attack(True, 20)
        ev, = r.dmg
        assert ev["final"] == pytest.approx(RAW)
        assert pvp_bonus.PVP_BONUS_LOG_KEY not in ev

    def test_without_the_bonus_nothing_changes(self):
        r = _attack(False, 0)
        ev, = r.dmg
        assert ev["final"] == pytest.approx(RAW)
        assert pvp_bonus.PVP_BONUS_LOG_KEY not in ev
