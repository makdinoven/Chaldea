"""FEAT-277: «Урон по игрокам» — a worn-item bonus (character_attributes.pvp_damage_bonus, %) that multiplies the
damage a character deals to a PLAYER character (battle participant with `is_npc` False). Mobs and NPCs
(`characters.is_npc = 1`, both) never take it.

Kept out of battle_engine on purpose: test suites replace battle_engine with a mock.
"""
from typing import Any, Dict, Optional

PVP_BONUS_ATTR = "pvp_damage_bonus"
# Log key of a damage event the bonus touched (the % that was applied)
PVP_BONUS_LOG_KEY = "pvp_bonus_pct"


def bonus_pct(attacker_attr: Optional[Dict[str, Any]], target_state: Optional[Dict[str, Any]]) -> float:
    """The % to apply to a hit on `target_state`; 0.0 unless the target is explicitly a player (`is_npc` False —
    an old battle state without the flag gets no bonus) and the attacker has a positive bonus."""
    if not isinstance(target_state, dict) or target_state.get("is_npc") is not False:
        return 0.0
    if not isinstance(attacker_attr, dict):
        return 0.0
    try:
        pct = float(attacker_attr.get(PVP_BONUS_ATTR) or 0)
    except (TypeError, ValueError):
        return 0.0
    return pct if pct > 0 else 0.0


def apply(dealt: float, pct: float) -> float:
    """Multiplicative, after the normal damage calculation."""
    if pct <= 0 or dealt <= 0:
        return dealt
    return dealt * (1 + pct / 100.0)
