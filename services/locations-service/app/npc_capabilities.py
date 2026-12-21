"""FEAT-246 §3.3: what an NPC offers a character — the single source of truth.

Used by ``GET /locations/npcs/{npc_id}/capabilities`` (gate purpose select in the composer, ``NpcProfileModal``
button visibility) and by the AI pipeline (buttons snapshot under a reply). The rules are copied from the client
probes ``NpcProfileModal.tsx`` used to make itself:

* «Поговорить» (``has_dialogue``) — the NPC has an active dialogue tree with a root
  (the modal's ``GET /npcs/{id}/dialogue`` without ``character_id`` = 200).
* ``trade`` — the public shop window is non-empty (``GET /npcs/{id}/shop`` without ``character_id``).
* ``quests`` — any of: the NPC's quest list for this character is non-empty (``GET /npcs/{id}/quests`` — ANY
  card, incl. active / completed / locked, exactly as the modal decides on its «Задания» button), quest ids
  linked to its dialogue nodes, turn-ins at this NPC.
* role buttons — ``npc_purposes.ROLE_PURPOSES`` (auctioneer, banker, minter, fence, guild, caravaneer, captain,
  customs, port_owner, teleport_master).
* ``quartermaster`` — character-service probe answers ``open`` (``silent`` is returned as
  ``quartermaster_state`` only — the modal shows its «молчит» note; a secret faction stays hidden). The caller's
  ``Authorization`` header is forwarded (the probe checks ownership); any failure = no quartermaster.

No side effects: never ``_refresh_quests``, never the ``/dialogue`` endpoint (it fires ``talk_to``), no writes.
``crud.get_available_quests_for_npc(..., apply_pools=True)`` only READS the pool state (``quest_pools.pool_state``
computes today's subset deterministically, it persists nothing) — the same read the ``/quests`` endpoint does.
The one difference from that endpoint: overdue quests are not failed first (``_refresh_quests``); an overdue
row is already treated as not active by ``_quest_cards`` (``NOT_OVERDUE_SQL``), so the button decision is the same.
"""

import logging
from dataclasses import dataclass
from typing import List, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import npc_ai_state
from config import settings
from npc_purposes import (
    NPC_PURPOSES, PURPOSE_CHAT, PURPOSE_QUARTERMASTER, PURPOSE_QUESTS, PURPOSE_TRADE, ROLE_PURPOSES,
)

logger = logging.getLogger(__name__)

QUARTERMASTER_PROBE_TIMEOUT_S = 3.0
QM_OPEN = "open"
QM_SILENT = "silent"


@dataclass
class NpcCapabilities:
    npc_id: int
    ai_replies: bool
    purposes: List[str]                 # keys, display order, 'chat' first
    has_dialogue: bool
    quartermaster_state: Optional[str]  # 'open' | 'silent' | None

    def purpose_options(self) -> List[dict]:
        return [{"key": k, "label": NPC_PURPOSES[k]} for k in self.purposes]

    def actions(self, chosen: Optional[str] = None, *, offered: bool = False) -> List[dict]:
        """Buttons snapshot under an AI reply: the chosen purpose first, then the rest; 'chat' excluded.
        FEAT-257: a reply that offers a quest has its card instead of the «Задания» button."""
        keys = [k for k in self.purposes if k != PURPOSE_CHAT and not (offered and k == PURPOSE_QUESTS)]
        if chosen in keys:
            keys.remove(chosen)
            keys.insert(0, chosen)
        return [{"key": k, "label": NPC_PURPOSES[k]} for k in keys]


async def load_npc(session: AsyncSession, npc_id: int) -> Optional[dict]:
    """The NPC row (raw SQL on the shared ``characters`` table) or None when missing / not an NPC."""
    row = (await session.execute(
        text("SELECT id, npc_role, current_location_id FROM characters WHERE id = :id AND is_npc = 1"),
        {"id": npc_id},
    )).mappings().first()
    return dict(row) if row else None


async def _npc_ai_enabled(session: AsyncSession, npc_id: int) -> bool:
    row = (await session.execute(
        text("SELECT npc_ai_enabled FROM characters WHERE id = :id"), {"id": npc_id},
    )).first()
    return bool(row and row[0])


async def _has_quests(session: AsyncSession, npc_id: int, character_id: int) -> bool:
    # cheapest first; same OR as the modal
    if await crud.get_dialogue_quest_ids(session, npc_id):
        return True
    if await crud.get_npc_turn_in_offers(session, character_id, npc_id):
        return True
    return bool(await crud.get_available_quests_for_npc(session, npc_id, character_id))


async def probe_quartermaster(npc_id: int, character_id: int, authorization: Optional[str]) -> Optional[str]:
    """character-service ``GET /characters/factions/quartermaster/npc/{id}/probe`` with the caller's token.
    Returns 'open' | 'silent' | None (none / error / timeout / no token)."""
    if not authorization:
        return None
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/factions/quartermaster/npc/{npc_id}/probe"
    try:
        async with httpx.AsyncClient(timeout=QUARTERMASTER_PROBE_TIMEOUT_S) as client:
            resp = await client.get(url, params={"character_id": character_id},
                                    headers={"Authorization": authorization})
        if resp.status_code != 200:
            return None
        state = (resp.json() or {}).get("state")
    except Exception:  # network / JSON — fail closed, the button is simply absent
        logger.warning("quartermaster probe failed: npc=%s character=%s", npc_id, character_id)
        return None
    return state if state in (QM_OPEN, QM_SILENT) else None


async def build(session: AsyncSession, npc_id: int, character_id: int,
                authorization: Optional[str] = None) -> NpcCapabilities:
    """Capabilities of NPC ``npc_id`` for ``character_id``. 404 when the NPC is missing / not an NPC.
    Access to ``character_id`` is the caller's concern (the endpoint checks ownership)."""
    npc = await load_npc(session, npc_id)
    if npc is None:
        raise HTTPException(status_code=404, detail="Житель не найден")

    has_dialogue = await crud.get_active_dialogue_for_npc(session, npc_id) is not None
    purposes = [PURPOSE_CHAT]
    if await _has_quests(session, npc_id, character_id):
        purposes.append(PURPOSE_QUESTS)
    if await crud.get_npc_shop_items_player(session, npc_id):
        purposes.append(PURPOSE_TRADE)
    role_purpose = ROLE_PURPOSES.get(npc.get("npc_role") or "")
    qm_state = await probe_quartermaster(npc_id, character_id, authorization)
    if role_purpose:  # one role per NPC; role purposes sit between trade and quartermaster in NPC_PURPOSES
        purposes.append(role_purpose)
    if qm_state == QM_OPEN:
        purposes.append(PURPOSE_QUARTERMASTER)

    ai_replies = False
    if await npc_ai_state.feature_available(session):
        ai_replies = await _npc_ai_enabled(session, npc_id)

    return NpcCapabilities(npc_id=npc_id, ai_replies=ai_replies, purposes=purposes,
                           has_dialogue=has_dialogue, quartermaster_state=qm_state)
