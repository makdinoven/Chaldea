"""Small HTTP client to battle-service (FEAT-198 guard battles).

* :func:`create_guard_battle` — ``POST /battles/internal/guard`` (async; the encounter choice «драться»);
* :func:`get_battle_result`   — ``GET /battles/internal/{id}/result`` (sync; the law pass polls lost callbacks);
* :func:`create_caravan_raid_battle` — ``POST /battles/internal/caravan-raid`` (async; FEAT-211 raid start, B1);
* :func:`create_sea_raid_battle` — ``POST /battles/internal/sea-raid`` (async; FEAT-214 sea monsters on a deck);
* :func:`create_customs_battle` — ``POST /battles/internal/customs-fight`` (async; FEAT-216 customs / patrol fight);
* :func:`create_sea_boarding_battle` — ``POST /battles/internal/sea-boarding`` (async; FEAT-217 one boarding group).

Both send ``X-Internal-Token``. Errors are raised as :class:`BattleServiceError` (the caller decides what the player
sees); a 404 battle is reported as :data:`BATTLE_NOT_FOUND`.
"""

import logging
from typing import Optional

import httpx

from config import settings

logger = logging.getLogger("character-service.battle_client")

BATTLE_TIMEOUT_SECONDS = 10.0
BATTLE_NOT_FOUND = "not_found"


