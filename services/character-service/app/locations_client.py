"""
Small HTTP client to locations-service (FEAT-154).

Two reads are needed by character-service:

1. ``probe_starting_point`` — validate that a location the player picked is part
   of the curated starting-point list (``GET /locations/starting-points/{id}``).
2. ``get_current_game_year`` — read the current in-game year from the public
   ``GET /locations/game-time`` endpoint (field ``computed.year``).

Both are **graceful on transport failure**: locations-service being unreachable
must never block a character request. The callers distinguish

* ``True`` / a number  — the answer is known,
* ``False``            — the answer is known and negative (404),
* ``None``             — the answer is unknown (transport/HTTP failure), skip the check.

The in-game calendar is never re-implemented here — the year always comes from
locations-service at runtime (see §3.5 of FEAT-154: no hardcoded year anywhere).
"""

import logging
from typing import Optional

import httpx

from config import settings

logger = logging.getLogger("character-service.locations_client")

# Keep the timeout short: these are soft, best-effort validation probes on a
# player-facing request path.
LOCATIONS_TIMEOUT_SECONDS = 5.0


def _base_url() -> str:
    return settings.LOCATIONS_SERVICE_URL.rstrip("/")


async def probe_starting_point(location_id: int) -> Optional[bool]:
    """
    Check that ``location_id`` is a curated starting point.

    :return: ``True`` — it is; ``False`` — it is not (404);
             ``None`` — locations-service could not answer (check is skipped).
    """
    url = f"{_base_url()}/locations/starting-points/{location_id}"
    try:
        async with httpx.AsyncClient(timeout=LOCATIONS_TIMEOUT_SECONDS) as client:
            response = await client.get(url)
    except httpx.RequestError as e:
        logger.warning(f"locations-service недоступен при проверке стартовой точки {location_id}: {e}")
        return None
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Не удалось проверить стартовую точку {location_id}: {e}")
        return None

    if response.status_code == 200:
        return True
    if response.status_code == 404:
        return False
    logger.warning(
        f"Неожиданный ответ locations-service при проверке стартовой точки "
        f"{location_id}: {response.status_code}"
    )
    return None


async def get_current_game_year() -> Optional[int]:
    """
    Read the current in-game year from ``GET /locations/game-time``.

    :return: the year from ``computed.year``, or ``None`` when it is unavailable
             (locations-service down, or an older build without the block).
    """
    url = f"{_base_url()}/locations/game-time"
    try:
        async with httpx.AsyncClient(timeout=LOCATIONS_TIMEOUT_SECONDS) as client:
            response = await client.get(url)
    except httpx.RequestError as e:
        logger.warning(f"locations-service недоступен при чтении игрового времени: {e}")
        return None
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Не удалось прочитать игровое время: {e}")
        return None

    if response.status_code != 200:
        logger.warning(f"locations-service вернул {response.status_code} на /locations/game-time")
        return None

    try:
        computed = (response.json() or {}).get("computed") or {}
        year = computed.get("year")
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Некорректный ответ /locations/game-time: {e}")
        return None

    if isinstance(year, int):
        return year
    logger.warning("Ответ /locations/game-time не содержит computed.year")
    return None


async def get_default_starting_point_id() -> Optional[int]:
    """
    Read the first curated starting point from ``GET /locations/starting-points``.

    The list is already ordered by ``sort_order`` on the locations-service side,
    so "the default" is simply its first element. Used by step 2 of the approve
    fallback chain (FEAT-154 §3.6).

    :return: the id of the default starting point, or ``None`` when it is
             unknown (locations-service unreachable, non-200, empty list or a
             malformed payload). ``None`` sends the caller to step 3, which
             leaves ``current_location_id`` NULL — never an error.
    """
    url = f"{_base_url()}/locations/starting-points"
    try:
        async with httpx.AsyncClient(timeout=LOCATIONS_TIMEOUT_SECONDS) as client:
            response = await client.get(url)
    except httpx.RequestError as e:
        logger.warning(f"locations-service недоступен при чтении списка стартовых точек: {e}")
        return None
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Не удалось прочитать список стартовых точек: {e}")
        return None

    if response.status_code != 200:
        logger.warning(
            f"locations-service вернул {response.status_code} на /locations/starting-points"
        )
        return None

    try:
        points = response.json() or []
        if not points:
            logger.warning("Список стартовых точек пуст — стартовая локация не будет назначена")
            return None
        point_id = points[0].get("id")
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Некорректный ответ /locations/starting-points: {e}")
        return None

    if isinstance(point_id, int):
        return point_id
    logger.warning("Первая стартовая точка не содержит корректного id")
    return None


# FEAT-187 — calendar segment for region events. Sync (the economy tick runs in a worker thread) and short: a slow
# calendar must not hold a scheduled run.
GAME_SEGMENT_TIMEOUT_SECONDS = 3.0


