"""FEAT-222 D5 — the place a quest belongs to («anchor»).

Every «location / region of the quest giver» use (reputation take gate, reputation fail conditions, the
treasury that pays the quest gold, the region of the reputation reward) goes through this module, so a board
quest (``quests.npc_id`` NULL, ``quests.board_id`` set) resolves to its board's location exactly like an NPC
quest resolves to its giver's location.

Anchor location:
    the giver NPC (``npc_id``)  -> ``characters.current_location_id`` of that NPC;
    else the board (``board_id``) -> ``quest_boards.location_id`` (even when the board is switched off);
    else None (an orphaned board quest — callers fall back to the character's location).

FEAT-223 D15 — every source has an anchor (``AnchorRef``, built by ``anchor_ref``):
    npc / board -> unchanged (above);
    place       -> ``quests.place_location_id``;
    item        -> turn-in mode 'npc' -> the turn-in NPC's location; 'board' -> the effective turn-in board's
                   location; 'journal' -> ``character_quests.anchor_location_id`` (the character's — party: the
                   leader's — location at accept; before accept the caller passes the character's current one).
An anchor that resolves to None -> the callers' existing fallback (the character's location).

FEAT-224 D11 — ``personal`` (a quest only a GM gives) follows exactly the item rule: turn-in NPC / board location
when set, else ``character_quests.anchor_location_id`` (the taker's — party: the leader's — location at accept).

Deliberately does NOT import ``reputation_read`` (which imports the requirement engine indirectly): the region
is resolved straight through ``econ_ledger.resolve_location``.
"""

from typing import NamedTuple, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import econ_ledger

SQL_NPC_LOCATION = "SELECT current_location_id FROM characters WHERE id = :id"
SQL_BOARD_LOCATION = "SELECT location_id FROM quest_boards WHERE id = :id"


async def anchor_location_id(session: AsyncSession, npc_id: Optional[int],
                             board_id: Optional[int]) -> Optional[int]:
    """Location of the quest: the giver NPC's current location, else the board's location, else None."""
    if npc_id:
        row = (await session.execute(text(SQL_NPC_LOCATION), {"id": int(npc_id)})).first()
        if row is not None and row[0] is not None:
            return int(row[0])
        return None
    if board_id:
        row = (await session.execute(text(SQL_BOARD_LOCATION), {"id": int(board_id)})).first()
        if row is not None and row[0] is not None:
            return int(row[0])
    return None


async def anchor_region_id(session: AsyncSession, npc_id: Optional[int],
                           board_id: Optional[int]) -> Optional[int]:
    """Region of the anchor location (None without anchor / region)."""
    location_id = await anchor_location_id(session, npc_id, board_id)
    if not location_id:
        return None
    region_id, _country = await econ_ledger.resolve_location(session, location_id)
    return int(region_id) if region_id else None


# --- FEAT-223 D15: the anchor of every source -----------------------------------------------------------------
SOURCE_NPC = "npc"
SOURCE_BOARD = "board"
SOURCE_ITEM = "item"
SOURCE_PLACE = "place"
SOURCE_PERSONAL = "personal"  # FEAT-224
# sources whose anchor is the turn-in place, else the row's accept-time location
ROW_ANCHOR_SOURCES = (SOURCE_ITEM, SOURCE_PERSONAL)
SOURCELESS_ANCHOR_SOURCES = (SOURCE_ITEM, SOURCE_PLACE, SOURCE_PERSONAL)
TURN_IN_NPC = "npc"
TURN_IN_BOARD = "board"
# flattened into requirement params (`ref_params` / `ref_from_params`) — plain values only
PARAM_SOURCE = "anchor_source"
PARAM_FIELDS = ("place_location_id", "turn_in_mode", "turn_in_npc_id", "turn_in_board_id",
                "row_anchor_location_id")


class AnchorRef(NamedTuple):
    source_type: Optional[str]
    npc_id: Optional[int] = None
    board_id: Optional[int] = None
    place_location_id: Optional[int] = None
    turn_in_mode: Optional[str] = None
    turn_in_npc_id: Optional[int] = None
    turn_in_board_id: Optional[int] = None
    row_anchor_location_id: Optional[int] = None


