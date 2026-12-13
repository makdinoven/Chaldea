"""FEAT-219 — quest events emitted by inventory-service.

Crafting and refining progress «Скрафтить предмет» (`craft_item`) objectives in
locations-service. The call is best effort: it runs as a FastAPI background
task AFTER the craft / refine transaction committed, failures are logged at
WARNING with the status code only and never reach the player.

Events carry no `source_key` (FEAT-219 §3.4): one call per successful craft.
"""

import logging
import os
from typing import List, Optional

import httpx

from config import settings

logger = logging.getLogger("inventory-service")

QUEST_BATCH_PATH = "/locations/quests/internal/auto-progress/batch"
QUEST_EVENT_TIMEOUT_SECONDS = 5.0
# locations-service QuestAutoProgressRequest.increment upper bound
QUEST_INCREMENT_MAX = 1_000_000

# indirection so tests can swap the transport without patching httpx globally
HTTP_CLIENT = httpx.Client

CRAFT_KIND_CRAFT = "craft"
CRAFT_KIND_REFINE = "refine"


def craft_item_event(
    character_id: int,
    item_id: int,
    quantity: int,
    profession_id: Optional[int],
    recipe_id: Optional[int],
    kind: str,
) -> Optional[dict]:
    """One `craft_item` event; None when nothing was produced."""
    if not item_id or not quantity or quantity < 1:
        return None
    return {
        "event_type": "craft_item",
        "character_id": character_id,
        "target_id": item_id,
        "increment": min(int(quantity), QUEST_INCREMENT_MAX),
        "meta": {"profession_id": profession_id, "recipe_id": recipe_id, "kind": kind},
    }


def send_quest_events(events: List[dict]) -> None:
    """POST the events to the locations batch route. Never raises."""
    events = [e for e in events if e]
    if not events:
        return
    url = f"{settings.LOCATIONS_SERVICE_URL}{QUEST_BATCH_PATH}"
    headers = {"X-Internal-Token": os.environ.get("INTERNAL_SERVICE_TOKEN", "")}
    try:
        with HTTP_CLIENT(timeout=QUEST_EVENT_TIMEOUT_SECONDS) as client:
            resp = client.post(url, json={"events": events}, headers=headers)
        if resp.status_code != 200:
            logger.warning(
                "[QUEST] craft events not accepted: status=%s, events=%s",
                resp.status_code, len(events),
            )
    except Exception as e:
        logger.warning("[QUEST] craft events not sent (events=%s): %s", len(events), type(e).__name__)
