import json
from pydantic import BaseModel, Field, validator, root_validator, conint, constr, conlist
from typing import Optional, List, Literal, Dict, Any
from datetime import datetime


# -------------------------------
#   COUNTRY SCHEMAS
# -------------------------------
class CountryBase(BaseModel):
    name: str
    description: str
    is_hidden: bool = False

class CountryCreate(CountryBase):
    leader_id: Optional[int] = None
    map_image_url: Optional[str] = None
    emblem_url: Optional[str] = None
    area_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None

# Level 1 means "not set" (see crud.UNSET_RECOMMENDED_LEVEL), so a manual bound starts at 2
LEVEL_BOUND_MIN = 2
LEVEL_BOUND_MAX = 999


class RecommendedLevelOverride(BaseModel):
    """Manual recommended level range; a None bound is computed from the locations inside."""
    recommended_level_min: Optional[int] = None
    recommended_level_max: Optional[int] = None

    @validator("recommended_level_min", "recommended_level_max")
    def _bound_in_range(cls, v):
        if v is not None and not LEVEL_BOUND_MIN <= v <= LEVEL_BOUND_MAX:
            raise ValueError(
                f"Рекомендуемый уровень — от {LEVEL_BOUND_MIN} до {LEVEL_BOUND_MAX} (пусто — автоматически)"
            )
        return v

    @validator("recommended_level_max")
    def _min_not_above_max(cls, v, values):
        low = values.get("recommended_level_min")
        if v is not None and low is not None and low > v:
            raise ValueError("Минимальный рекомендуемый уровень не может быть больше максимального")
        return v


class CountryUpdate(RecommendedLevelOverride):
    name: Optional[str] = None
    description: Optional[str] = None
    leader_id: Optional[int] = None
    map_image_url: Optional[str] = None
    emblem_url: Optional[str] = None
    area_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    is_hidden: Optional[bool] = None
    # FEAT-202: the country prison district (validated in crud.update_country); explicit null clears it
    prison_district_id: Optional[int] = None

class CountryRead(BaseModel):
    id: int
    name: str
    description: str
    leader_id: Optional[int] = None
    map_image_url: Optional[str] = None
    emblem_url: Optional[str] = None
    area_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    is_hidden: bool = False
    recommended_level_min: Optional[int] = None
    recommended_level_max: Optional[int] = None
    prison_district_id: Optional[int] = None

    @validator('is_hidden', pre=True, always=True)
    def _default_is_hidden(cls, v):
        return False if v is None else bool(v)

    class Config:
        orm_mode = True

class CountryLookup(BaseModel):
    id: int
    name: str

# -------------------------------
#   LOCATION SCHEMAS
# -------------------------------
class LocationBase(BaseModel):
    name: str
    district_id: Optional[int] = None
    region_id: Optional[int] = None
    type: Literal["location", "subdistrict"]
    image_url: str
    recommended_level: int
    quick_travel_marker: bool
    description: str

class LocationCreate(BaseModel):
    name: str
    district_id: Optional[int] = None
    region_id: Optional[int] = None
    parent_id: Optional[int] = None
    description: Optional[str] = ""
    image_url: Optional[str] = ""
    recommended_level: Optional[int] = 1
    quick_travel_marker: Optional[bool] = False
    no_quick_move: Optional[bool] = False
    marker_type: Optional[Literal["safe", "dangerous", "dungeon", "farm"]] = "safe"
    map_icon_url: Optional[str] = None
    map_x: Optional[float] = None
    map_y: Optional[float] = None
    sort_order: int = 0
    # FEAT-154 rule 18 — curated starting points for character creation.
    is_starting: bool = False
    starting_blurb: Optional[str] = Field(None, max_length=2000)
    # FEAT-213: a port (ships stop here); null = not a port.
    is_port: Optional[bool] = None
    # FEAT-213: a sea zone (hidden country only); null = not a zone.
    is_sea_zone: Optional[bool] = None
    # FEAT-213: the zone a port opens to (ports only); null / 0 = none.
    port_sea_zone_id: Optional[int] = Field(None, ge=0)
    # FEAT-216: a customs post («Таможня»); null = not a post. Refused on ships / sea zones (400).
    is_customs: Optional[bool] = None
    # FEAT-217: a pirate haven; null = not a haven. Ports only, never with is_customs (400).
    is_pirate_haven: Optional[bool] = None

class LocationCreateResponse(BaseModel):
    id: int
    name: str
    district_id: Optional[int] = None
    region_id: Optional[int] = None
    parent_id: Optional[int] = None
    description: Optional[str] = ""
    image_url: Optional[str] = ""
    recommended_level: Optional[int] = 1
    quick_travel_marker: Optional[bool] = False
    no_quick_move: Optional[bool] = False
    is_port: bool = False
    is_sea_zone: bool = False
    port_sea_zone_id: Optional[int] = None
    is_customs: bool = False
    is_pirate_haven: bool = False
    marker_type: str = "safe"
    map_icon_url: Optional[str] = None
    map_x: Optional[float] = None
    map_y: Optional[float] = None

class LocationUpdate(BaseModel):
    name: Optional[str] = None
    district_id: Optional[int] = None
    region_id: Optional[int] = None
    type: Optional[Literal["location", "subdistrict"]] = None
    image_url: Optional[str] = ""
    recommended_level: Optional[int] = 1
    quick_travel_marker: Optional[bool] = False
    no_quick_move: Optional[bool] = False
    description: Optional[str] = ""
    parent_id: Optional[int] = None
    marker_type: Optional[Literal["safe", "dangerous", "dungeon", "farm"]] = None
    map_icon_url: Optional[str] = None
    map_x: Optional[float] = None
    map_y: Optional[float] = None
    # FEAT-154 rule 18 — curated starting points for character creation.
    is_starting: Optional[bool] = None
    starting_blurb: Optional[str] = Field(None, max_length=2000)
    # FEAT-213: null = leave as is; unflagging a port on a ship's route is refused (409).
    is_port: Optional[bool] = None
    # FEAT-213: null = leave as is (3.12 validations).
    is_sea_zone: Optional[bool] = None
    # FEAT-213: null = leave as is, 0 = clear, else the zone id (ports only).
    port_sea_zone_id: Optional[int] = Field(None, ge=0)
    # FEAT-216: customs post; null = leave as is. Refused on ships / sea zones (400).
    is_customs: Optional[bool] = None
    # FEAT-217: pirate haven; null = leave as is. Ports only, never with is_customs (400).
    is_pirate_haven: Optional[bool] = None

class LocationRead(BaseModel):
    id: int
    name: str
    type: str
    description: str
    recommended_level: int
    quick_travel_marker: bool
    no_quick_move: bool = False
    is_port: bool = False
    is_sea_zone: bool = False
    port_sea_zone_id: Optional[int] = None
    is_customs: bool = False
    is_pirate_haven: bool = False
    image_url: Optional[str] = None
    parent_id: Optional[int] = None
    marker_type: str = "safe"
    map_icon_url: Optional[str] = None
    map_x: Optional[float] = None
    map_y: Optional[float] = None
    sort_order: int = 0

    class Config:
        orm_mode = True
# -------------------------------
#   DISTRICT SCHEMAS
# -------------------------------
class DistrictBase(BaseModel):
    name: str
    description: str
    region_id: int
    recommended_level: Optional[int] = 1
    marker_type: Optional[Literal["safe", "dangerous", "dungeon", "farm"]] = "safe"
    x: Optional[float] = None
    y: Optional[float] = None
    image_url: Optional[str] = None
    map_icon_url: Optional[str] = None
    map_image_url: Optional[str] = None

class DistrictCreate(DistrictBase):
    entrance_location_id: Optional[int] = None
    parent_district_id: Optional[int] = None
    sort_order: int = 0

class DistrictUpdate(BaseModel):
    name: Optional[str]
    description: Optional[str]
    image_url: Optional[str]
    recommended_level: Optional[int]
    marker_type: Optional[Literal["safe", "dangerous", "dungeon", "farm"]] = None
    entrance_location_id: Optional[int]
    x: Optional[float]
    y: Optional[float]
    map_icon_url: Optional[str]
    map_image_url: Optional[str] = None
    parent_district_id: Optional[int] = None

class DistrictRead(BaseModel):
    id: int
    name: str
    description: str
    region_id: int
    parent_district_id: Optional[int] = None
    entrance_location_id: Optional[int] = None
    recommended_level: Optional[int] = 1
    marker_type: Optional[str] = "safe"
    x: Optional[float] = None
    y: Optional[float] = None
    image_url: Optional[str] = None
    map_icon_url: Optional[str] = None
    map_image_url: Optional[str] = None
    sort_order: int = 0
    locations: List[LocationRead] = []

    class Config:
        orm_mode = True

# -------------------------------
#   REGION SCHEMAS
# -------------------------------
class RegionBase(BaseModel):
    country_id: int
    name: str
    description: str
    map_image_url: str
    image_url: str
    entrance_location_id: Optional[int] = None
    jail_location_id: Optional[int] = None  # FEAT-198
    leader_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None

class RegionCreate(BaseModel):
    name: str
    description: str
    country_id: int
    entrance_location_id: Optional[int] = None
    leader_id: Optional[int] = None
    x: Optional[int] = 0
    y: Optional[int] = 0
    map_image_url: Optional[str] = None
    image_url: Optional[str] = None

class RegionUpdate(RecommendedLevelOverride):
    name: Optional[str] = None
    description: Optional[str] = None
    country_id: Optional[int] = None
    entrance_location_id: Optional[int] = None
    jail_location_id: Optional[int] = None  # FEAT-198: must belong to this region; null = no jail
    leader_id: Optional[int] = None
    x: Optional[int] = None
    y: Optional[int] = None
    map_image_url: Optional[str] = None
    image_url: Optional[str] = None

class RegionUpdateResponse(BaseModel):
    id: int
    country_id: int
    name: str
    description: str
    map_image_url: Optional[str] = None
    image_url: Optional[str] = None
    entrance_location_id: Optional[int] = None
    jail_location_id: Optional[int] = None  # FEAT-198
    leader_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    recommended_level_min: Optional[int] = None
    recommended_level_max: Optional[int] = None

    class Config:
        orm_mode = True

class RegionRead(BaseModel):
    id: int
    name: str
    description: str
    country_id: int
    entrance_location_id: Optional[int] = None
    jail_location_id: Optional[int] = None  # FEAT-198
    leader_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    map_image_url: Optional[str] = None
    image_url: Optional[str] = None
    districts: List[DistrictRead] = []

    class Config:
        orm_mode = True




