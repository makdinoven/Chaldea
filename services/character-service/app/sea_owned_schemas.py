"""FEAT-217 own player ships — Pydantic v1 schemas of the player endpoints P1–P5, P7, P8, P15–P18
(features/FEAT-217 §3.8; crud in ``sea_owned``). P6 / P9–P14 (bridge, orders, cargo, boarding) are added by the later
tasks next to these."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

import sea_owned_core as oc


class RefOut(BaseModel):
    id: int
    name: Optional[str]


# ---------------------------------------------------------------------------------------------------- owned ship

class CrewMemberOut(BaseModel):
    character_id: int
    name: Optional[str]
    aboard: bool                          # standing on the deck now


class OwnedShipOut(BaseModel):
    id: int
    name: str
    class_id: Optional[int]
    class_name: Optional[str]
    status: str                           # docked | sailing | sunk
    is_active: bool
    hull: int
    hull_max: int
    home_port: Optional[RefOut]
    docked_port: Optional[RefOut]
    zone: Optional[RefOut]
    deck_location_id: int
    voyage_port: Optional[RefOut]         # declared destination of the next trip (None = free sailing)
    ticket_price: int
    npc_sailors: int
    npc_sailors_max: int
    min_crew: int
    crew_slots: int
    crew: List[CrewMemberOut]
    tickets_sold: int
    seats: int
    cargo_aboard: int
    cargo_capacity: int
    autopilot: bool
    sunk_at: Optional[datetime]
    restore_ready_at: Optional[datetime]
    departs_requested: bool
    blocked_reason: Optional[str]
    server_now: datetime


class OwnedShipsOut(BaseModel):
    ships: List[OwnedShipOut]


# ---------------------------------------------------------------------------------------------------- shipyard (P1)

class ShipClassOfferOut(BaseModel):
    id: int
    code: str
    name: str
    price: int
    hull_max: int
    capacity: int
    crew_slots: int
    min_crew: int
    cargo_capacity: int
    zone_minutes: int


class ShipyardShipOut(BaseModel):
    id: int
    name: str
    class_name: Optional[str]
    status: str
    hull: int
    hull_max: int
    here: bool                            # docked at this port (repair) / this is its home port (restore)
    repair_cost: Optional[int]            # None = nothing to repair here
    restore_cost: Optional[int]           # None = no restore possible here
    restore_ready_at: Optional[datetime]


class ShipyardViewOut(BaseModel):
    npc_id: int
    port: RefOut
    classes: List[ShipClassOfferOut]
    my_ships: List[ShipyardShipOut]
    can_buy: bool
    reason: Optional[str]
    balance: int


class BuyShipIn(BaseModel):
    character_id: int = Field(..., ge=1)
    class_id: int = Field(..., ge=1)
    name: str = Field(..., min_length=1, max_length=100)    # cleaned server-side (2..40, no HTML)


class ShipyardShipIn(BaseModel):
    character_id: int = Field(..., ge=1)
    ship_id: int = Field(..., ge=1)


# ---------------------------------------------------------------------------------------------------- owner (P7, P8)

class OwnedSettingsIn(BaseModel):
    character_id: int = Field(..., ge=1)
    voyage_port_id: Optional[int] = Field(None, ge=1)
    ticket_price: int = Field(0, ge=oc.TICKET_PRICE_RANGE[0], le=oc.TICKET_PRICE_RANGE[1])
    npc_sailors: int = Field(0, ge=oc.NPC_SAILORS_RANGE[0], le=oc.NPC_SAILORS_RANGE[1])


class CharacterIn(BaseModel):
    character_id: int = Field(..., ge=1)


# ---------------------------------------------------------------------------------------------------- port (P15–P18)

class MyPassBriefOut(BaseModel):
    kind: str                             # ticket | sailor | stowaway
    status: str


class OwnedShipCardOut(BaseModel):
    id: int
    name: str
    class_name: Optional[str]
    owner_name: Optional[str]
    hull: int
    hull_max: int
    docked_port: Optional[RefOut]
    voyage_port: Optional[RefOut]
    ticket_price: int
    seats_left: int
    crew_slots_left: int
    my_pass: Optional[MyPassBriefOut]
    is_owner: bool
    can_buy: bool
    can_join: bool
    reason: Optional[str]                 # why the ticket can't be bought (None when it can)
    join_reason: Optional[str] = None     # why joining the crew is refused (None when it is possible)
    balance: int


class OkOut(BaseModel):
    ok: bool = True


# ---------------------------------------------------------------------------------------------------- bridge (P6, P9–P13)

class BridgeZoneOut(BaseModel):
    zone_id: int
    name: Optional[str]
    storm: bool


class BridgePortOut(BaseModel):
    id: int
    name: Optional[str]
    refused: bool                         # the captain is wanted in the port's country (not a haven)
    haven: bool


class BridgeCargoOut(BaseModel):
    caravan_id: int
    group_name: Optional[str]
    alight_port: Optional[RefOut]


class BridgeTargetOut(BaseModel):
    ship_id: int
    name: str
    kind: str
    can_board: bool
    reason: Optional[str]


class BoardingBattleOut(BaseModel):
    battle_id: int


class BridgeBoardingOut(BaseModel):
    id: int
    role: str                             # attacker | victim
    battles: List[BoardingBattleOut]


class ShipBridgeOut(OwnedShipOut):
    owner_aboard: bool
    crew_count: int
    crew_ok: bool
    wage_total: int
    neighbours: List[BridgeZoneOut]
    ports_here: List[BridgePortOut]
    ports_reachable: List[RefOut]
    cargo_waiting: List[BridgeCargoOut]
    cargo: List[BridgeCargoOut]
    targets: List[BridgeTargetOut]
    boarding: Optional[BridgeBoardingOut]
    hold_until: Optional[datetime]


class CourseIn(BaseModel):
    character_id: int = Field(..., ge=1)
    zone_id: int = Field(..., ge=1)


class DockIn(BaseModel):
    character_id: int = Field(..., ge=1)
    port_id: int = Field(..., ge=1)


# ---------------------------------------------------------------------------------------------------- P14 / I1 (task #7)

class BoardIn(BaseModel):
    character_id: int = Field(..., ge=1)
    target_ship_id: int = Field(..., ge=1)


class BoardingStartOut(BaseModel):
    boarding_id: int
    battles: List[BoardingBattleOut]
    free_win: bool                        # nobody could defend the victim deck: plundered without a fight


class SeaBoardingResultIn(BaseModel):
    """battle-service → ``POST /characters/internal/sea/boarding-result`` (X-Internal-Token)."""
    battle_id: int = Field(..., ge=1)
    sea_boarding_group_id: int = Field(..., ge=1)
    winner_team: Optional[int] = None
    aborted: bool = False


class SeaBoardingResultOut(BaseModel):
    status: str                           # won | lost | aborted | expired | free_win | already | unknown