def get_game_segment_sync() -> Optional[str]:
    """
    Current calendar segment (``computed.segment_name`` of ``GET /locations/game-time``:
    spring, beltane, summer, ...).

    :return: the segment name, or ``None`` on any failure (transport, non-200,
             malformed payload) — the caller then rolls only season-free events.
    """
    url = f"{_base_url()}/locations/game-time"
    try:
        with httpx.Client(timeout=GAME_SEGMENT_TIMEOUT_SECONDS) as client:
            response = client.get(url)
    except Exception as e:
        logger.warning(f"locations-service недоступен при чтении сезона для событий: {type(e).__name__}")
        return None
    if response.status_code != 200:
        logger.warning(f"locations-service вернул {response.status_code} на /locations/game-time (сезон событий)")
        return None
    try:
        segment = ((response.json() or {}).get("computed") or {}).get("segment_name")
    except Exception as e:
        logger.warning(f"Некорректный ответ /locations/game-time: {type(e).__name__}")
        return None
    if isinstance(segment, str) and segment:
        return segment
    logger.warning("Ответ /locations/game-time не содержит computed.segment_name")
    return None


# ============================================================
# FEAT-162 — internal calls to locations-service
# ============================================================
# Unlike the probes above, these are *state-changing* internal calls guarded by
# `X-Internal-Token` (see `auth_http.verify_internal_token` for the receiving
# side of the same contract).
#
# Two flavours on purpose:
#   * the async ones (`cancel_gathering` / `notify_character_left_location`)
#     raise `LocationsServiceError` so the admin teleport can abort BEFORE it
#     writes anything — the invariant of FEAT-162 §3.3;
#   * the sync one (`notify_character_left_location_sync`) never raises, for
#     `crud.execute_teleport` (§3.5).

INTERNAL_TIMEOUT_SECONDS = 5.0


class LocationsServiceError(Exception):
    """locations-service could not perform a *mandatory* cleanup step."""


def _internal_headers() -> dict:
    # Imported lazily: auth_http reads the env var at import time and tests
    # override the module attribute there.
    import auth_http
    return {"X-Internal-Token": auth_http.INTERNAL_SERVICE_TOKEN}