# -------------------------------
#   PATH / WAYPOINT SCHEMAS
# -------------------------------
class PathWaypoint(BaseModel):
    x: float  # 0-100 percentage
    y: float  # 0-100 percentage

class PathDataUpdate(BaseModel):
    path_data: List[PathWaypoint]

class NeighborEdgeResponse(BaseModel):
    from_id: int
    to_id: int
    energy_cost: int
    path_data: Optional[List[PathWaypoint]] = None

    class Config:
        orm_mode = True

# -------------------------------
#   NEIGHBOR / POST SCHEMAS
# -------------------------------
class LocationNeighborCreate(BaseModel):
    neighbor_id: int
    energy_cost: int = 1
    path_data: Optional[List[PathWaypoint]] = None

class NeighborCostUpdate(BaseModel):
    """
    Changes only the stamina cost of an existing link.

    Exists as its own payload because add_neighbor overwrites path_data with
    NULL whenever it is not resupplied, which would silently destroy the
    waypoints drawn in the region map editor.
    """
    energy_cost: int

    @validator("energy_cost")
    def cost_must_be_sane(cls, value):  # noqa: N805
        if value < 0:
            raise ValueError("energy_cost не может быть отрицательным")
        if value > 1000:
            raise ValueError("energy_cost не может превышать 1000")
        return value


class LocationNeighbor(BaseModel):
    id: int
    location_id: int
    neighbor_id: int
    energy_cost: int

    class Config:
        orm_mode = True


class GateSpec(BaseModel):
    """One intent gate in a post (FEAT-145 v2): action + its chosen targets
    (mob/npc/player character_ids, gathering node_id, dungeon_id)."""
    action_type: str
    targets: List[int] = []


class PostCreate(BaseModel):
    character_id: int
    location_id: int
    content: str
    # FEAT-145: a post may declare multiple intent gates. Legacy single
    # post_type/targets are still accepted and normalised to one gate.
    gates: List[GateSpec] = []
    post_type: str = "regular"
    targets: List[int] = []

class PostResponse(BaseModel):
    id: int
    character_id: int
    location_id: int
    content: str
    created_at: datetime
    # FEAT-198: the guard encounter created by this move (move_and_post / quick_move only)
    law_encounter: Optional[dict] = None
    # FEAT-203: the guards did not notice the character on arrival (True only; absent / None otherwise)
    law_slipped: Optional[bool] = None

    class Config:
        orm_mode = True

class PostLikeRequest(BaseModel):
    character_id: int


class PostEditRequest(BaseModel):
    """Body of ``PUT /locations/posts/{post_id}`` (FEAT-159, Phase A).

    There is deliberately no ``post_type`` / ``targets`` here: the legacy
    single-gate shape is not accepted on this new path — there is no legacy
    client to support, and accepting it would open a second, differently
    validated way to name gates.

    ``gates`` (FEAT-159, Phase B) are gates to **add**. They do not fire: the
    edit files a moderation request and the mechanic unlocks only on approval.
    Gates the post already owns are never named here and can be neither changed
    nor removed.
    """
    content: str
    gates: List[GateSpec] = []


class PostEditResponse(BaseModel):
    id: int
    content: str
    length: int
    created_at: datetime
    # Optional since FEAT-160: saving byte-identical content is a no-op and must
    # NOT manufacture a fake «изменено», so a never-edited post that goes through
    # the editor unchanged still answers 200 with edited_at = null. Clients
    # already treat the post's edited_at as nullable.
    edited_at: Optional[datetime] = None
    # Derived, never stored: True only when the editor is not the post's author.
    edited_by_admin: bool = False
    # FEAT-159 Phase B — present only when the edit asked for new gates.
    gate_request_id: Optional[int] = None
    gate_request_status: Optional[str] = None   # always "pending" on creation

    class Config:
        orm_mode = True


class PostVersionEntry(BaseModel):
    """One version of a post's text, in the shape an admin thinks in (FEAT-160).

    The storage model is off by one — a ``post_versions`` row carries the editor
    and timestamp of the edit that *destroyed* its text. ``crud.get_post_versions``
    flips that once, server-side, so ``created_at`` / ``author_user_id`` here
    describe the edit that **produced** ``content``.
    """
    version_no: int
    content: str                            # raw stored HTML
    created_at: Optional[datetime] = None   # when this text became the post's text
    author_user_id: Optional[int] = None    # None for the post's untouched original
    author_username: Optional[str] = None   # None when the lookup fails / account gone
    is_current: bool = False

    class Config:
        orm_mode = True


class PostVersionHistory(BaseModel):
    """Full edit history of a post, ascending; the current text is last.

    ``original_available`` is False for a post edited before FEAT-160 shipped:
    its earliest wording is unrecoverable, and version 1 then carries
    ``created_at = null``. The UI must state that plainly instead of implying
    the post was never touched.
    """
    post_id: int
    post_edited_at: Optional[datetime] = None
    original_available: bool
    versions: List[PostVersionEntry]

    class Config:
        orm_mode = True


# -------------------------------
#   LOOKUP SCHEMAS
# -------------------------------
class LocationLookup(BaseModel):
    id: int
    name: str

class DistrictLookup(BaseModel):
    id: int
    name: str


class CountryDistrictRead(BaseModel):
    """FEAT-202: a district of a country for the prison select of the country edit form."""
    id: int
    name: str
    region_id: int
    region_name: str
    parent_district_id: Optional[int] = None
    location_count: int
    entrance_location_id: Optional[int] = None


# -------------------------------
#   AREA SCHEMAS
# -------------------------------
class AreaCreate(BaseModel):
    name: str
    description: str
    sort_order: int = 0

class AreaUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None

class AreaRead(BaseModel):
    id: int
    name: str
    description: str
    map_image_url: Optional[str] = None
    sort_order: int = 0

    class Config:
        orm_mode = True

class AreaWithCountries(AreaRead):
    countries: List[CountryRead] = []

    class Config:
        orm_mode = True

class AreaLookup(BaseModel):
    id: int
    name: str


# -------------------------------
#   CLICKABLE ZONE SCHEMAS
# -------------------------------
class ZonePoint(BaseModel):
    x: float
    y: float

class ClickableZoneCreate(BaseModel):
    parent_type: Literal["area", "country"]
    parent_id: int
    target_type: Literal["country", "region", "area"]
    target_id: int
    zone_data: List[ZonePoint]
    label: Optional[str] = None
    stroke_color: Optional[str] = None

class ClickableZoneUpdate(BaseModel):
    parent_type: Optional[Literal["area", "country"]] = None
    parent_id: Optional[int] = None
    target_type: Optional[Literal["country", "region", "area"]] = None
    target_id: Optional[int] = None
    zone_data: Optional[List[ZonePoint]] = None
    label: Optional[str] = None
    stroke_color: Optional[str] = None

class TargetLevel(BaseModel):
    min: Optional[int] = None
    max: Optional[int] = None
    is_manual: bool = False


class RecommendedLevelInfo(BaseModel):
    auto_min: Optional[int] = None
    auto_max: Optional[int] = None
    manual_min: Optional[int] = None
    manual_max: Optional[int] = None


class ClickableZoneRead(BaseModel):
    id: int
    parent_type: str
    parent_id: int
    target_type: str
    target_id: int
    zone_data: list
    label: Optional[str] = None
    stroke_color: Optional[str] = None
    precise_path: Optional[str] = None
    land_settings: Optional[dict] = None
    # Recommended level range of the target, attached by the zones route
    target_level: Optional[TargetLevel] = None

    @validator("land_settings", pre=True)
    def _parse_land_settings(cls, v):
        # Stored as JSON text by photo-service
        return json.loads(v) if isinstance(v, str) else v

    class Config:
        orm_mode = True


# -------------------------------
#   HIERARCHY TREE
# -------------------------------
class HierarchyNode(BaseModel):
    id: int
    name: str
    type: str
    marker_type: Optional[str] = None
    children: List['HierarchyNode'] = []


# -------------------------------
#   Forward references
# -------------------------------
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    DistrictRead.update_forward_refs()
    RegionRead.update_forward_refs()
    LocationRead.update_forward_refs()
    HierarchyNode.update_forward_refs()
else:
    DistrictRead.update_forward_refs()
    RegionRead.update_forward_refs()
    LocationRead.update_forward_refs()
    HierarchyNode.update_forward_refs()

# Добавляем схему для ответа при создании региона
class RegionCreateResponse(BaseModel):
    id: int
    name: str
    description: str
    country_id: int
    entrance_location_id: Optional[int] = None
    leader_id: Optional[int] = None
    x: Optional[int] = None
    y: Optional[int] = None
    map_image_url: Optional[str] = None
    image_url: Optional[str] = None

    class Config:
        orm_mode = True

class AdminPanelData(BaseModel):
    areas: List[AreaRead] = []
    countries: List[CountryRead]
    regions: List[RegionRead]

    class Config:
        orm_mode = True

class LocationNeighborResponse(BaseModel):
    neighbor_id: int
    energy_cost: int
    path_data: Optional[List[PathWaypoint]] = None

    class Config:
        orm_mode = True

class LocationNeighborsUpdate(BaseModel):
    neighbors: List[LocationNeighborCreate]

class PlayerInLocation(BaseModel):
    id: int
    name: str
    avatar: Optional[str] = None
    level: int = 1
    class_name: Optional[str] = None
    race_name: Optional[str] = None
    character_title: Optional[str] = ""
    character_title_rarity: Optional[str] = None
    user_id: Optional[int] = None
    # FEAT-180 stage 7: inside a house of this location ({house_id, house_name}; the room is not told).
    in_house: Optional[Dict[str, Any]] = None


class NpcInLocation(BaseModel):
    id: int
    name: str
    avatar: Optional[str] = None
    level: int = 1
    class_name: Optional[str] = None
    race_name: Optional[str] = None
    npc_role: Optional[str] = None
    # FEAT-204: a patrolling guard's departure bucket ('soon' | 'short' | 'long' | None) — pass-through only
    patrol_departure: Optional[str] = None

class NeighborClient(BaseModel):
    id: int
    name: str
    recommended_level: int
    image_url: Optional[str] = None
    energy_cost: int
    # FEAT-207: closed faction territory (None = open); allowed is viewer-aware only for the viewer's own character
    access_label: Optional[str] = None
    access_allowed: Optional[bool] = None
    # FEAT-213: a port <-> deck passage of a docked ship (not a LocationNeighbors row)
    passage: Optional[Literal["board", "disembark"]] = None
    ship_id: Optional[int] = None