class BattleServiceError(Exception):
    """battle-service refused or could not answer. ``status_code`` is None on a transport failure."""

    def __init__(self, message: str, status_code: Optional[int] = None, detail=None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _base_url() -> str:
    return settings.BATTLE_SERVICE_URL.rstrip("/")


def _internal_headers() -> dict:
    # Imported lazily: auth_http reads the env var at import time and tests override the module attribute there.
    import auth_http
    return {"X-Internal-Token": auth_http.INTERNAL_SERVICE_TOKEN}


def _detail(response) -> object:
    try:
        return (response.json() or {}).get("detail")
    except Exception:
        return None


async def create_guard_battle(law_encounter_id: int, character_id: int, guard_npc_id: int) -> int:
    """Start the guard fight; returns ``battle_id``. Raises :class:`BattleServiceError`."""
    url = f"{_base_url()}/battles/internal/guard"
    payload = {"law_encounter_id": int(law_encounter_id), "character_id": int(character_id),
               "guard_npc_id": int(guard_npc_id)}
    try:
        async with httpx.AsyncClient(timeout=BATTLE_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error("guard battle create failed (encounter %s): %s", law_encounter_id, e)
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code >= 400:
        logger.warning("guard battle create refused (encounter %s): %s %s", law_encounter_id,
                       response.status_code, response.text[:200])
        raise BattleServiceError("guard battle refused", response.status_code, _detail(response))
    try:
        return int(response.json()["battle_id"])
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e


async def create_caravan_raid_battle(caravan_raid_id: int, caravan_id: int, leader_character_id: int, group: bool,
                                     guard_character_ids, location_id: int, escort_character_ids=()) -> dict:
    """FEAT-211 B1: start the raid fight (team 0 raiders, team 1 guards + FEAT-212 player escorts). Returns
    ``{"battle_id": int, "attacker_character_ids": [int], "escort_character_ids": [int]}`` — the escorts battle-service
    actually placed (an old battle-service without the field → ``[]``). Raises :class:`BattleServiceError`."""
    url = f"{_base_url()}/battles/internal/caravan-raid"
    payload = {"caravan_raid_id": int(caravan_raid_id), "caravan_id": int(caravan_id),
               "leader_character_id": int(leader_character_id), "group": bool(group),
               "guard_character_ids": [int(g) for g in guard_character_ids], "location_id": int(location_id),
               "escort_character_ids": [int(e) for e in (escort_character_ids or ())]}
    try:
        async with httpx.AsyncClient(timeout=BATTLE_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error("caravan raid battle create failed (raid %s): %s", caravan_raid_id, e)
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code >= 400:
        logger.warning("caravan raid battle create refused (raid %s): %s %s", caravan_raid_id,
                       response.status_code, response.text[:200])
        raise BattleServiceError("caravan raid battle refused", response.status_code, _detail(response))
    try:
        data = response.json()
        return {"battle_id": int(data["battle_id"]),
                "attacker_character_ids": [int(a) for a in (data.get("attacker_character_ids") or [])],
                "escort_character_ids": [int(e) for e in (data.get("escort_character_ids") or [])]}
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e


async def create_sea_raid_battle(sea_raid_id: int, location_id: int, player_character_ids,
                                 mob_character_ids) -> dict:
    """FEAT-214: start a forced deck fight (team 0 the deck players — battle-service silently skips the busy ones,
    team 1 the spawned monsters). Returns ``{"battle_id": int, "player_character_ids": [int]}`` (the players actually
    placed). Raises :class:`BattleServiceError` (409 «Некому защищать палубу» / «Морские монстры недоступны»)."""
    url = f"{_base_url()}/battles/internal/sea-raid"
    payload = {"sea_raid_id": int(sea_raid_id), "location_id": int(location_id),
               "player_character_ids": [int(p) for p in player_character_ids],
               "mob_character_ids": [int(m) for m in mob_character_ids]}
    try:
        async with httpx.AsyncClient(timeout=BATTLE_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error("sea raid battle create failed (raid %s): %s", sea_raid_id, e)
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code >= 400:
        logger.warning("sea raid battle create refused (raid %s): %s %s", sea_raid_id, response.status_code,
                       response.text[:200])
        raise BattleServiceError("sea raid battle refused", response.status_code, _detail(response))
    try:
        data = response.json()
        return {"battle_id": int(data["battle_id"]),
                "player_character_ids": [int(p) for p in (data.get("player_character_ids") or [])]}
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e


async def create_customs_battle(caravan_raid_id: int, caravan_id: int, location_id: int,
                                leader_character_id: Optional[int] = None, group: bool = False,
                                enforcer_npc_ids=(), guard_character_ids=(), escort_character_ids=()) -> dict:
    """FEAT-216 B1: start a customs fight (``leader_character_id`` = the officer, + his free squad when ``group``) or
    a patrol fight (``enforcer_npc_ids`` = law guards) on a contraband caravan — exactly one of the two. Team 0 the
    enforcers, team 1 the caravan mobs + available escorts. No post gate is consumed. Returns
    ``{"battle_id": int, "attacker_character_ids": [int], "escort_character_ids": [int]}``. Raises
    :class:`BattleServiceError` (409 «Защитников каравана нет» → the caller confiscates without a fight)."""
    url = f"{_base_url()}/battles/internal/customs-fight"
    payload = {"caravan_raid_id": int(caravan_raid_id), "caravan_id": int(caravan_id), "location_id": int(location_id),
               "leader_character_id": int(leader_character_id) if leader_character_id is not None else None,
               "group": bool(group),
               "enforcer_npc_ids": [int(n) for n in (enforcer_npc_ids or ())],
               "guard_character_ids": [int(g) for g in (guard_character_ids or ())],
               "escort_character_ids": [int(e) for e in (escort_character_ids or ())]}
    try:
        async with httpx.AsyncClient(timeout=BATTLE_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error("customs battle create failed (raid %s): %s", caravan_raid_id, e)
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code >= 400:
        logger.warning("customs battle create refused (raid %s): %s %s", caravan_raid_id,
                       response.status_code, response.text[:200])
        raise BattleServiceError("customs battle refused", response.status_code, _detail(response))
    try:
        data = response.json()
        return {"battle_id": int(data["battle_id"]),
                "attacker_character_ids": [int(a) for a in (data.get("attacker_character_ids") or [])],
                "escort_character_ids": [int(e) for e in (data.get("escort_character_ids") or [])]}
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e


async def create_sea_boarding_battle(sea_boarding_group_id: int, location_id: int, attacker_location_id: int,
                                     attacker_character_ids, defender_character_ids=(), guard_mob_ids=()) -> dict:
    """FEAT-217 B1: start one boarding battle group. Team 0 = the boarding party (checked on the pirate deck
    ``attacker_location_id``), team 1 = the victim deck players (checked on ``location_id``, the battle's location) +
    the spawned guard mobs; battle-service silently skips busy players. Returns ``{"battle_id": int,
    "attacker_character_ids": [int], "defender_character_ids": [int]}`` (placed). Raises :class:`BattleServiceError`
    (409 «Абордажной команде некому идти в бой» / «Палубу некому защищать» (→ free win) / «Охрана корабля
    недоступна», 400 team size)."""
    url = f"{_base_url()}/battles/internal/sea-boarding"
    payload = {"sea_boarding_group_id": int(sea_boarding_group_id), "location_id": int(location_id),
               "attacker_location_id": int(attacker_location_id),
               "attacker_character_ids": [int(a) for a in attacker_character_ids],
               "defender_character_ids": [int(d) for d in (defender_character_ids or ())],
               "guard_mob_ids": [int(g) for g in (guard_mob_ids or ())]}
    try:
        async with httpx.AsyncClient(timeout=BATTLE_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error("boarding battle create failed (group %s): %s", sea_boarding_group_id, e)
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code >= 400:
        logger.warning("boarding battle create refused (group %s): %s %s", sea_boarding_group_id,
                       response.status_code, response.text[:200])
        raise BattleServiceError("boarding battle refused", response.status_code, _detail(response))
    try:
        data = response.json()
        return {"battle_id": int(data["battle_id"]),
                "attacker_character_ids": [int(a) for a in (data.get("attacker_character_ids") or [])],
                "defender_character_ids": [int(d) for d in (data.get("defender_character_ids") or [])]}
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e


def get_battle_result(battle_id: int):
    """``GET /battles/internal/{id}/result`` -> the dict, or :data:`BATTLE_NOT_FOUND` on 404.
    Raises :class:`BattleServiceError` on any other failure."""
    url = f"{_base_url()}/battles/internal/{int(battle_id)}/result"
    try:
        response = httpx.get(url, headers=_internal_headers(), timeout=BATTLE_TIMEOUT_SECONDS)
    except Exception as e:
        raise BattleServiceError("battle-service unavailable") from e
    if response.status_code == 404:
        return BATTLE_NOT_FOUND
    if response.status_code >= 400:
        raise BattleServiceError("battle result refused", response.status_code)
    try:
        return response.json() or {}
    except Exception as e:
        raise BattleServiceError("bad battle-service answer", response.status_code) from e