async def cancel_gathering(character_id: int, reason: Optional[str] = None) -> dict:
    """`POST /locations/internal/cancel-gathering` — idempotent.

    :raises LocationsServiceError: transport failure or non-2xx answer.
    """
    url = f"{_base_url()}/locations/internal/cancel-gathering"
    payload = {"character_id": character_id}
    if reason is not None:
        payload["reason"] = reason
    try:
        async with httpx.AsyncClient(timeout=INTERNAL_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error(f"cancel-gathering недоступен для персонажа {character_id}: {e}")
        raise LocationsServiceError("отмена сбора ресурсов") from e

    if response.status_code >= 400:
        logger.error(
            f"cancel-gathering вернул {response.status_code} для персонажа {character_id}"
        )
        raise LocationsServiceError("отмена сбора ресурсов")
    try:
        return response.json() or {}
    except Exception:  # pragma: no cover - defensive
        return {}


async def notify_character_left_location(
    character_id: int, from_location_id: Optional[int]
) -> dict:
    """`POST /locations/internal/character-left-location` — idempotent.

    Expires the character's open action gates and pending gate requests in the
    location being left, then prunes a forming party (best-effort on the
    locations-service side).

    :raises LocationsServiceError: transport failure or non-2xx answer. The
        caller MUST abort the move — a moved character still holding live gates
        in the old location is exactly the bug this feature exists to prevent.
    """
    url = f"{_base_url()}/locations/internal/character-left-location"
    payload = {"character_id": character_id, "from_location_id": from_location_id}
    try:
        async with httpx.AsyncClient(timeout=INTERNAL_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.error(f"character-left-location недоступен для персонажа {character_id}: {e}")
        raise LocationsServiceError("гашение намерений в покидаемой локации") from e

    if response.status_code >= 400:
        logger.error(
            f"character-left-location вернул {response.status_code} "
            f"для персонажа {character_id}"
        )
        raise LocationsServiceError("гашение намерений в покидаемой локации")
    try:
        return response.json() or {}
    except Exception:  # pragma: no cover - defensive
        return {}


def notify_character_left_location_sync(
    character_id: int, from_location_id: Optional[int]
) -> bool:
    """Best-effort sync twin of :func:`notify_character_left_location`.

    Used by `crud.execute_teleport`, which is sync, has already charged the
    player gold and must not hold its `with_for_update` lock across an HTTP
    call — so the cleanup runs AFTER the commit and can only log on failure.

    Trade-off, recorded deliberately (FEAT-162 §3.5): this leaves a window of
    milliseconds in which the character is already in the new location while
    the gates in the old one are still live. That is strictly better than
    today's behaviour, where those gates leak permanently. The admin teleport
    (`POST /characters/admin/{id}/move`) does not take this trade-off: there
    the cleanup is blocking and aborts the move on failure.

    :return: True when the cleanup was acknowledged, False otherwise.
    """
    import requests

    url = f"{_base_url()}/locations/internal/character-left-location"
    try:
        response = requests.post(
            url,
            json={"character_id": character_id, "from_location_id": from_location_id},
            headers=_internal_headers(),
            timeout=INTERNAL_TIMEOUT_SECONDS,
        )
    except Exception as e:
        logger.warning(
            f"Не удалось погасить намерения персонажа {character_id} "
            f"в локации {from_location_id} после телепорта: {e}"
        )
        return False

    if response.status_code >= 400:
        logger.warning(
            f"Гашение намерений после телепорта персонажа {character_id} "
            f"вернуло {response.status_code}"
        )
        return False
    return True


# ============================================================
# FEAT-184 — FEAT-145 NPC gate for the bank (fail-closed)
# ============================================================

GATE_ACTION_NPC_DIALOGUE = "npc_dialogue"


class GateUnavailable(Exception):
    """locations-service could not answer the gate question (transport error / non-200 / bad payload)."""


async def check_npc_gate(character_id: int, location_id: int, npc_id: int) -> bool:
    """`GET /locations/internal/action-gate` — does the character hold an open
    «Диалог с НПС» gate naming ``npc_id`` in ``location_id``?

    Fail-closed: the caller must refuse the action on :class:`GateUnavailable`.
    The gate is only read here, never consumed (same rule as the NPC shop).

    :return: True / False — the answer of locations-service.
    :raises GateUnavailable: transport failure, non-200 answer or a payload without ``open``.
    """
    url = f"{_base_url()}/locations/internal/action-gate"
    params = {
        "character_id": int(character_id),
        "location_id": int(location_id),
        "action_type": GATE_ACTION_NPC_DIALOGUE,
        "target_ref": int(npc_id),
    }
    try:
        async with httpx.AsyncClient(timeout=INTERNAL_TIMEOUT_SECONDS) as client:
            response = await client.get(url, params=params, headers=_internal_headers())
    except Exception as e:
        logger.warning(f"action-gate недоступен для персонажа {character_id}, НПС {npc_id}: {e.__class__.__name__}")
        raise GateUnavailable() from e

    if response.status_code != 200:
        logger.warning(f"action-gate вернул {response.status_code} для персонажа {character_id}, НПС {npc_id}")
        raise GateUnavailable()
    try:
        value = (response.json() or {}).get("open")
    except Exception as e:
        raise GateUnavailable() from e
    if not isinstance(value, bool):
        raise GateUnavailable()
    return value


# ============================================================
# FEAT-217 — deck of a bought ship (§3.0 T1, §3.8 L1)
# ============================================================

class ShipDeckError(Exception):
    """locations-service refused or could not create the deck. ``status`` = the HTTP status (None = transport)."""

    def __init__(self, status: Optional[int] = None):
        super().__init__(f"ship deck: {status}")
        self.status = status


async def create_ship_deck(region_id: int, name: str, image_url: Optional[str] = None,
                           location_id: Optional[int] = None) -> int:
    """`POST /locations/internal/ship-decks` — a new deck location in ``region_id`` or the orphan ``location_id``
    renamed (+ image). Called BEFORE the purchase transaction (no DB transaction open).

    :return: the deck's location id.
    :raises ShipDeckError: transport failure, non-201 answer or a payload without ``location_id``.
    """
    url = f"{_base_url()}/locations/internal/ship-decks"
    payload = {"region_id": int(region_id), "name": name, "image_url": image_url,
               "location_id": int(location_id) if location_id else None}
    try:
        async with httpx.AsyncClient(timeout=INTERNAL_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=payload, headers=_internal_headers())
    except Exception as e:
        logger.warning(f"ship-decks недоступен (регион {region_id}): {e.__class__.__name__}")
        raise ShipDeckError(None) from e
    if response.status_code not in (200, 201):
        logger.warning(f"ship-decks вернул {response.status_code} (регион {region_id}, локация {location_id})")
        raise ShipDeckError(response.status_code)
    try:
        return int((response.json() or {})["location_id"])
    except Exception as e:
        raise ShipDeckError(response.status_code) from e


# ============================================================
# FEAT-227 — unique mob death / reset nudge (best effort)
# ============================================================

UNIQUE_MOB_SYNC_PATH = "/locations/quests/internal/world/unique-mob-sync"


def sync_unique_mob_death(death_id: int) -> bool:
    """`POST /locations/quests/internal/world/unique-mob-sync {"death_id": N}` — tells locations-service that a
    ``unique_mob_deaths`` row was created or reset. Payload is only the id: locations-service reads the row from the
    shared DB (truth) and is idempotent per death / reset. Never raises: a lost nudge is reconciled by the
    locations-service quest sweep. Runs after the commit (FastAPI background task).

    :return: True when locations-service acknowledged (2xx), False otherwise.
    """
    url = f"{_base_url()}{UNIQUE_MOB_SYNC_PATH}"
    try:
        response = httpx.post(url, json={"death_id": int(death_id)}, headers=_internal_headers(),
                              timeout=INTERNAL_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning(f"Не удалось сообщить locations-service о записи смерти уникального моба {death_id}: {e}")
        return False
    if response.status_code >= 400:
        logger.warning(f"unique-mob-sync вернул {response.status_code} для записи смерти {death_id}")
        return False
    return True