class DockedShipClient(BaseModel):
    """FEAT-213: a ship docked in this port («У причала: …»)."""
    id: int
    name: str
    # FEAT-217: a player-owned ship (CS sea_ships.kind == 'owned'); false on an old CS schema.
    is_owned: bool = False

class ClientPost(BaseModel):
    post_id: int
    character_id: int
    character_photo: str
    character_title: str
    character_title_rarity: Optional[str] = None
    character_level: Optional[int] = None
    character_name: Optional[str]
    user_id: Optional[int] = None
    user_nickname: Optional[str] = None
    content: str
    length: int
    created_at: datetime
    likes_count: int = 0
    liked_by: List[int] = []
    # FEAT-145 item 7: intent gates declared in this post, {action_type: count}.
    gates: dict = {}
    # FEAT-159: gates added during an edit that are still awaiting moderation,
    # {action_type: count}. They grant nothing yet — only `gates` above does.
    # Only `pending` requests appear here.
    pending_gates: dict = {}
    # FEAT-159: the «изменено» marker. None on posts that were never edited.
    edited_at: Optional[datetime] = None
    # Derived in crud.get_post_details by comparing posts.edited_by_user_id with
    # the author's user_id. Degrades to False when that lookup fails, so a
    # character-service outage never falsely accuses an admin.
    edited_by_admin: bool = False

class LatestPostResponse(ClientPost):
    """A recent roleplay post enriched with its location, for the homepage
    activity widget. Extends ClientPost with location info so the client can
    render a location plate and link straight to the location."""
    location_id: int
    location_name: str


class LocationLootDrop(BaseModel):
    character_id: int
    item_id: int
    quantity: int = 1

class LocationLootPickup(BaseModel):
    character_id: int

class LocationLootItem(BaseModel):
    id: int
    location_id: int
    item_id: int
    quantity: int
    dropped_by_character_id: Optional[int] = None
    dropped_at: Optional[datetime] = None
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    item_type: Optional[str] = None

    class Config:
        orm_mode = True

class LocationClientDetails(BaseModel):
    id: int
    name: str
    type: str
    parent_id: Optional[int]
    description: str
    image_url: Optional[str]
    recommended_level: int
    quick_travel_marker: bool
    no_quick_move: bool = False
    is_port: bool = False
    # FEAT-213: sea zone flag, the ship whose deck this location is, ships at the pier
    is_sea_zone: bool = False
    port_sea_zone_id: Optional[int] = None
    # FEAT-216: a customs post
    is_customs: bool = False
    # FEAT-217: a pirate haven
    is_pirate_haven: bool = False
    ship_id: Optional[int] = None
    docked_ships: List[DockedShipClient] = []
    # FEAT-214: the port's sea zone is under an active storm («В море неспокойно»)
    sea_unrest: bool = False
    marker_type: Optional[str] = None
    district_id: Optional[int] = None
    region_id: Optional[int] = None
    # FEAT-152: breadcrumb names (Country / Region / District), additive & optional.
    country_id: Optional[int] = None
    country_name: Optional[str] = None
    region_name: Optional[str] = None
    district_name: Optional[str] = None
    is_favorited: bool = False
    neighbors: List[NeighborClient] = []
    players: List[PlayerInLocation] = []
    npcs: List[NpcInLocation] = []
    posts: List[ClientPost] = []
    loot: List[LocationLootItem] = []
    gathering_nodes: List["GatheringNodeClient"] = []

    class Config:
        orm_mode = True

class MovementPostRequest(BaseModel):
    character_id: int
    content: str
    # FEAT-145 gating (same as PostCreate).
    gates: List[GateSpec] = []
    post_type: str = "regular"
    targets: List[int] = []

class QuickMoveRequest(BaseModel):
    character_id: int

class NpcPostCreate(BaseModel):
    npc_id: int
    location_id: int
    content: str


# -------------------------------
#   GAME RULE SCHEMAS
# -------------------------------
# FEAT-173: the three guide sections. Same vocabulary as the DB ENUM and the URL slug.
RuleSection = Literal["site", "roleplay", "technobook"]


class GameRuleCreate(BaseModel):
    title: str
    section: RuleSection = "site"
    content: Optional[str] = None
    sort_order: int = 0

class GameRuleUpdate(BaseModel):
    title: Optional[str] = None
    section: Optional[RuleSection] = None
    content: Optional[str] = None
    sort_order: Optional[int] = None

class GameRuleRead(BaseModel):
    id: int
    title: str
    section: RuleSection
    image_url: Optional[str] = None
    content: Optional[str] = None
    sort_order: int
    created_at: datetime
    updated_at: datetime

    class Config:
        orm_mode = True

class GameRuleReorderItem(BaseModel):
    id: int
    sort_order: int

class GameRuleReorder(BaseModel):
    order: List[GameRuleReorderItem]


# -------------------------------
#   GAME TIME SCHEMAS
# -------------------------------
class ComputedGameTime(BaseModel):
    year: int
    segment_name: str
    segment_type: str
    week: Optional[int] = None
    is_transition: bool


class GameTimePublicResponse(BaseModel):
    epoch: datetime
    offset_days: int
    server_time: datetime
    computed: ComputedGameTime


class GameTimeAdminResponse(BaseModel):
    id: int
    epoch: datetime
    offset_days: int
    updated_at: datetime
    computed: ComputedGameTime
    server_time: datetime

    class Config:
        orm_mode = True


class GameTimeAdminUpdate(BaseModel):
    epoch: Optional[datetime] = None
    offset_days: Optional[int] = None
    target_year: Optional[int] = None
    target_segment: Optional[str] = None
    target_week: Optional[int] = None


# -------------------------------
#   SORT ORDER SCHEMAS
# -------------------------------
class SortOrderItem(BaseModel):
    id: int
    type: Literal["district", "location"]
    sort_order: int

class SortOrderUpdate(BaseModel):
    items: List[SortOrderItem]


# -------------------------------
#   FAVORITE / TAG SCHEMAS
# -------------------------------
class LocationFavoriteCreate(BaseModel):
    pass

class TagPlayerRequest(BaseModel):
    target_user_id: int
    sender_character_id: int


# -------------------------------
#   POST MODERATION SCHEMAS
# -------------------------------
class PostDeletionRequestCreate(BaseModel):
    reason: Optional[str] = None

class PostReportCreate(BaseModel):
    reason: Optional[str] = None

class PostDeletionRequestRead(BaseModel):
    id: int
    # Nullable since migration 037: deleting the post sets this to NULL instead
    # of cascading the moderation row away (FEAT-158, bug 4).
    post_id: Optional[int] = None
    user_id: int
    reason: Optional[str] = None
    status: str
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    post_content: Optional[str] = None
    post_character_id: Optional[int] = None
    post_location_id: Optional[int] = None
    post_character_name: Optional[str] = None
    post_created_at: Optional[datetime] = None
    requester_username: Optional[str] = None

    class Config:
        orm_mode = True

class PostReportRead(BaseModel):
    id: int
    # Nullable since migration 037 — see PostDeletionRequestRead.
    post_id: Optional[int] = None
    user_id: int
    reason: Optional[str] = None
    status: str
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    post_content: Optional[str] = None
    post_character_id: Optional[int] = None
    post_location_id: Optional[int] = None
    post_character_name: Optional[str] = None
    post_created_at: Optional[datetime] = None
    requester_username: Optional[str] = None

    class Config:
        orm_mode = True

class PostGateRequestRead(BaseModel):
    """A retro-added-gate moderation request (FEAT-159, T9).

    Mirrors `PostDeletionRequestRead` — same card fields, same «degrade to
    `None`» enrichment contract — plus the gate payload and `targets_resolved`.
    """
    id: int
    # Nullable since migration 039 follows the policy of 037: deleting the post
    # sets this to NULL instead of cascading the moderation row away.
    post_id: Optional[int] = None
    user_id: int
    character_id: int
    location_id: int
    # [{"action_type": "...", "targets": [...]}] — the gates to grant on approval.
    gates: List[dict] = []
    status: str
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    post_content: Optional[str] = None
    post_character_id: Optional[int] = None
    post_location_id: Optional[int] = None
    post_character_name: Optional[str] = None
    post_created_at: Optional[datetime] = None
    post_edited_at: Optional[datetime] = None
    post_location_name: Optional[str] = None
    requester_username: Optional[str] = None
    # {action_type: [{"id", "name", "state"}]} — best-effort enrichment so the
    # admin can judge the request (FEAT-159 section 3.9: show, never block).
    # Degrades to bare ids with «цель не найдена»; never rejects, never 500s.
    targets_resolved: dict = {}

    class Config:
        orm_mode = True

class PostModerationReview(BaseModel):
    action: str


# -------------------------------
#   DIALOGUE TREE SCHEMAS (Admin)
# -------------------------------
class DialogueOptionCreate(BaseModel):
    text: str
    next_node_index: Optional[int] = None
    sort_order: int = 0
    condition: Optional[dict] = None

# FEAT-218 R14: actions a dialogue node may carry, and the bounds of their `action_data`
DIALOGUE_ACTION_TYPES = (
    "give_quest", "open_shop", "heal", "teleport", "give_item", "give_gold", "give_xp",
    "start_battle", "train_skill",
)
DIALOGUE_GIFT_ACTIONS = frozenset({"give_item", "give_gold", "give_xp"})  # once per character per node
DIALOGUE_ITEM_QUANTITY_MAX = 100
DIALOGUE_AMOUNT_MAX = 100000          # give_gold / give_xp
DIALOGUE_HEAL_PRICE_MAX = 1000000
DIALOGUE_HEAL_AMOUNT_MAX = 1000000
_ID_MAX = 2_147_483_647


def _action_int(data: dict, key: str, lo: int, hi: int, message: str,
                required: bool = True, default=None):
    value = data.get(key, default)
    if value is None:
        if required:
            raise ValueError(message)
        return None
    # JSON numbers only: a bool is an int in Python, a float like 2.0 is accepted as 2
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(message)
        value = int(value)
    if not lo <= value <= hi:
        raise ValueError(message)
    return value