def _int(value) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def anchor_ref(quest, *, row_anchor_location_id: Optional[int] = None) -> AnchorRef:
    """The anchor fields of a quest (ORM object or any object with the quest columns; missing ones = None)."""
    return AnchorRef(
        source_type=getattr(quest, "source_type", None) or SOURCE_NPC,
        npc_id=_int(getattr(quest, "npc_id", None)),
        board_id=_int(getattr(quest, "board_id", None)),
        place_location_id=_int(getattr(quest, "place_location_id", None)),
        turn_in_mode=getattr(quest, "turn_in_mode", None),
        turn_in_npc_id=_int(getattr(quest, "turn_in_npc_id", None)),
        turn_in_board_id=_int(getattr(quest, "turn_in_board_id", None)),
        row_anchor_location_id=_int(row_anchor_location_id),
    )


def is_sourceless_anchor(ref: Optional[AnchorRef]) -> bool:
    """True for the FEAT-223 sources (item / place) and FEAT-224 personal — the npc / board anchor stays the
    FEAT-222 one."""
    return ref is not None and ref.source_type in SOURCELESS_ANCHOR_SOURCES


def item_needs_row_anchor(ref: AnchorRef) -> bool:
    """An item (FEAT-224: or personal) quest turned in from the journal: its anchor is the row's (accept-time)
    location."""
    return ref.source_type in ROW_ANCHOR_SOURCES and ref.turn_in_mode not in (TURN_IN_NPC, TURN_IN_BOARD)


needs_row_anchor = item_needs_row_anchor  # FEAT-224: the rule covers item + personal


def ref_params(ref: Optional[AnchorRef]) -> dict:
    """Requirement params of the anchor (npc_id / board_id as FEAT-222 + the FEAT-223 fields)."""
    if ref is None:
        return {}
    out = {"npc_id": ref.npc_id, "board_id": ref.board_id}
    if is_sourceless_anchor(ref):
        out[PARAM_SOURCE] = ref.source_type
        for name in PARAM_FIELDS:
            out[name] = getattr(ref, name)
    return out


def ref_from_params(params: dict) -> Optional[AnchorRef]:
    """The FEAT-223 anchor carried by requirement params, None for npc / board / dialogue params."""
    source = params.get(PARAM_SOURCE)
    if source not in SOURCELESS_ANCHOR_SOURCES:
        return None
    return AnchorRef(source_type=source, npc_id=None, board_id=None,
                     place_location_id=_int(params.get("place_location_id")),
                     turn_in_mode=params.get("turn_in_mode"),
                     turn_in_npc_id=_int(params.get("turn_in_npc_id")),
                     turn_in_board_id=_int(params.get("turn_in_board_id")),
                     row_anchor_location_id=_int(params.get("row_anchor_location_id")))


async def anchor_location(session: AsyncSession, ref: Optional[AnchorRef]) -> Optional[int]:
    """D15: the anchor location of any source (None = unknown -> the caller's fallback)."""
    if ref is None:
        return None
    if ref.source_type == SOURCE_PLACE:
        return ref.place_location_id
    if ref.source_type in ROW_ANCHOR_SOURCES:
        if ref.turn_in_mode == TURN_IN_NPC:
            return await anchor_location_id(session, ref.turn_in_npc_id, None) if ref.turn_in_npc_id else None
        if ref.turn_in_mode == TURN_IN_BOARD:
            return await anchor_location_id(session, None, ref.turn_in_board_id) if ref.turn_in_board_id else None
        return ref.row_anchor_location_id
    return await anchor_location_id(session, ref.npc_id, ref.board_id)


async def anchor_region(session: AsyncSession, ref: Optional[AnchorRef]) -> Optional[int]:
    """Region of `anchor_location` (None without anchor / region)."""
    location_id = await anchor_location(session, ref)
    if not location_id:
        return None
    region_id, _country = await econ_ledger.resolve_location(session, location_id)
    return int(region_id) if region_id else None