def normalize_dialogue_action(action_type: Optional[str], action_data: Optional[dict]):
    """FEAT-218 R14: `(action_type, action_data)` in canonical form, or ValueError (Russian).

    Shared by the tree save (422) and the action executor (400 for a legacy node saved before the
    validation existed). Unknown keys are dropped."""
    if action_type in (None, ""):
        return None, None
    if action_type not in DIALOGUE_ACTION_TYPES:
        raise ValueError("Неизвестный тип действия")
    data = action_data if isinstance(action_data, dict) else {}
    if action_type == "open_shop":
        return action_type, {}
    if action_type == "give_quest":
        return action_type, {"quest_id": _action_int(data, "quest_id", 1, _ID_MAX, "Выберите квест")}
    if action_type == "teleport":
        return action_type, {"location_id": _action_int(data, "location_id", 1, _ID_MAX,
                                                        "Выберите локацию телепорта")}
    if action_type == "start_battle":
        return action_type, {"mob_template_id": _action_int(data, "mob_template_id", 1, _ID_MAX,
                                                            "Выберите моба")}
    if action_type == "train_skill":
        return action_type, {"skill_id": _action_int(data, "skill_id", 1, _ID_MAX, "Выберите навык")}
    if action_type == "give_item":
        return action_type, {
            "item_id": _action_int(data, "item_id", 1, _ID_MAX, "Выберите предмет"),
            "quantity": _action_int(data, "quantity", 1, DIALOGUE_ITEM_QUANTITY_MAX,
                                    f"Количество — от 1 до {DIALOGUE_ITEM_QUANTITY_MAX}", default=1),
        }
    if action_type in ("give_gold", "give_xp"):
        what = "Сумма" if action_type == "give_gold" else "Опыт"
        return action_type, {"amount": _action_int(data, "amount", 1, DIALOGUE_AMOUNT_MAX,
                                                   f"{what} — от 1 до {DIALOGUE_AMOUNT_MAX}")}
    # heal: price 0 = free; amount None = to full health
    return action_type, {
        "price": _action_int(data, "price", 0, DIALOGUE_HEAL_PRICE_MAX,
                             f"Цена лечения — от 0 до {DIALOGUE_HEAL_PRICE_MAX}", default=0),
        "amount": _action_int(data, "amount", 1, DIALOGUE_HEAL_AMOUNT_MAX,
                              "Сколько лечит — целое число больше 0 или пусто (полностью)", required=False),
    }


class DialogueNodeCreate(BaseModel):
    # FEAT-218 R14: id of an existing node of this tree — its `claim_key` (one-off gifts) survives the re-save
    id: Optional[int] = None
    npc_text: str
    is_root: bool = False
    sort_order: int = 0
    action_type: Optional[str] = None
    action_data: Optional[dict] = None
    options: List[DialogueOptionCreate] = []

    @root_validator(skip_on_failure=True)
    def _action_shape(cls, values):
        values["action_type"], values["action_data"] = normalize_dialogue_action(
            values.get("action_type"), values.get("action_data"))
        return values

class DialogueTreeCreate(BaseModel):
    npc_id: int
    title: str
    is_active: bool = True
    nodes: List[DialogueNodeCreate] = []

class DialogueTreeUpdate(BaseModel):
    title: Optional[str] = None
    is_active: Optional[bool] = None
    nodes: Optional[List[DialogueNodeCreate]] = None

class DialogueOptionRead(BaseModel):
    id: int
    text: str
    next_node_id: Optional[int] = None
    sort_order: int = 0
    condition: Optional[dict] = None

    class Config:
        orm_mode = True

class DialogueNodeRead(BaseModel):
    id: int
    npc_text: str
    is_root: bool = False
    sort_order: int = 0
    action_type: Optional[str] = None
    action_data: Optional[dict] = None
    options: List[DialogueOptionRead] = []

    class Config:
        orm_mode = True

class DialogueTreeRead(BaseModel):
    id: int
    npc_id: int
    title: str
    is_active: bool
    created_at: datetime
    nodes: List[DialogueNodeRead] = []

    class Config:
        orm_mode = True

class DialogueTreeListItem(BaseModel):
    id: int
    npc_id: int
    title: str
    is_active: bool
    created_at: datetime

    class Config:
        orm_mode = True


# -------------------------------
#   DIALOGUE TREE SCHEMAS (Player)
# -------------------------------
class DialogueOptionResponse(BaseModel):
    id: int
    text: str
    next_node_id: Optional[int] = None

class DeliveryOffer(BaseModel):
    """FEAT-218 R7: an active `deliver` objective of the caller's character that this NPC takes."""
    progress_id: int
    objective_id: int
    quest_id: int
    quest_title: Optional[str] = None
    description: Optional[str] = None
    item_id: int
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    held: int = 0
    required: int


class DialogueNodeResponse(BaseModel):
    id: int
    npc_text: str
    action_type: Optional[str] = None
    action_data: Optional[dict] = None
    options: List[DialogueOptionResponse] = []
    is_end: bool = False
    # FEAT-218 R7: filled only by GET dialogue for the caller's own character
    deliveries: List[DeliveryOffer] = []


class DialogueActionRequest(BaseModel):
    character_id: int


class DialogueActionItem(BaseModel):
    item_id: int
    item_name: Optional[str] = None
    quantity: int


class DialogueActionResponse(BaseModel):
    """FEAT-218 R14: result of `POST /npcs/{npc}/dialogue/{node}/action`; only the action's own fields are set."""
    action_type: str
    success: bool = True
    message: str
    quest_id: Optional[int] = None
    location_id: Optional[int] = None
    battle_id: Optional[int] = None
    skill_id: Optional[int] = None
    item: Optional[DialogueActionItem] = None
    gold: Optional[int] = None
    xp: Optional[int] = None
    healed: Optional[int] = None
    price_paid: Optional[int] = None
    new_balance: Optional[int] = None


class DeliverRequest(BaseModel):
    character_id: int
    progress_id: int


class DeliverResponse(BaseModel):
    objective_id: int
    quest_id: int
    current_count: int
    target_count: int
    is_completed: bool
    message: str

class DialogueChooseRequest(BaseModel):
    option_id: int
    # FEAT-198: optional (backwards compatible); when sent, ownership + activity lock are checked
    character_id: Optional[int] = None


# -------------------------------
#   NPC SHOP SCHEMAS
# -------------------------------
# FEAT-183 admin bounds of a shop row (prices are BASE prices at region multiplier 1).
SHOP_MAX_PRICE = 1_000_000_000
SHOP_MAX_STOCK = 100_000
SHOP_DEFAULT_RESTOCK_TARGET = 10   # = econ_core.DEFAULT_RESTOCK_TARGET


class NpcShopItemCreate(BaseModel):
    item_id: int = Field(..., ge=1)
    buy_price: int = Field(..., ge=1, le=SHOP_MAX_PRICE)
    sell_price: int = Field(0, ge=0, le=SHOP_MAX_PRICE)       # 0 = the merchant does not buy this item
    stock: Optional[int] = Field(None, ge=0, le=SHOP_MAX_STOCK)  # null = unlimited (legacy merchants only)
    restock_target: int = Field(SHOP_DEFAULT_RESTOCK_TARGET, ge=0, le=SHOP_MAX_STOCK)

class NpcShopItemUpdate(BaseModel):
    """All optional; `stock` may be set to null explicitly (unlimited). Editing a row that was
    bought from players (origin='player') turns it into an admin row."""
    buy_price: Optional[int] = Field(None, ge=1, le=SHOP_MAX_PRICE)
    sell_price: Optional[int] = Field(None, ge=0, le=SHOP_MAX_PRICE)
    stock: Optional[int] = Field(None, ge=0, le=SHOP_MAX_STOCK)
    restock_target: Optional[int] = Field(None, ge=0, le=SHOP_MAX_STOCK)
    is_active: Optional[bool] = None

class NpcShopItemCore(BaseModel):
    """Fields shared by the player shop window and the admin editor rows."""
    id: int
    npc_id: int
    item_id: int
    buy_price: int
    sell_price: int
    stock: Optional[int] = None
    is_active: bool
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    item_type: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        orm_mode = True

class NpcShopItemPublicRead(NpcShopItemCore):
    """The public shop window: current prices and the item card, nothing personal.

    FEAT-183: `buy_price` / `sell_price` are the merchant's CURRENT prices (region multiplier for a
    living merchant and an on-market item, bid capped by the cheapest possible ask); `base_*` are the
    admin base prices; `stock` is effective (a living merchant's NULL = 0; NULL = unlimited only for a
    legacy merchant); `market` = the row is priced by the region; `price_level` low | normal | high;
    `living` = the merchant trades in the regional economy (own cash, finite stock).

    FEAT-171: this is the BASE and `NpcShopItemRead` extends it, so a future
    private field added to the personal price list cannot leak into the guest
    view by default (same inheritance direction as the user-service schemas).
    """
    base_buy_price: Optional[int] = None
    base_sell_price: Optional[int] = None
    in_stock: bool = True
    market: bool = False
    price_level: str = "normal"
    living: bool = False

class PriceReason(BaseModel):
    """FEAT-197: why a personal price differs from the shop price. `percent` is signed in the player's
    favour: + discount (or nothing), − markup on a purchase / cut of the merchant's bid on a sale."""
    source: Literal["charisma", "reputation"]
    percent: float
    label: str

class NpcShopItemRead(NpcShopItemPublicRead):
    """The personal price list — `discounted_buy_price` is derived from the
    character's `charisma` and region reputation and is therefore a private number
    (FEAT-171). FEAT-197: it may be GREATER than `buy_price` (reputation markup);
    `price_reasons` explains the difference."""
    discounted_buy_price: Optional[int] = None
    price_reasons: List[PriceReason] = []

class NpcShopItemAdminRead(NpcShopItemCore):
    """Admin shop editor row (FEAT-183): base prices + the merchant's current market prices.

    `group` / `off_market` — the item's effective goods group; `market` — the row is priced by the
    region (living merchant, on-market item); `ask` / `bid` — current selling / buying price per item
    (bid 0 = the merchant does not buy it).
    """
    restock_target: int = 0
    origin: str = "admin"
    updated_at: Optional[datetime] = None
    group: Optional[str] = None
    off_market: bool = True
    market: bool = False
    ask: Optional[int] = None
    bid: Optional[int] = None

class MerchantGroupRead(BaseModel):
    code: str
    name: str

class MerchantMarketRead(BaseModel):
    """GET /locations/admin/npc-shop/{npc_id}/market — how the merchant trades right now.

    living = trades in the regional economy (own cash, region prices); otherwise `reason` is one of
    not_npc | dead | no_location | dungeon | no_region | not_simulated and the shop works as before.
    """
    npc_id: int
    living: bool
    reason: Optional[str] = None
    region_id: Optional[int] = None
    region_name: Optional[str] = None
    location_id: Optional[int] = None
    tax_rate: Optional[float] = None
    cash: int = 0
    buys_groups: List[MerchantGroupRead] = []

# FEAT-183: one shop request moves at most this many items.
SHOP_MAX_QUANTITY = 999

class ShopBuyRequest(BaseModel):
    character_id: int = Field(..., ge=1)
    shop_item_id: int = Field(..., ge=1)
    quantity: int = Field(1, ge=1, le=SHOP_MAX_QUANTITY)

class ShopSellRequest(BaseModel):
    character_id: int = Field(..., ge=1)
    item_id: int = Field(..., ge=1)
    quantity: int = Field(1, ge=1, le=SHOP_MAX_QUANTITY)

class ShopSellOfferRead(BaseModel):
    """GET /npcs/{npc_id}/shop/sell-offers row: a bag item this merchant buys now."""
    item_id: int
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    unit_price: int
    max_quantity: int
    # FEAT-197 A1: the merchant's bid before the reputation cut (= unit_price without one) + why
    base_unit_price: Optional[int] = None
    price_reasons: List[PriceReason] = []

class FenceOfferRead(BaseModel):
    """FEAT-211 A13: a stolen bale of the bag this fence buys now (no reputation cut, no outlaw
    refusal — the fence serves criminals)."""
    item_id: int
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    group_code: str
    group_name: str
    unit_price: int
    max_quantity: int

class ShopTransactionResponse(BaseModel):
    success: bool
    message: str
    new_balance: Optional[int] = None
    item_name: Optional[str] = None
    quantity: int = 0
    total_price: int = 0
    # net charisma + reputation percent of a purchase (negative with a markup); 0 on a sale
    discount_percent: float = 0
    price_reasons: List[PriceReason] = []


# -------------------------------
#   FEAT-197 reputation gate fields
# -------------------------------
REPUTATION_REWARD_LIMIT = 1000


def validate_tier_code(code: Optional[str]) -> Optional[str]:
    """'' / None -> None (no gate); one of the 8 fixed tier codes -> itself; else a Russian ValueError."""
    import reputation_core
    if code is None:
        return None
    code = str(code).strip()
    if not code:
        return None
    if code not in reputation_core.TIER_CODES:
        raise ValueError("Неизвестная ступень репутации")
    return code


# FEAT-199: fame for completing a quest (NULL = the default, 0 = none)
FAME_REWARD_LIMIT = 1000


def validate_fame_tier_code(code: Optional[str]) -> Optional[str]:
    """'' / None -> None (no gate); one of the 5 fixed fame codes -> itself; else a Russian ValueError."""
    import fame_read
    if code is None:
        return None
    code = str(code).strip()
    if not code:
        return None
    if code not in fame_read.FAME_TIER_CODES:
        raise ValueError("Неизвестная ступень славы")
    return code


# FEAT-205: faction points for completing a quest — [{faction_id, points}]
FACTION_POINTS_LIMIT = 10000
FACTION_POINTS_MAX_ENTRIES = 5


class QuestFactionPoints(BaseModel):
    faction_id: int = Field(..., ge=1)
    points: int = Field(..., ge=-FACTION_POINTS_LIMIT, le=FACTION_POINTS_LIMIT)

    @validator("points")
    def _not_zero(cls, value):
        if value == 0:
            raise ValueError("Очки фракции в награде не могут быть равны нулю")
        return value


def validate_faction_points_rewards(value):
    """None / [] -> None; at most 5 entries, unique faction ids."""
    if not value:
        return None
    if len(value) > FACTION_POINTS_MAX_ENTRIES:
        raise ValueError(f"Не больше {FACTION_POINTS_MAX_ENTRIES} фракций в награде")
    ids = [entry.faction_id for entry in value]
    if len(ids) != len(set(ids)):
        raise ValueError("Фракция в награде указана дважды")
    return value


# -------------------------------
#   QUEST SCHEMAS (Admin)
# -------------------------------
# FEAT-218 R9: objective types an admin may save (`kill` is gone — migration 064 mapped the old rows)
QUEST_OBJECTIVE_TYPES = (
    "kill_mob", "kill_mob_any", "kill_mob_tier", "defeat_npc", "defeat_any", "collect", "talk_to",
    "visit_location", "write_posts", "write_post_in_location", "write_chars", "write_chars_in_location",
    "complete_quest", "deliver", "custom",
)
# target_id is required for these ...
QUEST_OBJECTIVE_TARGET_REQUIRED = frozenset({
    "kill_mob", "kill_mob_tier", "collect", "deliver", "talk_to", "complete_quest",
    "write_post_in_location", "write_chars_in_location",
})
# ... optional (NULL = any) for these, and must be NULL for every other type
QUEST_OBJECTIVE_TARGET_OPTIONAL = frozenset({"defeat_npc", "visit_location"})
QUEST_OBJECTIVE_TIER_MIN = 1   # kill_mob_tier: 1 normal, 2 elite, 3 boss
QUEST_OBJECTIVE_TIER_MAX = 3
QUEST_OBJECTIVE_COUNT_MAX = 100000
QUEST_PROGRESS_INCREMENT_MAX = 1000000
QUEST_EVENT_BATCH_MAX = 500
QUEST_SOURCE_KEY_MAX_LENGTH = 128


class QuestObjectiveCreate(BaseModel):
    # FEAT-218 R4: the id of an existing objective of this quest — kept on save so player progress survives
    id: Optional[int] = None
    description: str
    objective_type: str
    target_id: Optional[int] = None
    # FEAT-218 R7: `deliver` only — NPC who takes the item (NULL = the quest giver)
    target_npc_id: Optional[int] = None
    target_count: conint(ge=1, le=QUEST_OBJECTIVE_COUNT_MAX) = 1
    sort_order: int = 0

    @validator("objective_type")
    def _known_type(cls, value):
        if value not in QUEST_OBJECTIVE_TYPES:
            raise ValueError("Неизвестный тип задачи")
        return value

    @root_validator(skip_on_failure=True)
    def _target_shape(cls, values):
        otype = values.get("objective_type")
        target_id = values.get("target_id")
        if otype in QUEST_OBJECTIVE_TARGET_REQUIRED:
            if target_id is None:
                raise ValueError("Для этого типа задачи нужно указать цель")
        elif otype not in QUEST_OBJECTIVE_TARGET_OPTIONAL and target_id is not None:
            raise ValueError("Для этого типа задачи цель не указывается")
        if otype == "kill_mob_tier" and not (QUEST_OBJECTIVE_TIER_MIN <= target_id <= QUEST_OBJECTIVE_TIER_MAX):
            raise ValueError("Тир моба: 1 — обычный, 2 — элитный, 3 — босс")
        if values.get("target_npc_id") is not None and otype != "deliver":
            raise ValueError("НПС-получатель задаётся только для задачи «Доставить»")
        return values

class QuestObjectiveRead(BaseModel):
    id: int
    quest_id: int
    description: str
    objective_type: str
    target_id: Optional[int] = None
    target_npc_id: Optional[int] = None
    target_count: int = 1
    sort_order: int = 0

    class Config:
        orm_mode = True

class QuestCreate(BaseModel):
    npc_id: int
    title: str
    description: Optional[str] = None
    quest_type: str = 'standard'
    min_level: int = 1
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[dict]] = None  # [{item_id, quantity}]
    is_active: bool = True
    objectives: List[QuestObjectiveCreate] = []
    reputation_reward: Optional[int] = Field(None, ge=-REPUTATION_REWARD_LIMIT, le=REPUTATION_REWARD_LIMIT)
    min_reputation_tier: Optional[str] = None
    min_fame_tier: Optional[str] = None
    fame_reward: Optional[int] = Field(None, ge=0, le=FAME_REWARD_LIMIT)
    # FEAT-205: faction quest, the rank needed, faction points for completing (existence checked in crud)
    faction_id: Optional[int] = Field(None, ge=1)
    min_faction_rank_id: Optional[int] = Field(None, ge=1)
    faction_points_rewards: Optional[List[QuestFactionPoints]] = None

    _tier = validator("min_reputation_tier", pre=True, allow_reuse=True)(validate_tier_code)
    _fame_tier = validator("min_fame_tier", pre=True, allow_reuse=True)(validate_fame_tier_code)
    _faction_points = validator("faction_points_rewards", allow_reuse=True)(validate_faction_points_rewards)

class QuestUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    quest_type: Optional[str] = None
    min_level: Optional[int] = None
    reward_currency: Optional[int] = None
    reward_exp: Optional[int] = None
    reward_items: Optional[List[dict]] = None
    is_active: Optional[bool] = None
    objectives: Optional[List[QuestObjectiveCreate]] = None
    reputation_reward: Optional[int] = Field(None, ge=-REPUTATION_REWARD_LIMIT, le=REPUTATION_REWARD_LIMIT)
    min_reputation_tier: Optional[str] = None
    min_fame_tier: Optional[str] = None
    fame_reward: Optional[int] = Field(None, ge=0, le=FAME_REWARD_LIMIT)
    # FEAT-205: faction quest, the rank needed, faction points for completing (existence checked in crud)
    faction_id: Optional[int] = Field(None, ge=1)
    min_faction_rank_id: Optional[int] = Field(None, ge=1)
    faction_points_rewards: Optional[List[QuestFactionPoints]] = None

    _tier = validator("min_reputation_tier", pre=True, allow_reuse=True)(validate_tier_code)
    _fame_tier = validator("min_fame_tier", pre=True, allow_reuse=True)(validate_fame_tier_code)
    _faction_points = validator("faction_points_rewards", allow_reuse=True)(validate_faction_points_rewards)

class QuestRead(BaseModel):
    id: int
    npc_id: int
    title: str
    description: Optional[str] = None
    quest_type: str = 'standard'
    min_level: int = 1
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[dict]] = None
    is_active: bool = True
    created_at: Optional[datetime] = None
    reputation_reward: Optional[int] = None
    min_reputation_tier: Optional[str] = None
    min_fame_tier: Optional[str] = None
    fame_reward: Optional[int] = None
    faction_id: Optional[int] = None
    min_faction_rank_id: Optional[int] = None
    faction_points_rewards: Optional[List[dict]] = None
    objectives: List[QuestObjectiveRead] = []

    class Config:
        orm_mode = True

class QuestListItem(BaseModel):
    id: int
    npc_id: int
    title: str
    quest_type: str = 'standard'
    min_level: int = 1
    is_active: bool = True
    created_at: Optional[datetime] = None

    class Config:
        orm_mode = True


# -------------------------------
#   QUEST SCHEMAS (Player)
# -------------------------------
class QuestAcceptRequest(BaseModel):
    character_id: int

class QuestCompleteRequest(BaseModel):
    character_id: int

class QuestAbandonRequest(BaseModel):
    character_id: int

class QuestProgressUpdateRequest(BaseModel):
    character_id: int
    quest_id: int
    objective_id: int
    increment: int = 1


class QuestAutoProgressRequest(BaseModel):
    character_id: int
    event_type: str  # kill_mob, kill_mob_any, visit_location, write_posts, ... (collect/deliver/custom ignored)
    increment: conint(ge=1, le=QUEST_PROGRESS_INCREMENT_MAX) = 1
    target_id: Optional[int] = None  # mob_template_id, location_id, npc_id, quest_id, etc.
    meta: Optional[dict] = None  # additional data (e.g. {"tier": "boss"})


class QuestProgressBatchRequest(BaseModel):
    """FEAT-218: many quest events in one transaction; a repeated `source_key` is a no-op."""
    source_key: Optional[constr(min_length=1, max_length=QUEST_SOURCE_KEY_MAX_LENGTH)] = None
    events: conlist(QuestAutoProgressRequest, min_items=1, max_items=QUEST_EVENT_BATCH_MAX)


class QuestProgressBatchResponse(BaseModel):
    duplicate: bool = False
    updated: int = 0


class ObjectiveProgressRead(BaseModel):
    objective_id: int
    description: str
    objective_type: str
    target_id: Optional[int] = None
    target_npc_id: Optional[int] = None
    target_count: int = 1
    current_count: int = 0
    is_completed: bool = False
    # FEAT-218: collect / deliver — how many of the item the character holds in the bag now
    held: Optional[int] = None


class QuestRewardItemRead(BaseModel):
    item_id: int
    quantity: int = 1
    item_name: Optional[str] = None
    item_image: Optional[str] = None


class RewardGrantRead(BaseModel):
    """FEAT-218 R13: a reward item of a completed quest that has not reached the inventory yet."""
    grant_id: int
    character_quest_id: int
    quest_id: int
    quest_title: Optional[str] = None
    item_id: int
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    quantity: int
    status: str  # pending | failed | failed_permanent (dismissed ones are not listed)
    attempts: int = 0


class RewardRetryRequest(BaseModel):
    character_id: int


class RewardDismissResponse(BaseModel):
    grant_id: int
    status: str


class RewardRetryResponse(BaseModel):
    granted: List[int] = []
    still_pending: List[RewardGrantRead] = []


class AdminProgressObjectiveRead(BaseModel):
    progress_id: int
    objective_id: int
    description: str
    objective_type: str
    current_count: int
    target_count: int
    is_completed: bool
    # `collect`: the live bag count (current_count / is_completed are derived from it)
    held: Optional[int] = None


class AdminQuestHolderRead(BaseModel):
    character_quest_id: int
    character_id: int
    character_name: Optional[str] = None
    accepted_at: Optional[datetime] = None
    objectives: List[AdminProgressObjectiveRead] = []


class AdminQuestProgressPage(BaseModel):
    total: int
    items: List[AdminQuestHolderRead] = []


class AdminProgressToggleRequest(BaseModel):
    completed: bool

class ActiveQuestRead(BaseModel):
    id: int
    quest_id: int
    title: str
    description: Optional[str] = None
    quest_type: str
    npc_id: int
    status: str
    accepted_at: Optional[datetime] = None
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[QuestRewardItemRead]] = None
    objectives: List[ObjectiveProgressRead] = []

    class Config:
        orm_mode = True

class QuestCompleteResponse(BaseModel):
    success: bool
    message: str
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[QuestRewardItemRead]] = None
    new_balance: Optional[int] = None
    # FEAT-218 R13: reward items not delivered yet (retry from the journal)
    pending_rewards: List[RewardGrantRead] = []

class QuestAvailableRead(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    quest_type: str = 'standard'
    min_level: int = 1
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[dict]] = None
    objectives: List[QuestObjectiveRead] = []
    player_status: str = 'available'  # available, active, completed
    # FEAT-218 R11: a daily quest done today — when it can be taken again (UTC)
    available_again_at: Optional[datetime] = None
    min_reputation_tier: Optional[str] = None
    min_fame_tier: Optional[str] = None
    # FEAT-205: faction_id / min_faction_rank_id / faction_points_rewards are deliberately NOT exposed here
    # (they would leak secret factions' ids and points to every player); admins see them in QuestRead.
    # FEAT-197: «Нужна репутация: X» when the NPC or quest tier gate is not met (the quest cannot be taken)
    # FEAT-199: «Нужна слава: X» when the fame gate is not met (the reputation reason takes precedence)
    locked_reason: Optional[str] = None


# -------------------------------
#   ARCHIVE CATEGORY SCHEMAS
# -------------------------------
class ArchiveCategoryCreate(BaseModel):
    name: str
    slug: str
    description: Optional[str] = None
    sort_order: int = 0

class ArchiveCategoryUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None

class ArchiveCategoryRead(BaseModel):
    id: int
    name: str
    slug: str
    description: Optional[str] = None
    sort_order: int
    created_at: datetime
    updated_at: datetime

    class Config:
        orm_mode = True

class ArchiveCategoryWithCount(ArchiveCategoryRead):
    article_count: int = 0


# -------------------------------
#   ARCHIVE ARTICLE SCHEMAS
# -------------------------------
class ArchiveArticleCreate(BaseModel):
    title: str
    slug: str
    content: Optional[str] = None
    summary: Optional[str] = None
    cover_image_url: Optional[str] = None
    cover_text_color: Optional[str] = None
    is_featured: bool = False
    featured_sort_order: int = 0
    category_ids: List[int] = []

class ArchiveArticleUpdate(BaseModel):
    title: Optional[str] = None
    slug: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    cover_image_url: Optional[str] = None
    cover_text_color: Optional[str] = None
    is_featured: Optional[bool] = None
    featured_sort_order: Optional[int] = None
    category_ids: Optional[List[int]] = None

class ArchiveArticleRead(BaseModel):
    id: int
    title: str
    slug: str
    content: Optional[str] = None
    summary: Optional[str] = None
    cover_image_url: Optional[str] = None
    cover_text_color: Optional[str] = None
    is_featured: bool
    featured_sort_order: int
    created_by_user_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    categories: List[ArchiveCategoryRead] = []

    class Config:
        orm_mode = True

class ArchiveArticleListItem(BaseModel):
    """Lightweight schema for list views — no content field."""
    id: int
    title: str
    slug: str
    summary: Optional[str] = None
    cover_image_url: Optional[str] = None
    cover_text_color: Optional[str] = None
    is_featured: bool
    featured_sort_order: int
    created_at: datetime
    updated_at: datetime
    categories: List[ArchiveCategoryRead] = []

    class Config:
        orm_mode = True

class ArchiveArticlePreview(BaseModel):
    """Minimal schema for hover preview tooltips."""
    id: int
    title: str
    slug: str
    summary: Optional[str] = None
    cover_image_url: Optional[str] = None

    class Config:
        orm_mode = True

class ArchiveSearchResult(BaseModel):
    articles: List[ArchiveArticleListItem]
    total: int


# -------------------------------
#   CHARACTER POST STATS SCHEMAS
# -------------------------------
class CharacterPostStats(BaseModel):
    count: int
    last_date: Optional[datetime] = None

class CharacterPostStatsResponse(BaseModel):
    stats: Dict[str, CharacterPostStats]


# -------------------------------
#   TRANSITION ARROW SCHEMAS
# -------------------------------
class TransitionArrowCreate(BaseModel):
    region_id: int
    target_region_id: int
    x: Optional[float] = None
    y: Optional[float] = None
    label: Optional[str] = None
    rotation: Optional[float] = 0

class TransitionArrowUpdate(BaseModel):
    x: Optional[float] = None
    y: Optional[float] = None
    label: Optional[str] = None
    rotation: Optional[float] = None

class TransitionArrowRead(BaseModel):
    id: int
    region_id: int
    target_region_id: int
    target_region_name: Optional[str] = None
    paired_arrow_id: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    label: Optional[str] = None
    rotation: Optional[float] = None

    class Config:
        orm_mode = True

class TransitionArrowCreateResponse(BaseModel):
    arrow: TransitionArrowRead
    paired_arrow: TransitionArrowRead

class ArrowNeighborCreate(BaseModel):
    location_id: int
    energy_cost: int = 0
    path_data: Optional[List[PathWaypoint]] = None

class ArrowNeighborRead(BaseModel):
    id: int
    location_id: int
    arrow_id: int
    energy_cost: int
    path_data: Optional[List[PathWaypoint]] = None

    class Config:
        orm_mode = True

class ArrowEdgeResponse(BaseModel):
    location_id: int
    arrow_id: int
    energy_cost: int
    path_data: Optional[List[PathWaypoint]] = None

    class Config:
        orm_mode = True


# -------------------------------
#   FLOATING STRUCTURES (FEAT-123)
# -------------------------------
def _validate_route_json(v: Any) -> List[Dict[str, float]]:
    if not isinstance(v, list):
        raise ValueError("route_json должен быть списком точек")
    cleaned: List[Dict[str, float]] = []
    for i, point in enumerate(v):
        if not isinstance(point, dict):
            raise ValueError(f"route_json[{i}] должен быть объектом {{x, y}}")
        if 'x' not in point or 'y' not in point:
            raise ValueError(f"route_json[{i}] должен содержать поля x и y")
        try:
            x = float(point['x'])
            y = float(point['y'])
        except (TypeError, ValueError):
            raise ValueError(f"route_json[{i}].x и .y должны быть числами")
        if not (0 <= x <= 100) or not (0 <= y <= 100):
            raise ValueError(f"route_json[{i}] x и y должны быть в диапазоне [0, 100]")
        cleaned.append({"x": x, "y": y})
    return cleaned


class FloatingStructureBase(BaseModel):
    name: str
    description: Optional[str] = None
    icon_url: Optional[str] = None
    route_json: List[Dict[str, float]] = []
    speed: float
    started_at: Optional[datetime] = None
    internal_district_id: Optional[int] = None
    area_id: Optional[int] = None

    @validator('route_json', pre=True, always=True)
    def _vroute(cls, v):
        if v is None:
            return []
        return _validate_route_json(v)

    @validator('speed')
    def _vspeed(cls, v):
        if v is None or v <= 0:
            raise ValueError("speed должен быть больше 0")
        return v

    @validator('name')
    def _vname(cls, v):
        if not v or not v.strip():
            raise ValueError("name не должно быть пустым")
        if len(v) > 120:
            raise ValueError("name не должно превышать 120 символов")
        return v


class FloatingStructureCreate(FloatingStructureBase):
    pass


class FloatingStructureUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    icon_url: Optional[str] = None
    route_json: Optional[List[Dict[str, float]]] = None
    speed: Optional[float] = None
    started_at: Optional[datetime] = None
    internal_district_id: Optional[int] = None
    area_id: Optional[int] = None

    @validator('route_json')
    def _vroute(cls, v):
        if v is None:
            return v
        return _validate_route_json(v)

    @validator('speed')
    def _vspeed(cls, v):
        if v is None:
            return v
        if v <= 0:
            raise ValueError("speed должен быть больше 0")
        return v

    @validator('name')
    def _vname(cls, v):
        if v is None:
            return v
        if not v.strip():
            raise ValueError("name не должно быть пустым")
        if len(v) > 120:
            raise ValueError("name не должно превышать 120 символов")
        return v


class FloatingStructureRead(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    icon_url: Optional[str] = None
    route_json: List[Dict[str, float]]
    speed: float
    started_at: datetime
    internal_district_id: Optional[int] = None
    area_id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class FloatingStructurePublicRead(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    icon_url: Optional[str] = None
    route_json: List[Dict[str, float]]
    speed: float
    started_at: datetime
    server_now: datetime
    internal_district_id: Optional[int] = None
    area_id: Optional[int] = None

    class Config:
        orm_mode = True


# -------------------------------
#   SEA GEOGRAPHY (FEAT-213)
# -------------------------------
class SeaPortRead(BaseModel):
    id: int
    name: str
    region_id: Optional[int] = None
    region_name: Optional[str] = None
    country_id: Optional[int] = None
    country_name: Optional[str] = None
    area_id: Optional[int] = None
    port_sea_zone_id: Optional[int] = None
    port_sea_zone_name: Optional[str] = None


class SeaZoneRead(BaseModel):
    id: int
    name: str
    region_id: Optional[int] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None
    neighbor_ids: List[int] = []


class ShipDeckCreate(BaseModel):
    """FEAT-217 §3.8 L1: character-service creates (or renames an orphan) deck for a bought ship."""
    region_id: int = Field(..., ge=1)
    name: str = Field(..., min_length=1, max_length=100)
    image_url: Optional[str] = Field(None, max_length=512)
    # An orphan deck to reuse (renamed + image set); null = create a new location.
    location_id: Optional[int] = Field(None, ge=1)

    @validator('name')
    def _name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('Название палубы не может быть пустым')
        return v


class ShipDeckOut(BaseModel):
    location_id: int
    name: str


# -------------------------------
#   GATHERING NODE — ADMIN SCHEMAS (FEAT-128)
# -------------------------------
# FEAT-165: "ingredient" is gathered without a tool (see crud.TOOLLESS_GATHER_CATEGORIES).
GatheringCategory = Literal["ore", "herb", "wood", "ingredient"]


class GatheringNodeAdminCreate(BaseModel):
    """Admin payload for creating a gathering node on a location."""

    node_name: str
    category: GatheringCategory
    result_item_id: int
    result_quantity_per_gather: int = 1
    stamina_per_gather: int
    daily_bank_max: int
    allow_concurrent_gather: bool = False
    is_enabled: bool = True

    @validator('node_name')
    def _vname(cls, v):
        if v is None or not v.strip():
            raise ValueError("Название ноды не может быть пустым")
        if len(v) > 120:
            raise ValueError("Название ноды не должно превышать 120 символов")
        return v.strip()

    @validator('result_item_id')
    def _vresult_item_id(cls, v):
        if v is None or v <= 0:
            raise ValueError("result_item_id должен быть положительным числом")
        return v

    @validator('result_quantity_per_gather')
    def _vqty(cls, v):
        if v is None or v < 1:
            raise ValueError("result_quantity_per_gather должно быть >= 1")
        return v

    @validator('stamina_per_gather')
    def _vstamina(cls, v):
        if v is None or v < 1:
            raise ValueError("stamina_per_gather должно быть >= 1")
        return v

    @validator('daily_bank_max')
    def _vbank(cls, v):
        if v is None or v < 1:
            raise ValueError("daily_bank_max должно быть >= 1")
        return v


class GatheringNodeAdminUpdate(BaseModel):
    """Admin payload for partial-update of a gathering node. All fields optional."""

    node_name: Optional[str] = None
    category: Optional[GatheringCategory] = None
    result_item_id: Optional[int] = None
    result_quantity_per_gather: Optional[int] = None
    stamina_per_gather: Optional[int] = None
    daily_bank_max: Optional[int] = None
    allow_concurrent_gather: Optional[bool] = None
    is_enabled: Optional[bool] = None

    @validator('node_name')
    def _vname(cls, v):
        if v is None:
            return v
        if not v.strip():
            raise ValueError("Название ноды не может быть пустым")
        if len(v) > 120:
            raise ValueError("Название ноды не должно превышать 120 символов")
        return v.strip()

    @validator('result_item_id')
    def _vresult_item_id(cls, v):
        if v is None:
            return v
        if v <= 0:
            raise ValueError("result_item_id должен быть положительным числом")
        return v

    @validator('result_quantity_per_gather')
    def _vqty(cls, v):
        if v is None:
            return v
        if v < 1:
            raise ValueError("result_quantity_per_gather должно быть >= 1")
        return v

    @validator('stamina_per_gather')
    def _vstamina(cls, v):
        if v is None:
            return v
        if v < 1:
            raise ValueError("stamina_per_gather должно быть >= 1")
        return v

    @validator('daily_bank_max')
    def _vbank(cls, v):
        if v is None:
            return v
        if v < 1:
            raise ValueError("daily_bank_max должно быть >= 1")
        return v


class GatheringNodeAdmin(BaseModel):
    """Admin read-shape for a gathering node, enriched with cross-service item info."""

    id: int
    location_id: int
    node_name: str
    category: str
    result_item_id: int
    result_quantity_per_gather: int
    stamina_per_gather: int
    daily_bank_max: int
    current_bank: int
    allow_concurrent_gather: bool
    depleted_at: Optional[datetime] = None
    restore_at: Optional[datetime] = None
    is_enabled: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    # Cross-service joined fields from items table (inventory-service-owned)
    result_item_name: Optional[str] = None
    result_item_image: Optional[str] = None
    result_item_type: Optional[str] = None

    class Config:
        orm_mode = True


# -------------------------------
#   GATHERING — CLIENT-FACING SCHEMAS (FEAT-128 task #11)
# -------------------------------
class ActiveGatherer(BaseModel):
    """Per-character entry inside `GatheringNodeClient.active_sessions`.

    Cross-service fields (`character_name`, `character_avatar_url`) are
    enriched on the locations-service side via the existing players-by-location
    lookup or `/{character_id}/short_info` fallback. Both may be empty strings
    if the character lookup failed (best-effort enrichment).
    """

    session_id: int
    character_id: int
    character_name: Optional[str] = ""
    character_avatar_url: Optional[str] = None
    started_at: Optional[datetime] = None
    complete_at: datetime

    class Config:
        orm_mode = True


class GatheringNodeClient(BaseModel):
    """Player-facing shape of a gathering node, surfaced inside
    `LocationClientDetails.gathering_nodes`. Mirrors section 3.1 of FEAT-128.

    `result_item_*` fields are joined from the shared `items` table (owned by
    inventory-service). `active_sessions` lists currently-active sessions on
    this node with character-name/avatar enriched in batch.
    """

    id: int
    node_name: str
    category: str
    result_item_id: int
    result_item_name: Optional[str] = None
    result_item_image: Optional[str] = None
    result_item_type: Optional[str] = None
    result_quantity_per_gather: int
    stamina_per_gather: int
    base_seconds: int
    current_bank: int
    daily_bank_max: int
    allow_concurrent_gather: bool
    # FEAT-165: False for toolless categories (ingredient) — the UI starts
    # gathering directly without the tool picker.
    tool_required: bool = True
    depleted_at: Optional[datetime] = None
    restore_at: Optional[datetime] = None
    is_enabled: bool
    active_sessions: List[ActiveGatherer] = []

    class Config:
        orm_mode = True


# Resolve forward reference: `LocationClientDetails` declares
# `gathering_nodes: List["GatheringNodeClient"]` before this class exists.
LocationClientDetails.update_forward_refs(GatheringNodeClient=GatheringNodeClient)


# -------------------------------
#   GATHERING — START SESSION SCHEMAS (FEAT-128 task #14)
# -------------------------------
class GatheringStatusRequest(BaseModel):
    """Internal batch check (FEAT-144 Ф3): which of these characters are busy
    gathering (so they aren't pulled into a group fight)."""
    character_ids: List[int] = []


class GatheringStatusResponse(BaseModel):
    gathering_character_ids: List[int] = []


class ActionGateConsume(BaseModel):
    """Internal (FEAT-145): consume an action gate before an action fires."""
    character_id: int
    location_id: int
    action_type: str
    target_ref: Optional[int] = None


class StartGatheringRequest(BaseModel):
    """Player-facing request body for POST /gathering-nodes/{node_id}/start.

    `tool_inventory_item_id` is nullable — null means "gather without a tool"
    (lenient mode per FEAT-128 §3.6: rank speed/stamina bonuses still apply,
    only tool bonuses are zeroed and ×2 time penalty is added).
    """

    character_id: int
    tool_inventory_item_id: Optional[int] = None

    @validator('character_id')
    def _vcid(cls, v):
        if v is None or v <= 0:
            raise ValueError("character_id должен быть положительным числом")
        return v

    @validator('tool_inventory_item_id')
    def _vtool(cls, v):
        if v is None:
            return v
        if v <= 0:
            raise ValueError("tool_inventory_item_id должен быть положительным числом")
        return v


class NodeStateAfter(BaseModel):
    """Snapshot of node-side state immediately after a successful gather start.

    `current_bank` is unchanged on start (bank only decrements at finalize per
    FEAT-128 §3.5.1 step 15). `active_sessions_count` reflects the number of
    sessions on the node with `status='active'` and `complete_at > NOW()`
    AFTER the new session has been inserted (i.e. includes the just-created
    one).
    """

    current_bank: int
    active_sessions_count: int


class StartGatheringResponse(BaseModel):
    """Player-facing response for POST /gathering-nodes/{node_id}/start.

    Mirrors the contract in FEAT-128 §3.1.1. `effective_*` fields are the
    snapshot of the bonuses used at start, persisted on the session row so
    later admin edits to the node never affect the in-flight calculation.

    Spec-required fields: `tool_durability_at_start` and `auto_post_id`
    (added in Review #1 fix). `effective_stamina_bonus_pct` and
    `node_state_after` are additive debug info kept for the frontend's
    optional consumption — frontend ignores unknown fields.
    """

    session_id: int
    node_id: int
    character_id: int
    started_at: datetime
    complete_at: datetime
    effective_seconds: int
    effective_stamina_paid: int
    effective_speed_bonus_pct: float
    effective_double_chance_pct: float
    effective_stamina_bonus_pct: float
    tool_inventory_item_id: Optional[int] = None
    tool_durability_at_start: Optional[int] = None
    status: str
    auto_post_id: Optional[int] = None
    node_state_after: NodeStateAfter

    class Config:
        orm_mode = True


# -------------------------------
#   GATHERING — CANCEL SESSION SCHEMAS (FEAT-128 task #15)
# -------------------------------
class CancelGatheringRequest(BaseModel):
    """Request body for the player-facing manual cancel endpoint."""
    character_id: int

    @validator('character_id')
    def _vcid(cls, v):
        if v is None or v <= 0:
            raise ValueError("character_id должен быть положительным числом")
        return v


class CancelGatheringInternalRequest(BaseModel):
    """Request body for the internal cancel-gathering endpoint (called by
    battle-service when a battle interrupts the victim's gathering).

    `reason` (FEAT-162 §3.8) lets a non-battle caller — the admin teleport —
    say why the session died, so the row is not mislabelled
    `interrupted_by_battle`. Omitting it preserves today's behaviour exactly,
    which is what keeps the battle-service caller unchanged.
    """
    character_id: int
    reason: Optional[str] = None

    @validator('character_id')
    def _vcid(cls, v):
        if v is None or v <= 0:
            raise ValueError("character_id должен быть положительным числом")
        return v


class CancelGatheringResponse(BaseModel):
    """Response shape for both cancel endpoints. `cancelled=False` is only
    used by the internal cancel when no active session existed (idempotent
    no-op). The manual cancel raises 400 in that case instead.
    """
    cancelled: bool
    session_id: Optional[int] = None
    stamina_refunded: Optional[int] = None
    reason: Optional[str] = None


# -------------------------------
#   CHARACTER LEFT LOCATION — SHARED CLEANUP (FEAT-162 task #4)
# -------------------------------
class CharacterLeftLocationRequest(BaseModel):
    """Body of `POST /locations/internal/character-left-location`.

    `from_location_id` is the location the character is leaving. It is
    optional because a character may have had no location at all (freshly
    created, or pulled out of a dungeon) — in that case there is nothing to
    expire and both cleanups are skipped.
    """
    character_id: int
    from_location_id: Optional[int] = None

    @validator('character_id')
    def _v_char(cls, v):
        if v is None or v <= 0:
            raise ValueError("character_id должен быть положительным числом")
        return v

    @validator('from_location_id')
    def _v_loc(cls, v):
        if v is not None and v <= 0:
            raise ValueError("from_location_id должен быть положительным числом")
        return v


class CharacterLeftLocationResponse(BaseModel):
    """Result of the shared cleanup. The counts are how many rows this very
    call flipped, so a repeated (idempotent) call reports zeros.
    """
    ok: bool
    gates_expired: int
    gate_requests_expired: int
    party_pruned: bool


# -------------------------------
#   GATHERING — POLL ACTIVE GATHERING SCHEMAS (FEAT-128 task #16)
# -------------------------------
class LastFinishedSessionInfo(BaseModel):
    """One-shot completion summary returned by the poll endpoint when a
    session was finalized DURING THE CURRENT REQUEST. Subsequent polls return
    `last_finished_session: null` — the client renders this as a toast.

    Field names match the frontend `FinishedGatheringSummary` interface in
    `services/frontend/app-chaldea/src/types/gathering.ts`:
      * `session_id` (was `id`)
      * `xp_gained`  (was `xp_awarded`)
      * `rank_up_to: int | None` (replaces `rank_up: bool` + `new_rank`).
        Truthy <=> rank changed; null <=> no rank-up this session.
      * `skill_slug` and `tool_durability_remaining` are added per spec.
    """
    session_id: int
    node_id: Optional[int] = None
    node_name: str = ""
    result_item_id: Optional[int] = None
    result_item_name: Optional[str] = None
    result_quantity: int
    xp_gained: int
    skill_slug: Optional[str] = None
    rank_up_to: Optional[int] = None
    tool_durability_remaining: Optional[int] = None
    tool_broke: bool
    status: str

    class Config:
        orm_mode = True


class ActiveGatheringResponse(BaseModel):
    """Top-level poll response for
    `GET /locations/characters/{cid}/active_gathering`.

    Per FEAT-128 §3.1.1 the active-session fields are FLAT on the top-level
    object (no nested `session` wrapper). This matches the frontend
    discriminated union `ActiveGatheringSession | NoActiveGatheringResponse`
    in `types/gathering.ts`. When `active=false`, the active-only fields are
    omitted (None).
    """
    active: bool
    # Active-only fields (populated when active=True):
    session_id: Optional[int] = None
    node_id: Optional[int] = None
    node_name: Optional[str] = None
    location_id: Optional[int] = None
    started_at: Optional[datetime] = None
    complete_at: Optional[datetime] = None
    remaining_seconds: Optional[int] = None
    stamina_paid: Optional[int] = None
    tool_inventory_item_id: Optional[int] = None
    effective_speed_bonus_pct: Optional[float] = None
    effective_double_chance_pct: Optional[float] = None
    effective_stamina_bonus_pct: Optional[float] = None
    # Toast trigger — only populated on the first poll after a finalize.
    last_finished_session: Optional[LastFinishedSessionInfo] = None

    class Config:
        orm_mode = True




# ---------------------------------------------------------------------------
#   FEAT-154 — STARTING POINTS & ORIGIN COUNTRIES
# ---------------------------------------------------------------------------
ARCHIVE_SLUG_REGEX = r"^[a-z0-9-]+$"


class StartingPointRead(BaseModel):
    """Одна курируемая стартовая точка (rule 19).

    Отдаётся только для локаций с ``is_starting = 1`` — полный каталог
    локаций через этот контракт не публикуется.
    """
    id: int
    name: str
    image_url: Optional[str] = None
    starting_blurb: Optional[str] = None
    district_name: Optional[str] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None
    sort_order: int = 0
    # FEAT-155 — подсказка, а не ограничение: точка рекомендована происхождению
    # из ?origin_id. Без этого параметра поле всегда False.
    is_recommended: bool = False

    class Config:
        orm_mode = True


class LocationSearchResult(BaseModel):
    """FEAT-155 rule 6 — поиск локации по названию для админского экрана.

    Хлебные крошки обязательны: без них десяток «Ворот» неразличим.
    """
    id: int
    name: str
    image_url: Optional[str] = None
    district_name: Optional[str] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None
    is_starting: bool = False

    class Config:
        orm_mode = True


class OriginStartingPointsUpdate(BaseModel):
    """Полная замена набора рекомендованных точек происхождения (FEAT-155)."""
    location_ids: List[int] = Field(default_factory=list, max_items=200)

    @validator("location_ids")
    def _positive_ids(cls, v):
        for loc_id in v or []:
            if loc_id is None or loc_id <= 0:
                raise ValueError("Идентификатор локации должен быть положительным.")
        return v


class OriginCountryRead(BaseModel):
    """Публичная карточка происхождения (rules 8-10).

    Поле ``Countries.description`` здесь принципиально не используется
    (rule 4) — справочник несёт собственный ``summary``.
    """
    id: int
    name: str
    emblem_url: Optional[str] = None
    map_image_url: Optional[str] = None
    summary: Optional[str] = None
    skitaltsy_attitude: Optional[str] = None
    archive_slug: Optional[str] = None
    sort_order: int = 0

    class Config:
        orm_mode = True


class OriginCountryAdminRead(OriginCountryRead):
    """То же самое плюс флаг мягкого удаления — только для админки."""
    is_active: bool = True

    class Config:
        orm_mode = True


class OriginCountryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    emblem_url: Optional[str] = Field(None, max_length=255)
    map_image_url: Optional[str] = Field(None, max_length=255)
    summary: Optional[str] = Field(None, max_length=5000)
    skitaltsy_attitude: Optional[str] = Field(None, max_length=5000)
    archive_slug: Optional[str] = Field(None, max_length=255, regex=ARCHIVE_SLUG_REGEX)
    is_active: bool = True
    sort_order: int = 0

    @validator("name")
    def _name_not_blank(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("Название происхождения не может быть пустым.")
        return v


class OriginCountryUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    emblem_url: Optional[str] = Field(None, max_length=255)
    map_image_url: Optional[str] = Field(None, max_length=255)
    summary: Optional[str] = Field(None, max_length=5000)
    skitaltsy_attitude: Optional[str] = Field(None, max_length=5000)
    archive_slug: Optional[str] = Field(None, max_length=255, regex=ARCHIVE_SLUG_REGEX)
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None

    @validator("name")
    def _name_not_blank(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("Название происхождения не может быть пустым.")
        return v


# -------------------------------
#   POST DRAFT SCHEMAS (FEAT-156)
# -------------------------------
class PostDraftSave(BaseModel):
    """Тело автосохранения черновика (PUT /locations/{location_id}/draft)."""
    character_id: int
    content: str


class PostDraftRead(BaseModel):
    """Полный черновик — отдаётся по одному, вместе с текстом."""
    id: int
    character_id: int
    location_id: int
    content: str
    is_sent: bool      # sent_at IS NOT NULL
    is_active: bool    # active == 1
    created_at: datetime
    updated_at: datetime

    class Config:
        orm_mode = True


class PostDraftListItem(BaseModel):
    """Строка списка «Черновики». Намеренно без ``content``: десять длинных
    ролевых постов — слишком тяжёлый ответ для панели, где читают по одному."""
    id: int
    location_id: int
    location_name: Optional[str] = None
    preview: str       # обычный текст, первые DRAFT_PREVIEW_LENGTH символов
    char_count: int    # длина обычного текста
    is_sent: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        orm_mode = True
