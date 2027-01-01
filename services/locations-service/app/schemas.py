import json
import unicodedata
from pydantic import BaseModel, Field, validator, root_validator, conint, constr, conlist, condecimal
from typing import Optional, List, Literal, Dict, Any
from datetime import datetime
from decimal import Decimal
from npc_purposes import NPC_PURPOSES  # FEAT-246


def _trim_or_none(value: Optional[str]) -> Optional[str]:
    """FEAT-250: a trimmed optional text; blank → None."""
    if value is None:
        return None
    value = " ".join(str(value).split())
    return value or None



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
    # FEAT-250: the genitive of the name («Холма Эха») for the movement feed; "" / null = none (auto-inflected).
    name_genitive: Optional[str] = Field(None, max_length=255)

    @validator("name_genitive")
    def _trim_genitive_create(cls, v):
        return _trim_or_none(v)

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
    # FEAT-250: the genitive of the name; "" / null in the body = clear. Renaming without it clears it too.
    name_genitive: Optional[str] = Field(None, max_length=255)

    @validator("name_genitive")
    def _trim_genitive_update(cls, v):
        return _trim_or_none(v)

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
    # FEAT-250
    name_genitive: Optional[str] = None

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


# FEAT-237: at most this many quest objectives can be selected in one post
POST_QUEST_OBJECTIVES_MAX = 20


class GateSpec(BaseModel):
    """One intent gate in a post (FEAT-145 v2): action + its chosen targets
    (mob/npc/player character_ids, gathering node_id, dungeon_id)."""
    action_type: str
    targets: List[int] = []


# FEAT-238: the «Навык» gate — max skills per post (each skill once)
POST_SKILLS_MAX = 10


class PostSkillUseIn(BaseModel):
    """FEAT-238: one skill used in a post; ``target_character_id`` only for peaceful effects (None = RP mark)."""
    skill_id: conint(gt=0)
    target_character_id: Optional[conint(gt=0)] = None


class SkillMarkApplied(BaseModel):
    character_id: int
    resource: str
    amount: int


class SkillMark(BaseModel):
    """FEAT-238: a skill used in a post (card on the post; snapshot at publication)."""
    skill_id: int
    name: str
    image: Optional[str] = None
    level: int = 0
    perk_names: List[str] = []
    target_character_id: Optional[int] = None
    target_name: Optional[str] = None
    applied: List[SkillMarkApplied] = []


class LetterMark(BaseModel):
    """FEAT-249 stage 3: «вскрыла письмо с печатью «…»» under the post that opened a letter (never its text)."""
    seal_name: str
    text: str


class PostSkillPeacefulAmount(BaseModel):
    resource: str
    amount: int


class PostSkillPeaceful(BaseModel):
    self_: List[PostSkillPeacefulAmount] = Field([], alias="self")
    target: List[PostSkillPeacefulAmount] = []

    class Config:
        allow_population_by_field_name = True


class PostSkillOption(BaseModel):
    skill_id: int
    name: str
    skill_image: Optional[str] = None
    skill_type: Optional[str] = None
    level: int = 0
    perk_names: List[str] = []
    cost_mana: int = 0
    cost_energy: int = 0
    cooldown: int = 0
    cooldown_remaining: int = 0
    unavailable_reason: Optional[str] = None
    targeting: str = "none"
    peaceful: PostSkillPeaceful = PostSkillPeaceful()


class PostSkillTarget(BaseModel):
    character_id: int
    name: str
    avatar: Optional[str] = None
    is_self: bool = False
    disabled_reason: Optional[str] = None


class PostSkillOptionsResponse(BaseModel):
    current_mana: int = 0
    current_energy: int = 0
    skills: List[PostSkillOption] = []
    targets: List[PostSkillTarget] = []


# FEAT-246: «цель обращения» — the gate sub-choice per NPC addressed with `npc_dialogue`
NPC_PURPOSES_MAX = 10


class NpcPurposeIn(BaseModel):
    """FEAT-246: why the author addresses an NPC (key of ``npc_purposes.NPC_PURPOSES``). Advisory only."""
    npc_id: conint(ge=1)
    purpose: str

    @validator("purpose")
    def _known_purpose(cls, value):
        if value not in NPC_PURPOSES:
            raise ValueError("Неизвестная цель обращения к жителю")
        return value


class NpcPurposeMark(BaseModel):
    """FEAT-246: on the player's source post — shown in its «Диалог с НПС» gate chip."""
    npc_id: int
    purpose: str
    label: str
    npc_name: Optional[str] = None   # feed only (the create response has no names)


class AiReplyAction(BaseModel):
    key: str
    label: str


class AiReplyOfferedQuest(BaseModel):
    quest_id: int
    title: str


class AiReplyMark(BaseModel):
    """FEAT-246: on an NPC reply post written by the AI. Buttons are for ``character_id`` only."""
    source_post_id: int
    character_id: int              # the addressed character
    purpose: str
    purpose_label: str
    actions: List[AiReplyAction] = []   # snapshot at reply time, chosen purpose first; excludes 'chat'
    offered_quest: Optional[AiReplyOfferedQuest] = None


class NpcPurposeOption(BaseModel):
    key: str
    label: str


class NpcCapabilitiesResponse(BaseModel):
    """FEAT-246 §3.4-C: ``GET /locations/npcs/{npc_id}/capabilities``."""
    npc_id: int
    ai_replies: bool
    purposes: List[NpcPurposeOption]
    has_dialogue: bool
    quartermaster_state: Optional[str] = None


class QuestChoiceIn(BaseModel):
    """FEAT-257: the decision a post makes at a fork («Решение: <житель>»). ``option_key`` identifies the answer
    by its effect and words (``quest_choices.option_key``); ``quest_id`` only picks the error text."""
    npc_id: conint(gt=0)
    quest_id: conint(gt=0)
    option_key: constr(regex=r"^[0-9a-f]{40}$")


class ChoiceMark(BaseModel):
    """FEAT-257: public mark of a decision post — never the text of the chosen answer."""
    npc_id: int
    npc_name: Optional[str] = None


class ChoiceGift(BaseModel):
    """FEAT-257: what the NPC handed over right after the decision (create response only)."""
    message: str
    pending: bool = False   # not delivered yet — the sweep retries


class TalkProgress(BaseModel):
    """FEAT-257: a `talk_to` objective this post counted (create response only)."""
    npc_id: int
    npc_name: Optional[str] = None
    quest_id: int
    quest_title: str = ""
    ai_replies: bool = False


class TalkChoice(BaseModel):
    option_key: str
    quest_id: int
    quest_title: str = ""
    text: str


class TalkOffer(BaseModel):
    """FEAT-257 §3.8: which quests of the NPC may be taken now: `open` = the whole list, `single` = `quest_id`."""
    mode: str = "open"
    quest_id: Optional[int] = None
    quest_title: Optional[str] = None
    pending: bool = False
    hint: Optional[str] = None


class TalkStateResponse(BaseModel):
    """FEAT-257: ``GET /locations/npcs/{npc_id}/talk-state`` (owner only)."""
    npc_id: int
    npc_name: Optional[str] = None
    choices: List[TalkChoice] = []
    choices_blocked_reason: Optional[str] = None
    offer: TalkOffer = TalkOffer()


class OwnPostChoice(BaseModel):
    """FEAT-257: the exact decision of the author's own post."""
    post_id: int
    quest_title: str = ""
    text: str


class PostCreate(BaseModel):
    character_id: int
    location_id: int
    content: str
    # FEAT-145: a post may declare multiple intent gates. Legacy single
    # post_type/targets are still accepted and normalised to one gate.
    gates: List[GateSpec] = []
    post_type: str = "regular"
    targets: List[int] = []
    # FEAT-237: the author's `rp_post` quest objectives this post is written for (strict: only these advance).
    quest_objective_ids: conlist(conint(gt=0), max_items=POST_QUEST_OBJECTIVES_MAX) = []
    # FEAT-238: skills used in this post (each once; resolved / priced server-side)
    skill_uses: conlist(PostSkillUseIn, max_items=POST_SKILLS_MAX) = []
    # FEAT-246: «цель обращения» per NPC target of the `npc_dialogue` gate (ignored by the edit path)
    npc_purposes: conlist(NpcPurposeIn, max_items=NPC_PURPOSES_MAX) = []
    # FEAT-249 stage 3: «Вскрыть письмо» — the character's own sealed letter (by its quest id) this post opens
    open_letter_quest_id: Optional[conint(gt=0)] = None
    # FEAT-257: the decision this post makes (one per post; ignored by the edit path)
    quest_choice: Optional[QuestChoiceIn] = None
    # FEAT-259: `deliver` objectives (progress ids) whose items this post hands to an addressed NPC
    deliver_progress_ids: conlist(conint(gt=0), max_items=5) = []


class QuestMark(BaseModel):
    """FEAT-237: a quest objective a post was written for (badge on the post card)."""
    quest_title: str
    objective_id: int
    # FEAT-243: the chip's type and the characters it costs (the edit modal's budget)
    objective_type: str = "rp_post"
    min_chars: int = 0
    # FEAT-244: the gate the chip requires (its cost is inside `min_chars` — the edit modal's budget)
    intent: Optional[str] = None
    intent_target_id: Optional[int] = None


class PostQuestOption(BaseModel):
    """FEAT-237: one «Задания» chip of the post composer — an eligible `rp_post` objective or (stage 1b) a post
    counter (`write_posts` / `write_post_in_location` / `write_chars` / `write_chars_in_location`, min_chars =
    the 300 characters such a chip reserves)."""
    objective_id: int
    objective_type: str = "rp_post"
    character_quest_id: int
    quest_id: int
    quest_title: str
    description: Optional[str] = None
    min_chars: int
    intent: Optional[str] = None
    intent_target_id: Optional[int] = None
    intent_target_name: Optional[str] = None
    current_count: int
    target_count: int
    party: bool = False
    # FEAT-244 (edit options only): the post already holds the gate unit this chip requires; None = composer
    intent_held: Optional[bool] = None


class PostQuestOptionsResponse(BaseModel):
    options: List[PostQuestOption] = []
    # FEAT-259: «Передать: <предмет>» chips; [] while editing a post
    deliveries: List["PostDeliveryOption"] = []


class HandOverResult(BaseModel):
    """FEAT-259: one hand-over of a just-created post. `status`: received / already / failed."""
    progress_id: int
    npc_id: int
    npc_name: str
    quest_id: int
    quest_title: str
    item_name: str
    quantity: int
    status: str
    message: str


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
    # FEAT-237: quest objectives this post was written for
    quest_marks: List[QuestMark] = []
    # FEAT-238: skills used in this post
    skill_marks: List[SkillMark] = []
    # FEAT-249 stage 3: the letter this post opened (the plate)
    letter_marks: List[LetterMark] = []
    # FEAT-246: purposes chosen for addressed NPCs / the AI-reply mark of an NPC reply post
    npc_purposes: List[NpcPurposeMark] = []
    ai_reply: Optional[AiReplyMark] = None
    # FEAT-257: «Решение: <житель>» (public) + what only the author's create response carries
    choice_mark: Optional[ChoiceMark] = None
    quest_update: Optional["QuestUpdateNotice"] = None
    choice_gift: Optional[ChoiceGift] = None
    talk_progress: List[TalkProgress] = []
    # FEAT-259: what became of the «Передать» chips (create response only)
    hand_overs: List[HandOverResult] = []

    @validator("quest_marks", "skill_marks", "letter_marks", "npc_purposes", "talk_progress", "hand_overs", pre=True)
    def _quest_marks_list(cls, value):
        # an ORM `Post` has no such attribute — whatever orm_mode reads that is not a list means «none»
        return value if isinstance(value, list) else []

    @validator("ai_reply", pre=True)
    def _ai_reply_mark(cls, value):
        # same idea: an ORM `Post` (or a test double) carries no real mark — anything but a mark/dict means «none»
        return value if isinstance(value, (dict, AiReplyMark)) else None

    @validator("choice_mark", "quest_update", "choice_gift", pre=True)
    def _choice_fields(cls, value):
        return value if isinstance(value, (dict, BaseModel)) else None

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
    # FEAT-243: the post's FULL quest chip set (recorded + new). None = unchanged (old clients). Recorded chips
    # cannot be dropped (400); new ones are added and credited within an hour of publication.
    quest_objective_ids: Optional[List[int]] = None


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
    # FEAT-243: quest objectives this edit added to the post (and credited)
    quest_objectives_added: List[int] = []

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

class LocationSearchItem(BaseModel):
    """Header search: a location a player can see (no hidden country, no sea zone)."""
    id: int
    name: str
    image_url: Optional[str] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None


class RuleSearchItem(BaseModel):
    """Header search: a guide article title, without its content."""
    id: int
    title: str
    section: str


class DistrictLookup(BaseModel):
    id: int
    name: str


class RegionLookup(BaseModel):
    """FEAT-219: region picker of the quest editor (FEAT-279: + country, for the recipe menu)."""
    id: int
    name: str
    country_id: Optional[int] = None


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
    # FEAT-237: quest objectives this post was written for ([{quest_title, objective_id}])
    quest_marks: List[QuestMark] = []
    # FEAT-238: skills used in this post ([SkillMark])
    skill_marks: List[SkillMark] = []
    # FEAT-249 stage 3: the letter this post opened ([LetterMark])
    letter_marks: List[LetterMark] = []
    # FEAT-246: purposes chosen for addressed NPCs ([NpcPurposeMark]) / AI-reply mark (NPC reply posts only)
    npc_purposes: List[NpcPurposeMark] = []
    ai_reply: Optional[AiReplyMark] = None
    # FEAT-257: «Решение: <житель>» — the NPC only, never the chosen answer
    choice_mark: Optional[ChoiceMark] = None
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


class PostsFeedResponse(BaseModel):
    """FEAT-266: one page of the «Живая лента» page. ``next_before_id`` is the cursor for the next page
    (``GET /locations/posts/feed?before_id=…``); None when ``has_more`` is false."""
    items: List[LatestPostResponse]
    has_more: bool
    next_before_id: Optional[int] = None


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
    # FEAT-222: switched-on quest boards (public data; drives the «Доска» tab)
    boards: List["QuestBoardClient"] = []

    class Config:
        orm_mode = True


class QuestBoardClient(BaseModel):
    """FEAT-222: a switched-on quest board in `LocationClientDetails.boards`."""
    id: int
    name: str
    description: Optional[str] = None


class MovementPostRequest(BaseModel):
    character_id: int
    content: str
    # FEAT-145 gating (same as PostCreate).
    gates: List[GateSpec] = []
    post_type: str = "regular"
    targets: List[int] = []
    # FEAT-237: same as PostCreate (objectives of the DESTINATION location)
    quest_objective_ids: conlist(conint(gt=0), max_items=POST_QUEST_OBJECTIVES_MAX) = []
    # FEAT-238: same as PostCreate (targets on the DESTINATION location)
    skill_uses: conlist(PostSkillUseIn, max_items=POST_SKILLS_MAX) = []
    # FEAT-246: same as PostCreate (NPC targets of the `npc_dialogue` gate on the DESTINATION location)
    npc_purposes: conlist(NpcPurposeIn, max_items=NPC_PURPOSES_MAX) = []
    # FEAT-249 stage 3: same as PostCreate
    open_letter_quest_id: Optional[conint(gt=0)] = None
    # FEAT-257: same as PostCreate (never together with a real move)
    quest_choice: Optional[QuestChoiceIn] = None
    # FEAT-259: `deliver` objectives (progress ids) whose items this post hands to an addressed NPC
    deliver_progress_ids: conlist(conint(gt=0), max_items=5) = []

class QuickMoveRequest(BaseModel):
    character_id: int


class QuickMoveResponse(BaseModel):
    """FEAT-250: the quick move no longer creates a post. `law_*` as in the move-and-post response (FEAT-198/203)."""
    detail: str
    character_id: int
    location_id: int
    law_encounter: Optional[dict] = None
    law_slipped: Optional[bool] = None

class NpcPostCreate(BaseModel):
    npc_id: int
    location_id: int
    content: str


# -------------------------------
#   GAME RULE SCHEMAS
# -------------------------------
# FEAT-173: the three guide sections. Same vocabulary as the DB ENUM and the URL slug.
RuleSection = Literal["site", "roleplay", "technobook"]


# `game_rules.content` is MySQL MEDIUMTEXT (migration 076): 16 777 215 BYTES (UTF-8 Cyrillic = 2 bytes / letter)
GAME_RULE_CONTENT_MAX_BYTES = 16_777_215
MSG_GAME_RULE_TOO_LONG = "Текст статьи слишком большой: не больше 16 МБ (сейчас {size} МБ)"


def _rule_content_fits(value):
    if value is not None:
        size = len(value.encode("utf-8"))
        if size > GAME_RULE_CONTENT_MAX_BYTES:
            raise ValueError(MSG_GAME_RULE_TOO_LONG.format(size=round(size / 1024 / 1024, 1)))
    return value


class GameRuleCreate(BaseModel):
    title: str
    section: RuleSection = "site"
    content: Optional[str] = None
    sort_order: int = 0

    _content_fits = validator("content", allow_reuse=True)(_rule_content_fits)

class GameRuleUpdate(BaseModel):
    title: Optional[str] = None
    section: Optional[RuleSection] = None
    content: Optional[str] = None
    sort_order: Optional[int] = None

    _content_fits = validator("content", allow_reuse=True)(_rule_content_fits)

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

class AiReplySource(BaseModel):
    """FEAT-246: the player's post an AI NPC reply answered (moderation of complaints)."""
    post_id: int
    character_name: Optional[str] = None
    content: Optional[str] = None   # None when the source post was deleted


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
    # FEAT-246 §3.4-F: the reported post is an AI reply → the player's post it answered (None otherwise)
    ai_source: Optional[AiReplySource] = None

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

class PostModerationCount(BaseModel):
    """FEAT-232: pending items per post-moderation queue (the «Модерация постов» admin tile counter)."""
    deletion_requests: int = 0
    reports: int = 0
    gate_requests: int = 0
    total: int = 0


class PostModerationReview(BaseModel):
    action: str


# -------------------------------
#   DIALOGUE TREE SCHEMAS (Admin)
# -------------------------------
# FEAT-220 §3.3: conditions on dialogue options (all-of records {kind, ...params, not}) and the branch effect
DIALOGUE_CONDITION_KINDS = (
    "quest_completed", "min_level", "reputation_tier", "fame_tier",
    "quest_active", "quest_stage", "quest_ending", "has_item",
    # FEAT-227: world memory — a world quest closed (any way) / closed with that ending, a unique mob dead
    "world_quest_closed", "world_quest_ending", "unique_mob_dead",
    # FEAT-251: character sex / class / race-or-subrace, a held title. NOT fail-condition kinds.
    # Keep equal to quest_requirements.DIALOGUE_CONDITION_KINDS (a kind missing there saves but never evaluates).
    "char_sex", "char_class", "char_race", "has_title",
)
CHARACTER_SEXES = ("male", "female", "genderless")  # = characters.sex ENUM
CHARACTER_CLASS_IDS_MAX = 5     # = quest_requirements.CLASS_IDS_MAX
CHARACTER_RACE_IDS_MAX = 10     # = quest_requirements.RACE_IDS_MAX
CHARACTER_SUBRACE_IDS_MAX = 20  # = quest_requirements.SUBRACE_IDS_MAX
WORLD_CONDITION_KINDS = ("world_quest_closed", "world_quest_ending", "unique_mob_dead")
DIALOGUE_CONDITIONS_MAX = 10
DIALOGUE_CONDITION_LEVEL_MAX = 1000
DIALOGUE_CONDITION_QUANTITY_MAX = 1000
DIALOGUE_EFFECT_SET_STAGE = "quest_set_stage"
DIALOGUE_EFFECT_FAIL = "quest_fail"  # FEAT-221 §3.2.2
DIALOGUE_EFFECT_TYPES = (DIALOGUE_EFFECT_SET_STAGE, DIALOGUE_EFFECT_FAIL)
DIALOGUE_EFFECT_FROM_MAX = 10
DIALOGUE_EFFECT_FAIL_TEXT_MAX = 255
# FEAT-221 §3.2.1: fail conditions of a quest / a stage (any-of, ≤10). `npc_dead` / `jailed` are new kinds;
# the rest reuse the FEAT-220 records (usually with `not`: «предмет утрачен», «репутация упала»).
FAIL_CONDITION_KINDS = (
    "npc_dead", "jailed", "has_item", "quest_completed", "quest_ending", "reputation_tier",
) + WORLD_CONDITION_KINDS  # FEAT-227
FAIL_CONDITIONS_MAX = 10


def normalize_dialogue_condition(raw, allowed=DIALOGUE_CONDITION_KINDS) -> dict:
    """FEAT-220: one condition record in canonical form (unknown keys dropped) or a Russian ValueError.
    Existence of the referenced quest / stage / item / region / NPC is checked by the save (crud).
    FEAT-221: `allowed` = the kinds of the context (dialogue options or fail conditions)."""
    if not isinstance(raw, dict):
        raise ValueError("Условие должно быть объектом")
    kind = raw.get("kind")
    if kind not in allowed:
        raise ValueError("Неизвестный вид условия")
    negate = raw.get("not", False)
    if negate is None:
        negate = False
    if not isinstance(negate, bool):
        raise ValueError("Флаг «НЕ» должен быть true или false")
    out: dict = {"kind": kind}
    if kind in ("quest_completed", "quest_active", "quest_stage", "quest_ending",
                "world_quest_closed", "world_quest_ending"):
        out["quest_id"] = _action_int(raw, "quest_id", 1, _ID_MAX, "Выберите задание")
    if kind in ("quest_stage", "quest_ending", "world_quest_ending"):
        out["stage_id"] = _action_int(raw, "stage_id", 1, _ID_MAX, "Выберите этап задания")
    if kind == "unique_mob_dead":  # FEAT-227
        out["mob_template_id"] = _action_int(raw, "mob_template_id", 1, _ID_MAX, "Выберите моба")
    if kind == "min_level":
        out["level"] = _action_int(raw, "level", 1, DIALOGUE_CONDITION_LEVEL_MAX,
                                   f"Уровень — от 1 до {DIALOGUE_CONDITION_LEVEL_MAX}")
    if kind == "reputation_tier":
        tier = validate_tier_code(raw.get("tier"))
        if tier is None:
            raise ValueError("Выберите ступень репутации")
        out["tier"] = tier
        region_id = _action_int(raw, "region_id", 1, _ID_MAX, "Неверный регион", required=False)
        if region_id is not None:
            out["region_id"] = region_id
    if kind == "fame_tier":
        tier = validate_fame_tier_code(raw.get("tier"))
        if tier is None:
            raise ValueError("Выберите ступень славы")
        out["tier"] = tier
    if kind == "has_item":
        out["item_id"] = _action_int(raw, "item_id", 1, _ID_MAX, "Выберите предмет")
        out["quantity"] = _action_int(raw, "quantity", 1, DIALOGUE_CONDITION_QUANTITY_MAX,
                                      f"Количество — от 1 до {DIALOGUE_CONDITION_QUANTITY_MAX}", default=1)
    if kind == "npc_dead":  # FEAT-221 (`jailed` has no params)
        out["npc_id"] = _action_int(raw, "npc_id", 1, _ID_MAX, "Выберите НПС")
    if kind == "char_sex":  # FEAT-251
        sex = raw.get("sex")
        if not isinstance(sex, str) or sex not in CHARACTER_SEXES:
            raise ValueError("Выберите пол")
        out["sex"] = sex
    if kind == "char_class":
        class_ids = _condition_id_list(raw, "class_ids", CHARACTER_CLASS_IDS_MAX, "Неверный класс",
                                       f"Не больше {CHARACTER_CLASS_IDS_MAX} классов")
        if not class_ids:
            raise ValueError("Выберите хотя бы один класс")
        out["class_ids"] = class_ids
    if kind == "char_race":
        race_ids = _condition_id_list(raw, "race_ids", CHARACTER_RACE_IDS_MAX, "Неверная раса",
                                      f"Не больше {CHARACTER_RACE_IDS_MAX} рас")
        subrace_ids = _condition_id_list(raw, "subrace_ids", CHARACTER_SUBRACE_IDS_MAX, "Неверная подраса",
                                         f"Не больше {CHARACTER_SUBRACE_IDS_MAX} подрас")
        if not race_ids and not subrace_ids:
            raise ValueError("Выберите расу или подрасу")
        out["race_ids"] = race_ids
        out["subrace_ids"] = subrace_ids
    if kind == "has_title":
        out["title_id"] = _action_int(raw, "title_id", 1, _ID_MAX, "Выберите титул")
    out["not"] = negate
    return out


def _condition_id_list(raw: dict, key: str, max_len: int, bad_message: str, too_many_message: str) -> List[int]:
    """FEAT-251: an optional id list of a condition record — de-duplicated and sorted (canonical form, so exact
    duplicates of a record collapse), each id in 1.._ID_MAX, at most `max_len` ids."""
    value = raw.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(bad_message)
    ids = sorted({_action_int({"v": v}, "v", 1, _ID_MAX, bad_message) for v in value})
    if len(ids) > max_len:
        raise ValueError(too_many_message)
    return ids


def normalize_fail_condition(raw) -> dict:
    """FEAT-221 §3.2.1: one fail condition record (kinds of FAIL_CONDITION_KINDS) or a Russian ValueError."""
    return normalize_dialogue_condition(raw, FAIL_CONDITION_KINDS)


def normalize_fail_conditions(value) -> Optional[List[dict]]:
    """FEAT-221: a fail-condition list in canonical form; None / [] -> None (no conditions). ≤10 records,
    exact duplicates collapse."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("Условия провала должны быть списком")
    if len(value) > FAIL_CONDITIONS_MAX:
        raise ValueError(f"Не больше {FAIL_CONDITIONS_MAX} условий провала")
    out: List[dict] = []
    for raw in value:
        record = normalize_fail_condition(raw)
        if record not in out:
            out.append(record)
    return out or None


def normalize_quest_effect(raw) -> Optional[dict]:
    """FEAT-220 §3.4: the branch effect of an option in canonical form (None = no effect) or a ValueError."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Действие ответа должно быть объектом")
    effect_type = raw.get("type")
    if effect_type not in DIALOGUE_EFFECT_TYPES:
        raise ValueError("Неизвестное действие ответа")
    quest_id = _action_int(raw, "quest_id", 1, _ID_MAX, "Выберите задание")
    to_stage_id = None
    if effect_type == DIALOGUE_EFFECT_SET_STAGE:
        to_stage_id = _action_int(raw, "to_stage_id", 1, _ID_MAX, "Выберите этап, на который переводит ответ")
    from_raw = raw.get("from_stage_ids") or []
    if not isinstance(from_raw, list):
        raise ValueError("Этапы «с» должны быть списком")
    if len(from_raw) > DIALOGUE_EFFECT_FROM_MAX:
        raise ValueError(f"Не больше {DIALOGUE_EFFECT_FROM_MAX} этапов «с»")
    from_ids: List[int] = []
    for value in from_raw:
        sid = _action_int({"v": value}, "v", 1, _ID_MAX, "Неверный этап «с»")
        if sid not in from_ids:
            from_ids.append(sid)
    if effect_type == DIALOGUE_EFFECT_FAIL:
        # FEAT-221 §3.2.2: fail the quest (optionally only from some stages) with an optional text
        fail_text = raw.get("fail_text")
        if fail_text is not None and not isinstance(fail_text, str):
            raise ValueError("Текст провала должен быть строкой")
        fail_text = (fail_text or "").strip()
        if len(fail_text) > DIALOGUE_EFFECT_FAIL_TEXT_MAX:
            raise ValueError(f"Текст провала — не длиннее {DIALOGUE_EFFECT_FAIL_TEXT_MAX} символов")
        out = {"type": DIALOGUE_EFFECT_FAIL, "quest_id": quest_id}
        if from_ids:
            out["from_stage_ids"] = from_ids
        if fail_text:
            out["fail_text"] = fail_text
        return out
    if to_stage_id in from_ids:
        raise ValueError("Этап назначения не может быть среди этапов «с»")
    out = {"type": DIALOGUE_EFFECT_SET_STAGE, "quest_id": quest_id, "to_stage_id": to_stage_id}
    if from_ids:
        out["from_stage_ids"] = from_ids
    return out


class DialogueConditionValue(dict):
    """FEAT-220: a list item type — validated / normalised per item, so a 422 `loc` ends with its index."""

    @classmethod
    def __get_validators__(cls):
        yield cls.validate

    @classmethod
    def validate(cls, value):
        return normalize_dialogue_condition(value)


class FailConditionValue(dict):
    """FEAT-221: a fail-condition list item — validated per item, so a 422 `loc` ends with its index."""

    @classmethod
    def __get_validators__(cls):
        yield cls.validate

    @classmethod
    def validate(cls, value):
        return normalize_fail_condition(value)


def _fail_conditions_count(value):
    if value is not None and isinstance(value, list) and len(value) > FAIL_CONDITIONS_MAX:
        raise ValueError(f"Не больше {FAIL_CONDITIONS_MAX} условий провала")
    return value


def _fail_conditions_plain(value):
    """Plain dicts, exact duplicates collapsed; [] -> None (no conditions)."""
    out: List[dict] = []
    for record in value or []:
        if dict(record) not in out:
            out.append(dict(record))
    return out or None


# FEAT-227: take conditions of a quest (all-of dialogue-condition records, ≤10)
TAKE_CONDITIONS_MAX = 10


def _take_conditions_count(value):
    if value is not None and isinstance(value, list) and len(value) > TAKE_CONDITIONS_MAX:
        raise ValueError(f"Не больше {TAKE_CONDITIONS_MAX} условий взятия")
    return value


class DialogueOptionCreate(BaseModel):
    text: str
    next_node_index: Optional[int] = None
    sort_order: int = 0
    condition: Optional[dict] = None  # legacy, unused (kept for round-trips)
    # FEAT-220: conditions (all-of, ≤10), unmet -> hidden (default) or shown locked; branch effect
    conditions: Optional[List[DialogueConditionValue]] = None
    show_locked: bool = False
    quest_effect: Optional[dict] = None

    @validator("conditions", pre=True)
    def _conditions_count(cls, value):
        if value is not None and isinstance(value, list) and len(value) > DIALOGUE_CONDITIONS_MAX:
            raise ValueError(f"Не больше {DIALOGUE_CONDITIONS_MAX} условий у ответа")
        return value

    @validator("conditions")
    def _conditions_plain(cls, value):
        return [dict(c) for c in value] if value else None

    @validator("quest_effect")
    def _effect_shape(cls, value):
        return normalize_quest_effect(value)

    @validator("show_locked", pre=True)
    def _show_locked_default(cls, value):
        return bool(value) if value is not None else False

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
    # FEAT-220
    conditions: Optional[List[dict]] = None
    show_locked: bool = False
    quest_effect: Optional[dict] = None

    @validator("show_locked", pre=True, always=True)
    def _show_locked_default(cls, value):
        return bool(value)  # a transient ORM option has no server default yet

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
    # FEAT-220: dangling references of option conditions / effects (quest, stage, item gone; not an ending)
    warnings: List[str] = []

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
    # FEAT-220 §3.3: an option whose conditions are unmet but shown (`show_locked`): disabled, «Нужно: …»
    locked: bool = False
    locked_reason: Optional[str] = None
    # FEAT-257: this answer moves / fails a quest — it is made by a post (`quest_choice` with this key), never by
    # `choose`; `next_node_id` is hidden
    by_post: bool = False
    option_key: Optional[str] = None
    # what `quest_choice` needs besides the key (per-character responses only, like the key)
    quest_id: Optional[int] = None
    quest_title: Optional[str] = None


class AfterChoiceInfo(BaseModel):
    """FEAT-257: the conversation about the newest decision can be continued (GET …/dialogue/after-choice)."""
    quest_title: str = ""


class QuestUpdateNotice(BaseModel):
    """FEAT-220 §3.4: `choose` moved a quest to another stage (a branch choice)."""
    quest_id: int
    quest_title: str = ""
    stage_id: Optional[int] = None
    stage_title: str = ""
    ready: bool = False  # the stage reached is an ending whose objectives are done — the quest can be turned in
    message: str = ""
    # FEAT-221 §3.2.2: the answer failed the quest (`quest_fail`); stage_id None, message «Задание «X» провалено: …»
    failed: bool = False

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
    # FEAT-259: the take was sent earlier, but the hand-over was not finished — ready to repeat (nothing is taken twice)
    resume: bool = False


class DialogueNodeResponse(BaseModel):
    id: int
    npc_text: str
    action_type: Optional[str] = None
    action_data: Optional[dict] = None
    options: List[DialogueOptionResponse] = []
    is_end: bool = False
    # FEAT-218 R7: filled only by GET dialogue for the caller's own character
    deliveries: List[DeliveryOffer] = []
    # FEAT-219 §3.2: quests the caller's own character turns in at this NPC (GET dialogue only)
    turn_ins: List["TurnInOffer"] = []
    # FEAT-220 §3.4: set by `choose` when the chosen answer moved a quest to another stage
    quest_update: Optional[QuestUpdateNotice] = None
    # FEAT-257: GET dialogue, own character only
    after_choice: Optional[AfterChoiceInfo] = None


class PostDeliveryOption(DeliveryOffer):
    """FEAT-259: a «Передать: <предмет>» chip of the composer."""
    npc_id: int
    npc_name: str
    disabled_reason: Optional[str] = None


PostQuestOptionsResponse.update_forward_refs()
PostResponse.update_forward_refs()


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
    # What the client needs to warn «Не для вашего класса/подкласса» without a preview call
    # (catalogue fields of the item template, nothing about the viewer).
    armor_subclass: Optional[str] = None
    weapon_subclass: Optional[str] = None
    # FEAT-273: a weapon's damage type («Тип урона» on the shop card)
    primary_damage_type: Optional[str] = None
    # FEAT-280: a recipe item's result — the badge on its generic icon (NULL for other items)
    recipe_result_image: Optional[str] = None
    recipe_result_name: Optional[str] = None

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


# --- Shop item preview: the catalogue template of a good on sale ---------------
# The public item card (GET /inventory/items/{id}) hides stats on purpose (FEAT-171:
# other players' worn gear). A good openly on sale may show its TEMPLATE stats; these
# schemas whitelist exactly what a buyer needs — no price internals, no stolen marks,
# no read pages, nothing about any character's copy (sharpening, sockets, durability).

class ShopPreviewEffect(BaseModel):
    target_side: Optional[str] = None
    effect_name: str
    description: Optional[str] = None
    chance: Optional[int] = None
    duration: Optional[int] = None
    magnitude: Optional[float] = None
    secondary_magnitude: Optional[float] = None
    attribute_key: Optional[str] = None


class ShopPreviewDamage(BaseModel):
    damage_type: str
    amount: Optional[float] = None
    description: Optional[str] = None
    weapon_slot: Optional[str] = None
    target_side: Optional[str] = None
    chance: Optional[int] = None
    aoe_shape: Optional[str] = None
    aoe_falloff: Optional[int] = None
    aoe_max_targets: Optional[int] = None


class ShopPreviewXpBuff(BaseModel):
    buff_type: str
    value: float
    duration_minutes: int


class NpcShopItemPreview(BaseModel):
    """`GET /locations/npcs/{npc_id}/shop/{shop_item_id}/item` — the item template of an active
    shop row, read from inventory-service's internal twin and cut down to this whitelist."""
    shop_item_id: int
    npc_id: int
    item_id: int

    name: str
    description: Optional[str] = None
    image: Optional[str] = None
    full_image: Optional[str] = None
    item_type: str
    item_rarity: Optional[str] = None
    item_level: int = 0
    armor_subclass: Optional[str] = None
    weapon_subclass: Optional[str] = None
    primary_damage_type: Optional[str] = None
    max_durability: int = 0
    # FEAT-280: passed through from the inventory-service template (the recipe badge)
    recipe_result_image: Optional[str] = None
    recipe_result_name: Optional[str] = None
    socket_count: int = 0

    # Flags the type line reads
    is_food: bool = False
    is_drink: bool = False  # FEAT-272: «Напиток» instead of «Еда»
    is_backpack: bool = False
    is_mask: bool = False

    # Furniture / seeds / house items (summaries on the card)
    furniture_room_type: Optional[str] = None
    furniture_sleep_bonus: Optional[float] = None
    furniture_storage_stacks: Optional[int] = None
    furniture_xp_bonus_pct: Optional[float] = None
    furniture_refine_bonus_pct: Optional[float] = None
    seed_result_item_id: Optional[int] = None
    seed_result_quantity: Optional[int] = None
    seed_grow_hours: Optional[int] = None
    seed_room_type: Optional[str] = None
    seed_herbalism_xp: Optional[int] = None
    is_elite_trophy: bool = False
    is_home_teleport: bool = False

    # Battle behaviour of a consumable + XP books (legacy single buff included)
    consumable_action: Optional[str] = None
    coating_turns: Optional[int] = None
    coating_bonus_damage: Optional[float] = None
    buff_type: Optional[str] = None
    buff_value: Optional[float] = None
    buff_duration_minutes: Optional[int] = None
    effects: List[ShopPreviewEffect] = []
    damage_entries: List[ShopPreviewDamage] = []
    xp_buffs: List[ShopPreviewXpBuff] = []

    # Stat modifiers
    strength_modifier: Optional[int] = None
    agility_modifier: Optional[int] = None
    intelligence_modifier: Optional[int] = None
    endurance_modifier: Optional[int] = None
    health_modifier: Optional[int] = None
    energy_modifier: Optional[int] = None
    mana_modifier: Optional[int] = None
    stamina_modifier: Optional[int] = None
    charisma_modifier: Optional[int] = None
    luck_modifier: Optional[int] = None
    stealth_modifier: Optional[int] = None
    damage_modifier: Optional[int] = None
    dodge_modifier: Optional[int] = None
    critical_hit_chance_modifier: Optional[float] = None
    critical_damage_modifier: Optional[float] = None
    res_effects_modifier: Optional[float] = None
    res_physical_modifier: Optional[float] = None
    res_catting_modifier: Optional[float] = None
    res_crushing_modifier: Optional[float] = None
    res_piercing_modifier: Optional[float] = None
    res_magic_modifier: Optional[float] = None
    res_fire_modifier: Optional[float] = None
    res_ice_modifier: Optional[float] = None
    res_watering_modifier: Optional[float] = None
    res_electricity_modifier: Optional[float] = None
    res_wind_modifier: Optional[float] = None
    res_sainting_modifier: Optional[float] = None
    res_damning_modifier: Optional[float] = None
    vul_effects_modifier: Optional[float] = None
    vul_physical_modifier: Optional[float] = None
    vul_catting_modifier: Optional[float] = None
    vul_crushing_modifier: Optional[float] = None
    vul_piercing_modifier: Optional[float] = None
    vul_magic_modifier: Optional[float] = None
    vul_fire_modifier: Optional[float] = None
    vul_ice_modifier: Optional[float] = None
    vul_watering_modifier: Optional[float] = None
    vul_electricity_modifier: Optional[float] = None
    vul_wind_modifier: Optional[float] = None
    vul_sainting_modifier: Optional[float] = None
    vul_damning_modifier: Optional[float] = None
    # FEAT-277: «Урон по игрокам» and «Тираж»
    pvp_damage_bonus: Optional[float] = None
    max_copies: Optional[int] = None
    copies_alive: int = 0

    # Recovery
    health_recovery: Optional[int] = None
    energy_recovery: Optional[int] = None
    mana_recovery: Optional[int] = None
    stamina_recovery: Optional[int] = None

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
# FEAT-228: «тень» (character-service `character_renown.infamy`) for completing a quest / reaching an ending.
# NULL / 0 = none (no default, unlike fame); positive only — the shadow never decays and is never laundered here.
SHADOW_REWARD_LIMIT = 1000
# FEAT-229: courier quests — items issued at accept and the penalty of a penalising failure
ISSUE_ITEMS_MAX = 10
ISSUE_QUANTITY_MAX = 999
FAIL_PENALTY_LIMIT = 1000
MSG_ISSUE_DUPLICATE = "Предмет повторяется в списке «Выдаётся при взятии»"
MSG_ISSUE_STOLEN_SAME = "Краденая версия должна быть другим предметом"


class QuestIssueItemWrite(BaseModel):
    """FEAT-229: one line of «Выдаётся при взятии» — the item, how many, and optionally its stolen version
    (an `items.is_stolen` item the parcel turns into after a penalising failure; checked in crud)."""
    item_id: conint(ge=1)
    quantity: conint(ge=1, le=ISSUE_QUANTITY_MAX) = 1
    stolen_item_id: Optional[conint(ge=1)] = None

    @root_validator(skip_on_failure=True)
    def _stolen_differs(cls, values):
        if values.get("stolen_item_id") is not None and values.get("stolen_item_id") == values.get("item_id"):
            raise ValueError(MSG_ISSUE_STOLEN_SAME)
        return values


def validate_issue_items(value):
    """FEAT-229: None stays None (PUT: unchanged); [] clears; ≤ 10 lines, each item once."""
    if value is None:
        return None
    if len(value) > ISSUE_ITEMS_MAX:
        raise ValueError(f"Не больше {ISSUE_ITEMS_MAX} предметов «Выдаётся при взятии»")
    seen = set()
    for line in value:
        if line.item_id in seen:
            raise ValueError(MSG_ISSUE_DUPLICATE)
        seen.add(line.item_id)
    return value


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
    # FEAT-219 §3.4
    "rp_post", "craft_item", "gather_resource", "complete_dungeon", "escort_caravan", "deliver_cargo",
    # FEAT-225 D5: «Ответить на загадку» — the player types an answer (never advanced by events)
    "riddle",
    # FEAT-253: «Сопроводить жителя» — the NPC (target_npc_id) follows the player to a location (target_id)
    "escort_npc",
)
# target_id is required for these ...
QUEST_OBJECTIVE_TARGET_REQUIRED = frozenset({
    "kill_mob", "kill_mob_tier", "collect", "deliver", "talk_to", "complete_quest",
    "write_post_in_location", "write_chars_in_location",
    "escort_npc",  # FEAT-253: the destination location
})
# ... optional (NULL = any) for these, and must be NULL for every other type
QUEST_OBJECTIVE_TARGET_OPTIONAL = frozenset({
    "defeat_npc", "visit_location",
    # FEAT-219: location (rp_post), result / gathered item (craft_item, gather_resource), dungeon
    "rp_post", "craft_item", "gather_resource", "complete_dungeon",
})
QUEST_OBJECTIVE_TIER_MIN = 1   # kill_mob_tier: 1 normal, 2 elite, 3 boss
QUEST_OBJECTIVE_TIER_MAX = 3
QUEST_OBJECTIVE_COUNT_MAX = 100000
QUEST_PROGRESS_INCREMENT_MAX = 1000000
QUEST_EVENT_BATCH_MAX = 500
QUEST_SOURCE_KEY_MAX_LENGTH = 128
QUEST_STAGES_MAX = 20                 # FEAT-220: stages per quest
QUEST_TIME_LIMIT_MAX_MINUTES = 43_200  # FEAT-221: 30 days (time limit and retake cooldown)

# FEAT-219 §3.4: objective params — allowed keys per objective type (any other key -> 422)
QUEST_KILL_OBJECTIVE_TYPES = frozenset({"kill_mob", "kill_mob_any", "kill_mob_tier", "defeat_npc", "defeat_any"})
QUEST_OBJECTIVE_PARAM_KEYS = {
    **{t: frozenset({"location_id", "region_id"}) for t in QUEST_KILL_OBJECTIVE_TYPES},
    "rp_post": frozenset({"min_chars", "intent", "intent_target_id"}),
    "craft_item": frozenset({"profession_id"}),
    "gather_resource": frozenset({"skill_slug"}),
    "escort_caravan": frozenset({"from_region_id", "to_region_id"}),
    "deliver_cargo": frozenset({"to_region_id"}),
    # FEAT-225 D5 (validated in the riddle branch of `validate_objective_params`)
    "riddle": frozenset({"question", "answers", "max_attempts", "cooldown_minutes", "fail_on_exhaust"}),
    # FEAT-253 (validated in the escort branch of `validate_objective_params`)
    "escort_npc": frozenset({"time_limit_minutes", "on_success"}),
}
# FEAT-253: «Сопроводить жителя»
QUEST_OBJECTIVE_ESCORT = "escort_npc"
ESCORT_TIME_MIN = 10                 # minutes
ESCORT_TIME_MAX = 7 * 24 * 60        # 7 days
ESCORT_ON_SUCCESS_STAY = "stay"      # the NPC stays at the destination
ESCORT_ON_SUCCESS_RETURN = "return"  # the NPC goes back home
ESCORT_ON_SUCCESS = (ESCORT_ON_SUCCESS_STAY, ESCORT_ON_SUCCESS_RETURN)
QUEST_RP_POST_MIN_CHARS = 300        # the general post minimum
QUEST_RP_POST_MAX_CHARS = 20000
# mirrors crud.GATED_POST_TYPES (post intents); kept here so the schema has no crud import
QUEST_RP_POST_INTENTS = (
    "combat", "pvp", "gathering", "dungeon", "npc_dialogue", "caravan", "board",
    # FEAT-237 stage 3 (Q7): quest authors may require the new interaction intents.
    "trade", "duel", "party_invite", "npc_attack",
)
# mirrors crud.TARGETLESS_GATE_TYPES (FEAT-222 D7): such an intent has no target to filter by
QUEST_RP_POST_TARGETLESS_INTENTS = ("board",)
# mirrors the values of crud._CATEGORY_TO_SKILL_SLUG (gathering professions)
QUEST_GATHER_SKILL_SLUGS = ("mining", "herbalism", "woodcutting", "foraging")
# id-valued params (positive ints)
QUEST_OBJECTIVE_ID_PARAMS = frozenset({
    "location_id", "region_id", "intent_target_id", "profession_id", "from_region_id", "to_region_id",
})


def _param_int(key: str, value, low: int = 1, high: Optional[int] = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Параметр {key}: нужно целое число")
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value.strip())
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise ValueError(f"Параметр {key}: нужно целое число")
    if value < low or (high is not None and value > high):
        raise ValueError(f"Параметр {key}: допустимо от {low}" + (f" до {high}" if high is not None else ""))
    return value


# FEAT-225: riddle objectives
QUEST_OBJECTIVE_RIDDLE = "riddle"
RIDDLE_QUESTION_MAX = 1000
RIDDLE_ANSWERS_MAX = 20
RIDDLE_ANSWER_MAX = 200
RIDDLE_MAX_ATTEMPTS_MAX = 100
RIDDLE_COOLDOWN_MINUTES_MAX = 10080  # 7 days
RIDDLE_MIN_INTERVAL_SECONDS = 5      # always between two attempts of one objective run (anti brute force)


def normalize_riddle_answer(value) -> str:
    """FEAT-225 D6: the comparable form of a riddle answer (admin save + player check): NFKC, casefold, ё -> е,
    whitespace runs collapsed, then punctuation / whitespace stripped from both ends (inner punctuation kept:
    «мост-ловушка» != «мост ловушка»)."""
    s = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    s = " ".join(s.split())
    start, end = 0, len(s)
    while start < end and (s[start].isspace() or unicodedata.category(s[start]).startswith("P")):
        start += 1
    while end > start and (s[end - 1].isspace() or unicodedata.category(s[end - 1]).startswith("P")):
        end -= 1
    return s[start:end]


def _riddle_params(params: dict) -> dict:
    """FEAT-225 D5: the riddle branch of `validate_objective_params` (keys with null / "" already dropped)."""
    out: dict = {}
    question = params.get("question")
    if question is not None:
        if not isinstance(question, str):
            raise ValueError("Вопрос загадки должен быть текстом")
        question = question.strip()
        if len(question) > RIDDLE_QUESTION_MAX:
            raise ValueError(f"Вопрос загадки — не длиннее {RIDDLE_QUESTION_MAX} символов")
        if question:
            out["question"] = question
    answers = params.get("answers")
    if answers is None:
        answers = []
    if not isinstance(answers, list):
        raise ValueError("Правильные ответы — список строк")
    kept: List[str] = []
    seen = set()
    for answer in answers:
        if answer is None:
            continue
        if not isinstance(answer, str):
            raise ValueError("Правильные ответы — список строк")
        answer = answer.strip()
        if not answer:
            continue
        if len(answer) > RIDDLE_ANSWER_MAX:
            raise ValueError(f"Ответ длиннее {RIDDLE_ANSWER_MAX} символов")
        norm = normalize_riddle_answer(answer)
        if not norm:
            raise ValueError(f"Ответ «{answer}» пустой после очистки")
        if norm in seen:
            continue
        seen.add(norm)
        kept.append(answer)
    if not kept:
        raise ValueError("Укажите хотя бы один правильный ответ")
    if len(kept) > RIDDLE_ANSWERS_MAX:
        raise ValueError(f"Не больше {RIDDLE_ANSWERS_MAX} правильных ответов")
    out["answers"] = kept
    if "max_attempts" in params:
        out["max_attempts"] = _param_int("max_attempts", params["max_attempts"], 1, RIDDLE_MAX_ATTEMPTS_MAX)
    if "cooldown_minutes" in params:
        out["cooldown_minutes"] = _param_int("cooldown_minutes", params["cooldown_minutes"], 1,
                                             RIDDLE_COOLDOWN_MINUTES_MAX)
    fail_on_exhaust = params.get("fail_on_exhaust", False)
    if not isinstance(fail_on_exhaust, bool):
        raise ValueError("Параметр fail_on_exhaust: нужно да / нет")
    if fail_on_exhaust:
        if "max_attempts" not in out:
            raise ValueError("Провал при исчерпании попыток — только при ограниченном числе попыток")
        out["fail_on_exhaust"] = True  # stored only when on (absent = false)
    return out


def public_objective_params(objective_type: Optional[str], params) -> Optional[dict]:
    """FEAT-225 D7: the params a PLAYER may see. A riddle's params hold its answers -> None (the public part goes
    through the dedicated `riddle` state block); every other type unchanged (UI hints)."""
    if objective_type == QUEST_OBJECTIVE_RIDDLE:
        return None
    return params


def validate_objective_params(objective_type: Optional[str], params) -> Optional[dict]:
    """FEAT-219: normalise + validate `params` of an objective. None / {} -> None (rp_post -> {min_chars: 300}).
    Keys with a null / empty value are dropped. Raises a Russian ValueError."""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError("Параметры задачи должны быть объектом")
    params = {k: v for k, v in params.items() if v is not None and v != ""}
    allowed = QUEST_OBJECTIVE_PARAM_KEYS.get(objective_type, frozenset())
    unknown = sorted(str(k) for k in set(params) - allowed)
    if unknown:
        raise ValueError(f"Недопустимые параметры для этого типа задачи: {', '.join(unknown)}")
    out: dict = {}
    for key, value in params.items():
        if key in QUEST_OBJECTIVE_ID_PARAMS:
            out[key] = _param_int(key, value)
    if objective_type in QUEST_KILL_OBJECTIVE_TYPES and "location_id" in out and "region_id" in out:
        raise ValueError("Укажите либо локацию, либо регион — не оба сразу")
    if objective_type == "rp_post":
        out["min_chars"] = _param_int("min_chars", params.get("min_chars", QUEST_RP_POST_MIN_CHARS),
                                      QUEST_RP_POST_MIN_CHARS, QUEST_RP_POST_MAX_CHARS)
        intent = params.get("intent")
        if intent is not None:
            if intent not in QUEST_RP_POST_INTENTS:
                raise ValueError("Неизвестное намерение поста")
            out["intent"] = intent
        if "intent_target_id" in out and "intent" not in out:
            raise ValueError("Цель намерения задаётся только вместе с намерением")
        if "intent_target_id" in out and out.get("intent") in QUEST_RP_POST_TARGETLESS_INTENTS:
            raise ValueError("У этого намерения нет цели")
    if objective_type == QUEST_OBJECTIVE_RIDDLE:
        out.update(_riddle_params(params))
    if objective_type == QUEST_OBJECTIVE_ESCORT:
        if "time_limit_minutes" not in params:
            raise ValueError("Для сопровождения нужен лимит времени")
        out["time_limit_minutes"] = _param_int("time_limit_minutes", params["time_limit_minutes"],
                                               ESCORT_TIME_MIN, ESCORT_TIME_MAX)
        on_success = params.get("on_success", ESCORT_ON_SUCCESS_STAY)
        if on_success not in ESCORT_ON_SUCCESS:
            raise ValueError("После прибытия житель либо остаётся, либо возвращается домой")
        out["on_success"] = on_success
    if objective_type == "gather_resource" and "skill_slug" in params:
        if params["skill_slug"] not in QUEST_GATHER_SKILL_SLUGS:
            raise ValueError("Неизвестная профессия добычи")
        out["skill_slug"] = params["skill_slug"]
    return out or None


class QuestObjectiveCreate(BaseModel):
    # FEAT-218 R4: the id of an existing objective of this quest — kept on save so player progress survives
    id: Optional[int] = None
    description: str
    objective_type: str
    target_id: Optional[int] = None
    # FEAT-218 R7: `deliver` — NPC who takes the item (NULL = the quest giver); FEAT-253: `escort_npc` — the
    # escorted NPC (required)
    target_npc_id: Optional[int] = None
    target_count: conint(ge=1, le=QUEST_OBJECTIVE_COUNT_MAX) = 1
    sort_order: int = 0
    # FEAT-219: per-type parameters (see QUEST_OBJECTIVE_PARAM_KEYS); normalised by the root validator
    params: Optional[dict] = None
    # FEAT-220: index into the payload `stages` (PUT without `stages`: into the quest's current stages by
    # (sort_order, id)); required when the quest has stages, ignored when it has none
    stage_index: Optional[conint(ge=0, le=QUEST_STAGES_MAX)] = None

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
        if otype == QUEST_OBJECTIVE_ESCORT:
            if values.get("target_npc_id") is None:
                raise ValueError("Укажите жителя, которого нужно сопроводить")
            values["target_count"] = 1
        elif values.get("target_npc_id") is not None and otype != "deliver":
            raise ValueError("НПС-получатель задаётся только для задачи «Доставить»")
        values["params"] = validate_objective_params(otype, values.get("params"))
        if otype == QUEST_OBJECTIVE_RIDDLE:
            values["target_count"] = 1  # FEAT-225 D5: solved or not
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
    params: Optional[dict] = None  # FEAT-219
    stage_id: Optional[int] = None  # FEAT-220 (NULL = the quest has no stages)

    class Config:
        orm_mode = True

# FEAT-219 §3.1–3.3: chains, turn-in mode, reward choice
QUEST_PREREQUISITES_MAX = 10
QUEST_TURN_IN_JOURNAL = "journal"
QUEST_TURN_IN_NPC = "npc"
QUEST_TURN_IN_BOARD = "board"  # FEAT-222: at the quest's own board; FEAT-223: at `turn_in_board_id` (any source)
QUEST_TURN_IN_MODES = (QUEST_TURN_IN_JOURNAL, QUEST_TURN_IN_NPC, QUEST_TURN_IN_BOARD)
# FEAT-222: quest source, the look of a board note, wax seal palette (named — becomes a CSS class via a whitelist)
QUEST_SOURCE_NPC = "npc"
QUEST_SOURCE_BOARD = "board"
QUEST_SOURCE_ITEM = "item"    # FEAT-223: opened by reading a linked item (note, map, letter)
QUEST_SOURCE_PLACE = "place"  # FEAT-223: a «находка» noticed in a location
QUEST_SOURCE_PERSONAL = "personal"  # FEAT-224: hangs nowhere — only a GM gives it (quest_assignments)
QUEST_SOURCES = (QUEST_SOURCE_NPC, QUEST_SOURCE_BOARD, QUEST_SOURCE_ITEM, QUEST_SOURCE_PLACE,
                 QUEST_SOURCE_PERSONAL)
GM_SIGNATURE = "Летописец"  # FEAT-224 D10: what players see instead of the moderator's identity
# FEAT-223: item / place source limits
QUEST_SOURCE_ITEMS_MAX = 20
DISCOVERY_TEXT_MAX = 2000
# FEAT-225 D2: book pages of an item (`items.read_pages`, owned by inventory-service — limits mirrored here)
READ_PAGES_MAX = 50
READ_PAGE_TEXT_MAX = 3000
READ_PAGE_TITLE_MAX = 120
ITEM_TAKE_STALE_MINUTES = 5
QUEST_NOTICE_PLAIN = "plain"
QUEST_NOTICE_WANTED = "wanted"
QUEST_NOTICE_SEAL = "seal"
QUEST_NOTICE_STYLES = (QUEST_NOTICE_PLAIN, QUEST_NOTICE_WANTED, QUEST_NOTICE_SEAL)
QUEST_SEAL_COLORS = ("red", "black", "green", "blue", "gold", "purple")
QUEST_SEAL_COLOR_DEFAULT = "red"
QUEST_CUSTOMER_TEXT_MAX = 120
QUEST_BOARD_NAME_MAX = 100
QUEST_BOARD_DESCRIPTION_MAX = 500
QUEST_BOARD_SORT_MAX = 1000
QUEST_REWARD_OPTIONS_MIN = 2
QUEST_REWARD_OPTIONS_MAX = 6
QUEST_REWARD_OPTION_ITEMS_MAX = 5
QUEST_REWARD_OPTION_AMOUNT_MAX = 1_000_000
QUEST_REWARD_OPTION_QUANTITY_MAX = 1000


class RewardOptionItem(BaseModel):
    item_id: int = Field(..., ge=1)
    quantity: conint(ge=1, le=QUEST_REWARD_OPTION_QUANTITY_MAX) = 1


class RewardOptionWrite(BaseModel):
    # the id of an existing option of this quest — updated in place; unknown / missing id = a new option
    id: Optional[int] = None
    title: Optional[constr(max_length=100)] = None
    sort_order: int = 0
    reward_currency: conint(ge=0, le=QUEST_REWARD_OPTION_AMOUNT_MAX) = 0
    reward_exp: conint(ge=0, le=QUEST_REWARD_OPTION_AMOUNT_MAX) = 0
    reward_items: conlist(RewardOptionItem, max_items=QUEST_REWARD_OPTION_ITEMS_MAX) = []

    @validator("title")
    def _strip_title(cls, value):
        value = (value or "").strip()
        return value or None

    @validator("reward_items", pre=True)
    def _null_items(cls, value):
        return value or []

    @root_validator(skip_on_failure=True)
    def _gives_something(cls, values):
        if not values.get("reward_currency") and not values.get("reward_exp") and not values.get("reward_items"):
            raise ValueError("Вариант награды пуст")
        return values


# FEAT-220 §3.1: quest stages (diffed by id on save; `next_stage_index` = index in the same payload)
QUEST_STAGE_TITLE_MAX = 255
# FEAT-227: per-ending reputation (character-service accepts ±2000) / fame (0..FAME_REWARD_LIMIT)
ENDING_REPUTATION_LIMIT = 2000
MSG_ENDING_REP_ONLY = "Репутация/слава/тень концовки задаётся только у концовки"
# FEAT-271: «розыск за концовку» — wanted points per region (the law's own scale: a kill / levels 1..900+)
ENDING_WANTED_POINTS_MAX = 1000
MSG_ENDING_WANTED_ONLY = "Розыск задаётся только у этапа-концовки"
MSG_ENDING_WANTED_SCOPE = "Розыск концовки: выберите либо край, либо страну"
MSG_ENDING_WANTED_POINTS = "Розыск концовки: укажите очки розыска"
QUEST_STAGE_ENDING_TITLE_MAX = 100


# FEAT-252: «судьба жителя» — what a quest ending does to an NPC (rules on `quests` / ending `quest_stages`)
NPC_FATES_MAX = 5
NPC_FATE_BIO_MAX = 500
NPC_PINNED_FACT_MAX = 300           # a pinned line of the NPC's AI memory about a character
NPC_PINNED_FACTS_PER_PAIR_MAX = 15  # lines per (character, NPC) given to the AI
NPC_PINNED_FACTS_ADMIN_RESERVED = 5  # FEAT-257: of them, places kept for the newest admin lines
NPC_FATE_MODE_CONFIRM = "confirm"   # waits for an admin («Применить» in «Квесты краёв» -> «Судьбы жителей»)
NPC_FATE_MODE_AUTO = "auto"         # applied right after the turn-in
NPC_FATE_MODES = (NPC_FATE_MODE_CONFIRM, NPC_FATE_MODE_AUTO)
# the roles a fate may set (frontend `constants/npc.ts` NPC_ROLES); `mob` is never allowed
NPC_FATE_ROLES = {
    "merchant": "Торговец", "guard": "Стражник", "hero": "Народный герой", "king": "Король", "ruler": "Правитель",
    "sage": "Мудрец", "blacksmith": "Кузнец", "alchemist": "Алхимик", "mercenary": "Наёмник", "priest": "Жрец",
    "bandit": "Преступник", "wanderer": "Странник", "healer": "Целитель", "bard": "Бард", "hunter": "Охотник",
    "auctioneer": "Аукционист", "teleport_master": "Мастер Телепорта", "banker": "Банкир", "minter": "Монетчик",
    "guild": "Гильдия торговцев", "quartermaster": "Интендант", "fence": "Скупщик", "caravaneer": "Караванщик",
    "captain": "Капитан", "customs": "Таможенник", "port_owner": "Владелец порта", "innkeeper": "Трактирщик",
}
MSG_NPC_FATE_ONLY_ENDING = "Судьба жителя задаётся только у этапа-концовки"


class NpcFateRule(BaseModel):
    """FEAT-252: one NPC's fate. At least one effect; death excludes a move / hiding; a move excludes hiding."""
    npc_id: conint(ge=1)
    die: bool = False
    move_location_id: Optional[conint(ge=1)] = None
    hide: bool = False
    set_role: Optional[str] = None      # null = keep; "" = clear the role
    bio_append: Optional[str] = None
    deactivate_content: bool = False    # the NPC's daily / weekly / repeatable quests + dialogue trees -> off
    mode: str = NPC_FATE_MODE_CONFIRM
    # a line pinned in the NPC's AI memory about the character who turned the quest in — PER PLAYER, every
    # completion, right away (not once per world, no confirmation); null = none
    pin_memory: Optional[str] = None

    @validator("die", "hide", "deactivate_content", pre=True)
    def _flag(cls, value):
        return bool(value) if value is not None else False

    @validator("set_role")
    def _role(cls, value):
        if value is None:
            return None
        value = value.strip()
        if value and value not in NPC_FATE_ROLES:
            raise ValueError("Недопустимая роль жителя")
        return value

    @validator("bio_append")
    def _bio(cls, value):
        value = (value or "").strip()
        if not value:
            return None
        if len(value) > NPC_FATE_BIO_MAX:
            raise ValueError(f"Строка биографии — не длиннее {NPC_FATE_BIO_MAX} символов")
        return value

    @validator("pin_memory")
    def _pin(cls, value):
        value = (value or "").strip()
        if not value:
            return None
        if len(value) > NPC_PINNED_FACT_MAX:
            raise ValueError(f"Строка памяти жителя — не длиннее {NPC_PINNED_FACT_MAX} символов")
        return value

    @validator("mode", pre=True)
    def _mode(cls, value):
        value = value or NPC_FATE_MODE_CONFIRM
        if value not in NPC_FATE_MODES:
            raise ValueError("Режим судьбы: confirm (с подтверждением) или auto (сразу)")
        return value

    @root_validator(skip_on_failure=True)
    def _effects(cls, values):
        die, move, hide = values.get("die"), values.get("move_location_id"), values.get("hide")
        if die and (move or hide):
            raise ValueError("Умерший житель не может переселиться или быть убран из мира")
        if move and hide:
            raise ValueError("Нельзя одновременно переселить жителя и убрать его из мира")
        if not (die or move or hide or values.get("set_role") is not None or values.get("bio_append")
                or values.get("deactivate_content") or values.get("pin_memory")):
            raise ValueError("В судьбе жителя не выбрано ни одного последствия")
        return values


NPC_SECRETS_MAX = 10
NPC_SECRET_STAGES_MAX = 20


class NpcSecretWrite(BaseModel):
    """FEAT-260: `quest` — the NPC does not know the quest until the character has reached one of
    `learns_at_stage_ids` (empty = never); `stages` — he knows it, except `hidden_stage_ids`."""
    npc_id: conint(gt=0)
    mode: str
    learns_at_stage_ids: conlist(conint(gt=0), max_items=NPC_SECRET_STAGES_MAX) = []
    hidden_stage_ids: conlist(conint(gt=0), max_items=NPC_SECRET_STAGES_MAX) = []

    @root_validator(skip_on_failure=True)
    def _mode_fields(cls, values):
        mode = values["mode"]
        if mode not in ("quest", "stages"):
            raise ValueError("Укажите, что скрыто от жителя: всё задание или отдельные этапы")
        if mode == "quest" and values["hidden_stage_ids"]:
            raise ValueError("Скрытые этапы указываются только для жителя, который о задании знает")
        if mode == "stages" and values["learns_at_stage_ids"]:
            raise ValueError("Этап, на котором житель узнаёт о задании, указывается, только если скрыто всё задание")
        if mode == "stages" and not values["hidden_stage_ids"]:
            raise ValueError("Выберите этапы, которые нужно скрыть от жителя")
        return values


def validate_npc_secrets(value):
    if value is None:
        return value
    if len(value) > NPC_SECRETS_MAX:
        raise ValueError(f"Жителей со скрытыми сведениями — не больше {NPC_SECRETS_MAX}")
    if len({e.npc_id for e in value}) != len(value):
        raise ValueError("Житель указан дважды")
    return value


class NpcSecretRead(BaseModel):
    npc_id: int
    npc_name: Optional[str] = None
    mode: str
    learns_at_stage_ids: List[int] = []
    hidden_stage_ids: List[int] = []


class NpcSecretCandidate(BaseModel):
    """An NPC that takes part in the quest; the giver may only have stages hidden from him."""
    npc_id: int
    npc_name: Optional[str] = None
    is_giver: bool = False


def validate_npc_fates(value):
    """FEAT-252: None stays None (PUT: unchanged); [] clears; <= 5 rules, one rule per NPC."""
    if value is None:
        return None
    if len(value) > NPC_FATES_MAX:
        raise ValueError(f"Не больше {NPC_FATES_MAX} судеб жителей")
    seen = set()
    for rule in value:
        if rule.npc_id in seen:
            raise ValueError("У одного жителя может быть только одна судьба в списке")
        seen.add(rule.npc_id)
    return value


class QuestStageWrite(BaseModel):
    # the id of an existing stage of this quest — updated in place; unknown / missing id = a new stage
    id: Optional[int] = None
    title: constr(max_length=QUEST_STAGE_TITLE_MAX)
    description: Optional[str] = None
    sort_order: int = 0
    is_ending: bool = False
    next_stage_index: Optional[conint(ge=0, le=QUEST_STAGES_MAX)] = None  # null = the next stage by order
    ending_title: Optional[constr(max_length=QUEST_STAGE_ENDING_TITLE_MAX)] = None
    reward_currency: conint(ge=0, le=QUEST_REWARD_OPTION_AMOUNT_MAX) = 0
    reward_exp: conint(ge=0, le=QUEST_REWARD_OPTION_AMOUNT_MAX) = 0
    reward_items: conlist(RewardOptionItem, max_items=QUEST_REWARD_OPTION_ITEMS_MAX) = []
    # FEAT-221: active only while a holder stands on this stage (any-of, ≤10)
    fail_conditions: Optional[List[FailConditionValue]] = None
    # FEAT-227: ending only — reputation / fame of this ending, REPLACING the quest's values (null = the quest's)
    reward_reputation: Optional[conint(ge=-ENDING_REPUTATION_LIMIT, le=ENDING_REPUTATION_LIMIT)] = None
    reward_fame: Optional[conint(ge=0, le=FAME_REWARD_LIMIT)] = None
    reward_shadow: Optional[conint(ge=0, le=SHADOW_REWARD_LIMIT)] = None  # FEAT-228 (same override rule)
    # FEAT-233: ending only — a title (character-service `titles`) for reaching this ending, IN ADDITION to the
    # quest's title; existence is checked on save (422)
    reward_title_id: Optional[conint(ge=1)] = None
    # FEAT-252: ending only — «судьба жителя» of this ending (<= 5, one per NPC)
    npc_fates: Optional[List[NpcFateRule]] = None
    # FEAT-271: ending only — «розыск за концовку»: points in ONE region or in every region of ONE country
    wanted_region_id: Optional[conint(ge=1)] = None
    wanted_country_id: Optional[conint(ge=1)] = None
    wanted_points: Optional[conint(ge=1, le=ENDING_WANTED_POINTS_MAX)] = None

    _fail_count = validator("fail_conditions", pre=True, allow_reuse=True)(_fail_conditions_count)
    _fail_plain = validator("fail_conditions", allow_reuse=True)(_fail_conditions_plain)
    _npc_fates = validator("npc_fates", allow_reuse=True)(validate_npc_fates)  # FEAT-252

    @validator("title")
    def _title_required(cls, value):
        value = (value or "").strip()
        if not value:
            raise ValueError("Укажите название этапа")
        return value

    @validator("description")
    def _strip_description(cls, value):
        value = (value or "").strip()
        return value or None

    @validator("ending_title")
    def _strip_ending_title(cls, value):
        value = (value or "").strip()
        return value or None

    @validator("reward_items", pre=True)
    def _null_items(cls, value):
        return value or []

    @root_validator(skip_on_failure=True)
    def _bonus_only_on_endings(cls, values):
        if not values.get("is_ending"):
            if values.get("reward_currency") or values.get("reward_exp") or values.get("reward_items") \
                    or values.get("reward_title_id") is not None:  # FEAT-233
                raise ValueError("Награда концовки задаётся только у этапа-концовки")
            if values.get("reward_reputation") is not None or values.get("reward_fame") is not None \
                    or values.get("reward_shadow") is not None:  # FEAT-228
                raise ValueError(MSG_ENDING_REP_ONLY)  # FEAT-227
            if values.get("npc_fates"):
                raise ValueError(MSG_NPC_FATE_ONLY_ENDING)  # FEAT-252
            if values.get("wanted_points") is not None or values.get("wanted_region_id") is not None \
                    or values.get("wanted_country_id") is not None:
                raise ValueError(MSG_ENDING_WANTED_ONLY)  # FEAT-271
            values["ending_title"] = None  # fork / normal (decided by the objectives) is checked on save
        elif values.get("next_stage_index") is not None:
            raise ValueError("У концовки не бывает следующего этапа")
        else:  # FEAT-271: wanted = points + exactly one scope (all empty = none)
            region, country = values.get("wanted_region_id"), values.get("wanted_country_id")
            if region is not None and country is not None:
                raise ValueError(MSG_ENDING_WANTED_SCOPE)
            if values.get("wanted_points") is not None and region is None and country is None:
                raise ValueError(MSG_ENDING_WANTED_SCOPE)
            if values.get("wanted_points") is None and (region is not None or country is not None):
                raise ValueError(MSG_ENDING_WANTED_POINTS)
        return values


def validate_quest_stages(value):
    """None stays None (PUT: unchanged); [] makes the quest stageless; at most 20 stages."""
    if value is None:
        return None
    if len(value) > QUEST_STAGES_MAX:
        raise ValueError(f"Не больше {QUEST_STAGES_MAX} этапов")
    return value


def validate_turn_in_mode(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if value not in QUEST_TURN_IN_MODES:
        raise ValueError("Способ сдачи: journal (из журнала), npc (у НПС) или board (у доски)")
    return value


def validate_quest_source(value: Optional[str]) -> Optional[str]:
    """FEAT-222: None stays None (PUT: unchanged)."""
    if value is None:
        return None
    if value not in QUEST_SOURCES:
        raise ValueError("Источник: npc, board, item, place или personal")
    return value


def validate_notice_style(value: Optional[str]) -> Optional[str]:
    """FEAT-222: '' / None = automatic (read-time default)."""
    if value is None or value == "":
        return None
    if value not in QUEST_NOTICE_STYLES:
        raise ValueError("Вид объявления: plain (записка), wanted (розыск) или seal (с печатью)")
    return value


def validate_seal_color(value: Optional[str]) -> Optional[str]:
    if value is None or value == "":
        return None
    if value not in QUEST_SEAL_COLORS:
        raise ValueError("Неизвестный цвет печати")
    return value


def strip_customer_text(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def validate_source_item_ids(value):
    """FEAT-223: None stays None (PUT: unchanged); duplicates collapse, order kept."""
    if value is None:
        return None
    out: List[int] = []
    for item_id in value:
        if item_id not in out:
            out.append(item_id)
    return out


def strip_discovery_text(value: Optional[str]) -> Optional[str]:
    """FEAT-223: '' / blanks -> None (a place quest then fails «Опишите, что замечает персонаж» in crud)."""
    if value is None:
        return None
    value = value.strip()
    return value or None


def validate_prerequisite_ids(value):
    """None stays None (PUT: unchanged); duplicates collapse, order kept."""
    if value is None:
        return None
    out: List[int] = []
    for qid in value:
        if qid < 1:
            raise ValueError("Неверный id предыдущего квеста")
        if qid not in out:
            out.append(qid)
    return out


def validate_reward_options(value):
    """None stays None (PUT: unchanged); [] clears; otherwise 2..6 options."""
    if value is None:
        return None
    if len(value) == 1:
        raise ValueError("Вариантов должно быть хотя бы два")
    if len(value) > QUEST_REWARD_OPTIONS_MAX:
        raise ValueError(f"Не больше {QUEST_REWARD_OPTIONS_MAX} вариантов награды")
    return value


# FEAT-249 stage 3: «намёк», «письмо-зазывалка» (+ when it goes out), «после сдачи даёт зацепки»
LEAD_HINT_MAX = 300
LEAD_LETTER_MAX = 4000
AFTER_LEADS_MAX = 10
LEAD_TRIGGER_ENTER_REGION = "enter_region"
LEAD_TRIGGER_REACH_LEVEL = "reach_level"
LEAD_TRIGGER_COMPLETE_QUEST = "complete_quest"
LEAD_TRIGGER_FIELD = {LEAD_TRIGGER_ENTER_REGION: "region_id", LEAD_TRIGGER_REACH_LEVEL: "level",
                      LEAD_TRIGGER_COMPLETE_QUEST: "quest_id"}
# FEAT-255: optional extra fields of a kind — `enter_region` may also wait for a level («в крае и с N уровня»)
LEAD_TRIGGER_OPTIONAL = {LEAD_TRIGGER_ENTER_REGION: ("level",)}
LEAD_TRIGGER_LEVEL_MAX = DIALOGUE_CONDITION_LEVEL_MAX
MSG_LEAD_TRIGGER_LEVEL = f"Уровень письма — целое число от 1 до {LEAD_TRIGGER_LEVEL_MAX}"
_LEAD_TRIGGER_MISSING = {LEAD_TRIGGER_ENTER_REGION: "Выберите край, при входе в который придёт письмо",
                         LEAD_TRIGGER_REACH_LEVEL: "Укажите уровень, на котором придёт письмо",
                         LEAD_TRIGGER_COMPLETE_QUEST: "Выберите задание, после которого придёт письмо"}


def lead_trigger_level(value) -> Optional[int]:
    """A trigger level -> int in 1..LEAD_TRIGGER_LEVEL_MAX; None stays None; anything else -> ValueError."""
    if value is None:
        return None
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError(MSG_LEAD_TRIGGER_LEVEL)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(MSG_LEAD_TRIGGER_LEVEL)
    if not 1 <= number <= LEAD_TRIGGER_LEVEL_MAX:
        raise ValueError(MSG_LEAD_TRIGGER_LEVEL)
    return number


class LeadLetterTrigger(BaseModel):
    """When a letter goes out: entering a region (optionally from a level, FEAT-255) / reaching a level /
    completing a quest (one per quest)."""
    kind: str
    region_id: Optional[conint(ge=1)] = None
    level: Optional[int] = None
    quest_id: Optional[conint(ge=1)] = None

    _level = validator("level", pre=True, allow_reuse=True)(lead_trigger_level)

    @root_validator(skip_on_failure=True)
    def _one_field_of_its_kind(cls, values):
        kind = values.get("kind")
        field = LEAD_TRIGGER_FIELD.get(kind)
        if field is None:
            raise ValueError("Неизвестное условие отправки письма")
        if values.get(field) is None:
            raise ValueError(_LEAD_TRIGGER_MISSING[kind])
        keep = {field, *LEAD_TRIGGER_OPTIONAL.get(kind, ())}
        return {"kind": kind, **{f: (values.get(f) if f in keep else None) for f in LEAD_TRIGGER_FIELD.values()}}


def _strip_lead_text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


class QuestCreate(BaseModel):
    # FEAT-222: required for an NPC quest (source_type 'npc'), must be empty for a board quest (checked in crud)
    npc_id: Optional[int] = None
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
    shadow_reward: Optional[int] = Field(None, ge=0, le=SHADOW_REWARD_LIMIT)  # FEAT-228: NULL / 0 = none
    reward_title_id: Optional[int] = Field(None, ge=1)  # FEAT-233: a title for completing (existence checked in crud)
    # FEAT-229: issued at accept (never taken back) + failure penalty (NULL / 0 = none). Cross-field rules in crud.
    issue_items: Optional[List[QuestIssueItemWrite]] = None
    fail_reputation_penalty: Optional[int] = Field(None, ge=0, le=FAIL_PENALTY_LIMIT)
    fail_shadow_penalty: Optional[int] = Field(None, ge=0, le=FAIL_PENALTY_LIMIT)
    # FEAT-205: faction quest, the rank needed, faction points for completing (existence checked in crud)
    faction_id: Optional[int] = Field(None, ge=1)
    min_faction_rank_id: Optional[int] = Field(None, ge=1)
    faction_points_rewards: Optional[List[QuestFactionPoints]] = None
    # FEAT-219: chains (all-of), where it is turned in, reward variants (0 or 2..6)
    prerequisite_quest_ids: Optional[conlist(int, max_items=QUEST_PREREQUISITES_MAX)] = None
    turn_in_mode: Optional[str] = QUEST_TURN_IN_JOURNAL
    turn_in_npc_id: Optional[int] = Field(None, ge=1)
    reward_options: Optional[List[RewardOptionWrite]] = None
    # FEAT-220: None (PUT) = unchanged, [] = stageless, else 1..20 stages
    stages: Optional[List[QuestStageWrite]] = None
    # FEAT-221: time limit (minutes, NULL = none), retake after a failure (NULL / 0 = right away) or never,
    # fail conditions (any-of, ≤10), party quest (taken by a party leader, reward to every participant)
    time_limit_minutes: Optional[conint(ge=1, le=QUEST_TIME_LIMIT_MAX_MINUTES)] = None
    retry_cooldown_minutes: Optional[conint(ge=0, le=QUEST_TIME_LIMIT_MAX_MINUTES)] = None
    fail_is_final: bool = False
    fail_conditions: Optional[List[FailConditionValue]] = None
    is_party: bool = False
    # FEAT-222: source (npc | board), the board, the customer signature (+ optional real NPC, link only), the
    # note look ('' / None = automatic) and the seal colour. Cross-field rules are checked in crud.
    source_type: Optional[str] = None
    board_id: Optional[int] = Field(None, ge=1)
    customer_text: Optional[constr(max_length=QUEST_CUSTOMER_TEXT_MAX)] = None
    customer_npc_id: Optional[int] = Field(None, ge=1)
    notice_style: Optional[str] = None
    seal_color: Optional[str] = None
    # FEAT-223: item source (linked items, take the note at accept), place source (location, scene, hidden
    # until the requirements are met) and the turn-in board for turn_in_mode 'board' (any source)
    source_item_ids: Optional[conlist(conint(ge=1), max_items=QUEST_SOURCE_ITEMS_MAX)] = None
    consume_source_item: Optional[bool] = None
    place_location_id: Optional[conint(ge=1)] = None
    discovery_text: Optional[constr(max_length=DISCOVERY_TEXT_MAX)] = None
    discovery_hidden_until_met: Optional[bool] = None
    turn_in_board_id: Optional[conint(ge=1)] = None
    # FEAT-227: a world quest (only `standard`; checked in crud) and the take conditions (all-of, ≤10)
    is_world: Optional[bool] = None
    take_conditions: Optional[List[DialogueConditionValue]] = None
    # FEAT-230: «всегда на доске» — shown outside the rotating pool of its source
    pool_pinned: Optional[bool] = None
    # FEAT-245: «Скрыть, где берут это задание» (no source hint in other quests' requirement lines)
    hide_source_hint: Optional[bool] = None
    # FEAT-258: «Показывать этапы заранее» (absent / null: create = not is_world; PUT = unchanged, but reset to
    # `not is_world` when the world flag changes)
    show_stages: Optional[bool] = None
    # FEAT-252: «судьба жителя» on ANY completion of the quest (<= 5, one per NPC; null on PUT = unchanged)
    npc_fates: Optional[List[NpcFateRule]] = None
    # FEAT-249 stage 3 (PUT: absent = unchanged, null / '' clears; `after_lead_quest_ids` null = unchanged, [] clears)
    lead_hint: Optional[constr(max_length=LEAD_HINT_MAX)] = None
    lead_letter: Optional[constr(max_length=LEAD_LETTER_MAX)] = None
    lead_letter_trigger: Optional[LeadLetterTrigger] = None
    after_lead_quest_ids: Optional[conlist(conint(ge=1), max_items=AFTER_LEADS_MAX)] = None
    # FEAT-260: what NPCs must not know (null on PUT = unchanged, [] clears; references checked in `quest_secrets`)
    npc_secrets: Optional[List[NpcSecretWrite]] = None

    _lead_text = validator("lead_hint", "lead_letter", allow_reuse=True)(_strip_lead_text)
    _source = validator("source_type", allow_reuse=True)(validate_quest_source)
    _npc_fates = validator("npc_fates", allow_reuse=True)(validate_npc_fates)  # FEAT-252
    _npc_secrets = validator("npc_secrets", allow_reuse=True)(validate_npc_secrets)  # FEAT-260
    _take_count = validator("take_conditions", pre=True, allow_reuse=True)(_take_conditions_count)
    _take_plain = validator("take_conditions", allow_reuse=True)(_fail_conditions_plain)
    _source_items = validator("source_item_ids", allow_reuse=True)(validate_source_item_ids)
    _discovery_text = validator("discovery_text", allow_reuse=True)(strip_discovery_text)
    _notice_style = validator("notice_style", allow_reuse=True)(validate_notice_style)
    _seal_color = validator("seal_color", allow_reuse=True)(validate_seal_color)
    _customer_text = validator("customer_text", allow_reuse=True)(strip_customer_text)
    _tier = validator("min_reputation_tier", pre=True, allow_reuse=True)(validate_tier_code)
    _fame_tier = validator("min_fame_tier", pre=True, allow_reuse=True)(validate_fame_tier_code)
    _faction_points = validator("faction_points_rewards", allow_reuse=True)(validate_faction_points_rewards)
    _turn_in_mode = validator("turn_in_mode", allow_reuse=True)(validate_turn_in_mode)
    _prerequisites = validator("prerequisite_quest_ids", allow_reuse=True)(validate_prerequisite_ids)
    _reward_options = validator("reward_options", allow_reuse=True)(validate_reward_options)
    _stages = validator("stages", allow_reuse=True)(validate_quest_stages)
    _issue_items = validator("issue_items", allow_reuse=True)(validate_issue_items)  # FEAT-229
    _fail_count = validator("fail_conditions", pre=True, allow_reuse=True)(_fail_conditions_count)
    _fail_plain = validator("fail_conditions", allow_reuse=True)(_fail_conditions_plain)

    @validator("fail_is_final", "is_party", pre=True)
    def _flag_default(cls, value):
        return bool(value) if value is not None else False

    @root_validator(skip_on_failure=True)
    def _turn_in_npc_only_for_npc_mode(cls, values):
        if values.get("turn_in_mode") == QUEST_TURN_IN_JOURNAL and values.get("turn_in_npc_id") is not None:
            raise ValueError("НПС для сдачи указывается только при сдаче у НПС")
        return values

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
    shadow_reward: Optional[int] = Field(None, ge=0, le=SHADOW_REWARD_LIMIT)  # FEAT-228: NULL / 0 = none
    reward_title_id: Optional[int] = Field(None, ge=1)  # FEAT-233: a title for completing (existence checked in crud)
    # FEAT-229: issued at accept (never taken back) + failure penalty (NULL / 0 = none). Cross-field rules in crud.
    issue_items: Optional[List[QuestIssueItemWrite]] = None
    fail_reputation_penalty: Optional[int] = Field(None, ge=0, le=FAIL_PENALTY_LIMIT)
    fail_shadow_penalty: Optional[int] = Field(None, ge=0, le=FAIL_PENALTY_LIMIT)
    # FEAT-205: faction quest, the rank needed, faction points for completing (existence checked in crud)
    faction_id: Optional[int] = Field(None, ge=1)
    min_faction_rank_id: Optional[int] = Field(None, ge=1)
    faction_points_rewards: Optional[List[QuestFactionPoints]] = None
    # FEAT-219: chains (all-of), where it is turned in, reward variants (0 or 2..6)
    prerequisite_quest_ids: Optional[conlist(int, max_items=QUEST_PREREQUISITES_MAX)] = None
    turn_in_mode: Optional[str] = None
    turn_in_npc_id: Optional[int] = Field(None, ge=1)
    reward_options: Optional[List[RewardOptionWrite]] = None
    # FEAT-220: None (PUT) = unchanged, [] = stageless, else 1..20 stages
    stages: Optional[List[QuestStageWrite]] = None
    # FEAT-221: time limit (minutes, NULL = none), retake after a failure (NULL / 0 = right away) or never,
    # fail conditions (any-of, ≤10), party quest (taken by a party leader, reward to every participant)
    time_limit_minutes: Optional[conint(ge=1, le=QUEST_TIME_LIMIT_MAX_MINUTES)] = None
    retry_cooldown_minutes: Optional[conint(ge=0, le=QUEST_TIME_LIMIT_MAX_MINUTES)] = None
    fail_is_final: Optional[bool] = None  # None (PUT) = unchanged
    fail_conditions: Optional[List[FailConditionValue]] = None
    is_party: Optional[bool] = None
    # FEAT-222: absent = unchanged; moving a quest NPC <-> board = `source_type` + `npc_id` / `board_id`
    npc_id: Optional[int] = Field(None, ge=1)
    # FEAT-222: source (npc | board), the board, the customer signature (+ optional real NPC, link only), the
    # note look ('' / None = automatic) and the seal colour. Cross-field rules are checked in crud.
    source_type: Optional[str] = None
    board_id: Optional[int] = Field(None, ge=1)
    customer_text: Optional[constr(max_length=QUEST_CUSTOMER_TEXT_MAX)] = None
    customer_npc_id: Optional[int] = Field(None, ge=1)
    notice_style: Optional[str] = None
    seal_color: Optional[str] = None
    # FEAT-223: item source (linked items, take the note at accept), place source (location, scene, hidden
    # until the requirements are met) and the turn-in board for turn_in_mode 'board' (any source)
    source_item_ids: Optional[conlist(conint(ge=1), max_items=QUEST_SOURCE_ITEMS_MAX)] = None
    consume_source_item: Optional[bool] = None
    place_location_id: Optional[conint(ge=1)] = None
    discovery_text: Optional[constr(max_length=DISCOVERY_TEXT_MAX)] = None
    discovery_hidden_until_met: Optional[bool] = None
    turn_in_board_id: Optional[conint(ge=1)] = None
    # FEAT-227: a world quest (only `standard`; checked in crud) and the take conditions (all-of, ≤10)
    is_world: Optional[bool] = None
    take_conditions: Optional[List[DialogueConditionValue]] = None
    # FEAT-230: «всегда на доске» — shown outside the rotating pool of its source
    pool_pinned: Optional[bool] = None
    # FEAT-245: «Скрыть, где берут это задание» (no source hint in other quests' requirement lines)
    hide_source_hint: Optional[bool] = None
    # FEAT-258: «Показывать этапы заранее» (absent / null: create = not is_world; PUT = unchanged, but reset to
    # `not is_world` when the world flag changes)
    show_stages: Optional[bool] = None
    # FEAT-252: «судьба жителя» on ANY completion of the quest (<= 5, one per NPC; null on PUT = unchanged)
    npc_fates: Optional[List[NpcFateRule]] = None
    # FEAT-249 stage 3 (PUT: absent = unchanged, null / '' clears; `after_lead_quest_ids` null = unchanged, [] clears)
    lead_hint: Optional[constr(max_length=LEAD_HINT_MAX)] = None
    lead_letter: Optional[constr(max_length=LEAD_LETTER_MAX)] = None
    lead_letter_trigger: Optional[LeadLetterTrigger] = None
    after_lead_quest_ids: Optional[conlist(conint(ge=1), max_items=AFTER_LEADS_MAX)] = None
    # FEAT-260: what NPCs must not know (null on PUT = unchanged, [] clears; references checked in `quest_secrets`)
    npc_secrets: Optional[List[NpcSecretWrite]] = None

    _lead_text = validator("lead_hint", "lead_letter", allow_reuse=True)(_strip_lead_text)
    _source = validator("source_type", allow_reuse=True)(validate_quest_source)
    _npc_fates = validator("npc_fates", allow_reuse=True)(validate_npc_fates)  # FEAT-252
    _npc_secrets = validator("npc_secrets", allow_reuse=True)(validate_npc_secrets)  # FEAT-260
    _take_count = validator("take_conditions", pre=True, allow_reuse=True)(_take_conditions_count)
    _take_plain = validator("take_conditions", allow_reuse=True)(_fail_conditions_plain)
    _source_items = validator("source_item_ids", allow_reuse=True)(validate_source_item_ids)
    _discovery_text = validator("discovery_text", allow_reuse=True)(strip_discovery_text)
    _notice_style = validator("notice_style", allow_reuse=True)(validate_notice_style)
    _seal_color = validator("seal_color", allow_reuse=True)(validate_seal_color)
    _customer_text = validator("customer_text", allow_reuse=True)(strip_customer_text)
    _tier = validator("min_reputation_tier", pre=True, allow_reuse=True)(validate_tier_code)
    _fame_tier = validator("min_fame_tier", pre=True, allow_reuse=True)(validate_fame_tier_code)
    _faction_points = validator("faction_points_rewards", allow_reuse=True)(validate_faction_points_rewards)
    _turn_in_mode = validator("turn_in_mode", allow_reuse=True)(validate_turn_in_mode)
    _prerequisites = validator("prerequisite_quest_ids", allow_reuse=True)(validate_prerequisite_ids)
    _reward_options = validator("reward_options", allow_reuse=True)(validate_reward_options)
    _stages = validator("stages", allow_reuse=True)(validate_quest_stages)
    _issue_items = validator("issue_items", allow_reuse=True)(validate_issue_items)  # FEAT-229
    _fail_count = validator("fail_conditions", pre=True, allow_reuse=True)(_fail_conditions_count)
    _fail_plain = validator("fail_conditions", allow_reuse=True)(_fail_conditions_plain)

    @root_validator(skip_on_failure=True)
    def _turn_in_npc_only_for_npc_mode(cls, values):
        if values.get("turn_in_mode") == QUEST_TURN_IN_JOURNAL and values.get("turn_in_npc_id") is not None:
            raise ValueError("НПС для сдачи указывается только при сдаче у НПС")
        return values

class WorldQuestStateRead(BaseModel):
    """FEAT-227: the world state of a world quest (admin chip): open | reserved | closed."""
    status: str = "open"
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None  # turn_in | target_gone | admin
    winner_name: Optional[str] = None
    ending_title: Optional[str] = None


class QuestRead(BaseModel):
    id: int
    npc_id: Optional[int] = None  # FEAT-222: NULL for a board quest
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
    shadow_reward: Optional[int] = None  # FEAT-228
    reward_title_id: Optional[int] = None  # FEAT-233
    # FEAT-229: [{item_id, quantity, stolen_item_id, item_name, stolen_item_name}] + the failure penalty
    issue_items: List[dict] = []
    fail_reputation_penalty: Optional[int] = None
    fail_shadow_penalty: Optional[int] = None
    faction_id: Optional[int] = None
    min_faction_rank_id: Optional[int] = None
    faction_points_rewards: Optional[List[dict]] = None
    objectives: List[QuestObjectiveRead] = []

    @validator("issue_items", pre=True, always=True)
    def _issue_items_list(cls, value):  # FEAT-229: the ORM column is NULL for a quest without issued items
        if value is None:
            return []
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return []
        return value if isinstance(value, list) else []
    # FEAT-219
    prerequisite_quest_ids: List[int] = []
    turn_in_mode: Optional[str] = QUEST_TURN_IN_JOURNAL
    turn_in_npc_id: Optional[int] = None
    reward_options: List["RewardOptionRead"] = []
    # FEAT-220: stages by (sort_order, id); empty = stageless
    stages: List["QuestStageRead"] = []
    # FEAT-221: time limit / retake / fail conditions / party
    time_limit_minutes: Optional[int] = None
    retry_cooldown_minutes: Optional[int] = None
    fail_is_final: bool = False
    fail_conditions: Optional[List[dict]] = None
    is_party: bool = False
    # FEAT-222: source, board, customer, note look (stored + the effective one after the read-time default)
    source_type: str = QUEST_SOURCE_NPC
    board_id: Optional[int] = None
    board_name: Optional[str] = None
    customer_text: Optional[str] = None
    customer_npc_id: Optional[int] = None
    notice_style: Optional[str] = None
    seal_color: Optional[str] = None
    effective_notice_style: Optional[str] = None
    # FEAT-223: item source (linked items), place source, turn-in board
    consume_source_item: bool = True
    source_items: List["QuestSourceItemRead"] = []
    place_location_id: Optional[int] = None
    place_location_name: Optional[str] = None
    discovery_text: Optional[str] = None
    discovery_hidden_until_met: bool = True
    turn_in_board_id: Optional[int] = None
    turn_in_board_name: Optional[str] = None
    # FEAT-224: GM assignments of the quest (open offers / every assignment row)
    open_offers_count: int = 0
    assignments_count: int = 0
    # FEAT-227: world quest + its state (None for an ordinary quest), take conditions
    is_world: bool = False
    world_state: Optional["WorldQuestStateRead"] = None
    take_conditions: Optional[List[dict]] = None
    pool_pinned: bool = False  # FEAT-230
    hide_source_hint: bool = False  # FEAT-245
    show_stages: bool = True  # FEAT-258
    # admin hints: dead / deleted / unplaced turn-in NPC, inactive previous quest, stage / dialogue hints
    warnings: List[str] = []
    # FEAT-252: quest-level «судьба жителя» rules + the editor hints of every rule (quest and endings)
    npc_fates: Optional[List[dict]] = None
    npc_fate_warnings: List[str] = []
    # FEAT-249 stage 3
    lead_hint: Optional[str] = None
    lead_letter: Optional[str] = None
    lead_letter_trigger: Optional[dict] = None
    after_lead_quest_ids: List[int] = []
    # FEAT-260 (this answer is for admins only)
    npc_secrets: List[NpcSecretRead] = []
    npc_secret_candidates: List[NpcSecretCandidate] = []

    @validator("npc_secrets", pre=True, always=True)
    def _default_secrets(cls, value):
        return value or []  # NULL = no marks

    @validator("source_type", pre=True, always=True)
    def _default_source(cls, value):
        return value or QUEST_SOURCE_NPC  # a transient (unsaved) ORM quest has no server default yet

    @validator("consume_source_item", "discovery_hidden_until_met", "show_stages", pre=True, always=True)
    def _default_on(cls, value):
        return True if value is None else bool(value)  # FEAT-223: NULL of a transient quest = the default (on)

    @validator("turn_in_mode", pre=True, always=True)
    def _default_turn_in_mode(cls, value):
        return value or QUEST_TURN_IN_JOURNAL  # a transient (unsaved) ORM quest has no server default yet

    @validator("fail_is_final", "is_party", "is_world", "pool_pinned", "hide_source_hint", pre=True, always=True)
    def _default_flags(cls, value):
        return bool(value)  # FEAT-221: NULL of a transient quest = off

    class Config:
        orm_mode = True

class QuestListItem(BaseModel):
    id: int
    npc_id: Optional[int] = None  # FEAT-222: NULL for a board quest
    title: str
    quest_type: str = 'standard'
    min_level: int = 1
    is_active: bool = True
    created_at: Optional[datetime] = None
    warnings: List[str] = []  # FEAT-219
    stages_count: int = 0     # FEAT-220
    time_limit_minutes: Optional[int] = None  # FEAT-221
    is_party: bool = False                    # FEAT-221
    # FEAT-222
    source_type: str = QUEST_SOURCE_NPC
    board_id: Optional[int] = None
    board_name: Optional[str] = None
    customer_text: Optional[str] = None
    # FEAT-223
    source_items_count: int = 0
    place_location_id: Optional[int] = None
    place_location_name: Optional[str] = None
    turn_in_board_id: Optional[int] = None
    # FEAT-224
    open_offers_count: int = 0
    assignments_count: int = 0
    # FEAT-227
    is_world: bool = False
    world_state: Optional["WorldQuestStateRead"] = None
    pool_pinned: bool = False  # FEAT-230

    @validator("source_type", pre=True, always=True)
    def _default_source(cls, value):
        return value or QUEST_SOURCE_NPC

    @validator("is_party", "is_world", "pool_pinned", pre=True, always=True)
    def _default_party(cls, value):
        return bool(value)

    class Config:
        orm_mode = True


class QuestSourceItemRead(BaseModel):
    """FEAT-223: an item linked to an item-source quest (admin view)."""
    item_id: int
    name: Optional[str] = None
    image: Optional[str] = None
    has_read_text: bool = False
    exists: bool = True


# -------------------------------
#   FEAT-222: QUEST BOARDS (Admin)
# -------------------------------
def _board_conditions_count(value):
    if value is not None and isinstance(value, list) and len(value) > DIALOGUE_CONDITIONS_MAX:
        raise ValueError(f"Не больше {DIALOGUE_CONDITIONS_MAX} условий доступа")
    return value


def _board_conditions_plain(value):
    """Plain dicts, exact duplicates collapsed; [] -> None (an open board)."""
    out: List[dict] = []
    for record in value or []:
        if dict(record) not in out:
            out.append(dict(record))
    return out or None


def _board_name(value):
    value = (value or "").strip()
    if not value:
        raise ValueError("Укажите название доски")
    return value


def _board_description(value):
    value = (value or "").strip()
    return value or None


class QuestBoardWrite(BaseModel):
    """Create a board (POST). Access conditions = all-of dialogue-condition records (a reputation record
    without `region_id` judges the board's region); references are existence-checked in crud."""
    name: constr(max_length=QUEST_BOARD_NAME_MAX)
    description: Optional[constr(max_length=QUEST_BOARD_DESCRIPTION_MAX)] = None
    is_active: bool = True
    access_conditions: Optional[List[DialogueConditionValue]] = None
    faction_id: Optional[conint(ge=1)] = None
    min_faction_rank_id: Optional[conint(ge=1)] = None
    sort_order: conint(ge=0, le=QUEST_BOARD_SORT_MAX) = 0

    _name = validator("name", allow_reuse=True)(_board_name)
    _description = validator("description", allow_reuse=True)(_board_description)
    _conditions_count = validator("access_conditions", pre=True, allow_reuse=True)(_board_conditions_count)
    _conditions_plain = validator("access_conditions", allow_reuse=True)(_board_conditions_plain)

    @validator("is_active", pre=True)
    def _active_default(cls, value):
        return True if value is None else value


class QuestBoardUpdate(BaseModel):
    """Partial update (PUT): absent = unchanged; nullable fields cleared by an explicit null / []."""
    name: Optional[constr(max_length=QUEST_BOARD_NAME_MAX)] = None
    description: Optional[constr(max_length=QUEST_BOARD_DESCRIPTION_MAX)] = None
    is_active: Optional[bool] = None
    access_conditions: Optional[List[DialogueConditionValue]] = None
    faction_id: Optional[conint(ge=1)] = None
    min_faction_rank_id: Optional[conint(ge=1)] = None
    sort_order: Optional[conint(ge=0, le=QUEST_BOARD_SORT_MAX)] = None

    _description = validator("description", allow_reuse=True)(_board_description)
    _conditions_count = validator("access_conditions", pre=True, allow_reuse=True)(_board_conditions_count)
    _conditions_plain = validator("access_conditions", allow_reuse=True)(_board_conditions_plain)

    @validator("name")
    def _name_required(cls, value):
        return None if value is None else _board_name(value)


class QuestBoardAdmin(BaseModel):
    id: int
    location_id: int
    name: str
    description: Optional[str] = None
    is_active: bool = True
    access_conditions: Optional[List[dict]] = None
    faction_id: Optional[int] = None
    min_faction_rank_id: Optional[int] = None
    sort_order: int = 0
    created_at: Optional[datetime] = None
    quests_count: int = 0         # every quest of the board
    active_quests_count: int = 0  # switched-on quests


# -------------------------------
#   FEAT-230: quest pools of a source (board / NPC) — admin
# -------------------------------
class QuestPoolWrite(BaseModel):
    """PUT body: N of the rotating daily / weekly quests shown per quest day / week. NULL / 0 = no pool."""
    daily_size: Optional[conint(ge=0, le=50)] = None
    weekly_size: Optional[conint(ge=0, le=50)] = None


class QuestPoolQuestRef(BaseModel):
    id: int
    title: str
    quest_type: Optional[str] = None


class QuestPoolDay(BaseModel):
    label: str        # 'today' | 'tomorrow'
    date: str         # the quest day (00:00 UTC = 03:00 МСК)
    week_start: str   # the quest week's Monday
    daily: List[QuestPoolQuestRef] = []
    weekly: List[QuestPoolQuestRef] = []


class QuestPoolView(BaseModel):
    source_kind: str
    source_id: int
    daily_size: Optional[int] = None
    weekly_size: Optional[int] = None
    daily_total: int = 0    # rotation candidates (M): switched on, not pinned, not gone
    weekly_total: int = 0
    pinned: List[QuestPoolQuestRef] = []
    days: List[QuestPoolDay] = []
    next_daily_change: Optional[datetime] = None
    next_weekly_change: Optional[datetime] = None


# -------------------------------
#   QUEST SCHEMAS (Player)
# -------------------------------
class QuestAcceptRequest(BaseModel):
    character_id: int
    # FEAT-222 D9: the board the quest is taken at (required for board quests, must be omitted for NPC ones)
    board_id: Optional[int] = None

class QuestCompleteRequest(BaseModel):
    character_id: int
    # FEAT-219 §3.2 / §3.3: the NPC the quest is turned in at (NPC mode) and the picked reward variant
    npc_id: Optional[int] = None
    reward_option_id: Optional[int] = None
    # FEAT-222: the board the quest is turned in at (effective turn-in mode 'board')
    board_id: Optional[int] = None

class QuestAbandonRequest(BaseModel):
    character_id: int


class ItemQuestTakeRequest(BaseModel):
    """FEAT-223: take the quest opened by a note (POST /locations/quests/items/{item_id}/take)."""
    character_id: int


class DiscoveryActionRequest(BaseModel):
    """FEAT-223: take / pass by a place «находка» (POST /locations/{location_id}/discoveries/{quest_id}/...)."""
    character_id: int


class ReadableItemsRead(BaseModel):
    item_ids: List[int] = []


class RiddleStateRead(BaseModel):
    """FEAT-225 D12: what a player sees of a riddle objective (never its answers). `retry_at` (UTC) = the next
    allowed attempt while a cooldown / the 5 s gap runs, else None; `attempts_left` None = unlimited."""
    question: Optional[str] = None
    max_attempts: Optional[int] = None
    attempts_used: int = 0
    attempts_left: Optional[int] = None
    cooldown_minutes: Optional[int] = None
    retry_at: Optional[datetime] = None
    fail_on_exhaust: bool = False
    exhausted: bool = False


class ActiveRiddleRead(RiddleStateRead):
    """FEAT-225 D4: an open riddle of the quest a book opens (answered through the same route as the journal)."""
    character_quest_id: int
    objective_id: int
    description: str


class RiddleAnswerRequest(BaseModel):
    """FEAT-225 D10: POST /locations/quests/{character_quest_id}/objectives/{objective_id}/answer."""
    character_id: conint(ge=1)
    answer: constr(strip_whitespace=True, min_length=1, max_length=RIDDLE_ANSWER_MAX)

    class Config:
        extra = "forbid"


class RiddleAnswerResponse(BaseModel):
    """FEAT-225 D11: a wrong answer carries nothing about the answer itself."""
    correct: bool
    detail: str
    attempts_used: int
    attempts_left: Optional[int] = None  # None = unlimited
    retry_at: Optional[datetime] = None  # UTC, the next allowed attempt when a cooldown applies
    quest_failed: bool = False


class ReadPageRead(BaseModel):
    title: Optional[str] = None
    text: str


class ItemReadView(BaseModel):
    """FEAT-223 D4 / FEAT-225 D4: what the holder of an item reads — `pages` (>= 1; from `items.read_pages`, else
    one page from the description, else «Текст не разобрать.»). `quest` = the QuestAvailableRead-shaped card of
    the linked item quest (+ `source_type`), None when the item opens no (active, visible) quest.
    `active_riddles` = open riddles of the character's active row of that quest in its current stage."""
    item_id: int
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    pages: List[ReadPageRead]
    text_is_description: bool = False
    consume_item: bool = False
    bag_hint: Optional[str] = None  # «Записка уйдёт в задание» when taking consumes the note
    quest: Optional[dict] = None
    active_riddles: List[ActiveRiddleRead] = []


class LocationDiscoveryRead(BaseModel):
    quest: dict
    discovery_text: Optional[str] = None


class LocationDiscoveriesView(BaseModel):
    location_id: int
    location_name: Optional[str] = None
    discoveries: List[LocationDiscoveryRead] = []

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
    # FEAT-219: per-event replay key (receipt in quest_event_receipts; a repeated key skips the event)
    source_key: Optional[constr(min_length=1, max_length=QUEST_SOURCE_KEY_MAX_LENGTH)] = None


class QuestProgressBatchRequest(BaseModel):
    """FEAT-218: many quest events in one transaction; a repeated `source_key` is a no-op."""
    source_key: Optional[constr(min_length=1, max_length=QUEST_SOURCE_KEY_MAX_LENGTH)] = None
    events: conlist(QuestAutoProgressRequest, min_items=1, max_items=QUEST_EVENT_BATCH_MAX)


class QuestProgressBatchResponse(BaseModel):
    duplicate: bool = False
    updated: int = 0
    skipped: int = 0  # FEAT-219: events skipped because their own source_key was seen before


class EscortStateRead(BaseModel):
    """FEAT-253: the journal block of an `escort_npc` objective. state: waiting (not started / an attempt ended
    softly — may start again) | active (the NPC walks with the leader) | arrived. `deadline_at` (UTC) of the
    running attempt; `can_start` + `start_hint` tell whether «Взять с собой» works now and why not;
    `last_attempt_text` = how the previous attempt ended («Время вышло — житель вернулся домой»)."""
    state: str
    npc_id: int
    npc_name: Optional[str] = None
    npc_avatar: Optional[str] = None
    npc_location_id: Optional[int] = None
    npc_location_name: Optional[str] = None
    destination_location_id: Optional[int] = None
    destination_location_name: Optional[str] = None
    time_limit_minutes: Optional[int] = None
    on_success: str = "stay"
    escort_id: Optional[int] = None
    leader_character_id: Optional[int] = None
    leader_name: Optional[str] = None
    started_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    can_start: bool = False
    start_hint: Optional[str] = None
    last_attempt_text: Optional[str] = None


class EscortStartRequest(BaseModel):
    """FEAT-253: «Взять с собой» — the journal entry (`character_quest_id` = the journal `id`) and its objective."""
    character_id: int = Field(..., ge=1)
    character_quest_id: int = Field(..., ge=1)
    objective_id: int = Field(..., ge=1)


class EscortStartResponse(BaseModel):
    detail: str
    escort: EscortStateRead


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
    params: Optional[dict] = None  # FEAT-219: per-type parameters (UI hints); FEAT-225: None for riddles
    riddle: Optional[RiddleStateRead] = None  # FEAT-225 D12: riddle objectives only
    escort: Optional[EscortStateRead] = None  # FEAT-253: escort_npc objectives only


class QuestRewardItemRead(BaseModel):
    item_id: int
    quantity: int = 1
    item_name: Optional[str] = None
    item_image: Optional[str] = None


class QuestWantedRead(BaseModel):
    """FEAT-271: the «розыск» a reached ending puts on the character (player side: where, never the points)."""
    scope: str  # 'region' | 'country'
    region_id: Optional[int] = None
    country_id: Optional[int] = None
    name: Optional[str] = None  # the region / country name (None = deleted since)


class QuestRewardTitleRead(BaseModel):
    """FEAT-233: a title a quest gives («Титул: <name>»); `name` is None only when the title was deleted."""
    id: int
    name: Optional[str] = None


class RewardOptionRead(BaseModel):
    """FEAT-219: a reward variant of a quest (items enriched with name / image)."""
    id: int
    title: Optional[str] = None
    sort_order: int = 0
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: List[QuestRewardItemRead] = []


class QuestStageRead(BaseModel):
    """FEAT-220: a stage of a quest (admin). `next_stage_index` mirrors `next_stage_id` for the editor."""
    id: int
    title: str
    description: Optional[str] = None
    sort_order: int = 0
    is_ending: bool = False
    next_stage_id: Optional[int] = None
    next_stage_index: Optional[int] = None
    ending_title: Optional[str] = None
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: List[QuestRewardItemRead] = []
    fail_conditions: Optional[List[dict]] = None  # FEAT-221
    reward_reputation: Optional[int] = None  # FEAT-227 (ending only; null = the quest's value)
    reward_fame: Optional[int] = None
    reward_shadow: Optional[int] = None  # FEAT-228
    reward_title_id: Optional[int] = None  # FEAT-233 (ending only; granted in addition to the quest's title)
    npc_fates: Optional[List[dict]] = None  # FEAT-252 (ending only)
    wanted_region_id: Optional[int] = None  # FEAT-271 (ending only; one scope)
    wanted_country_id: Optional[int] = None
    wanted_points: Optional[int] = None


QuestRead.update_forward_refs(RewardOptionRead=RewardOptionRead, QuestStageRead=QuestStageRead,
                              WorldQuestStateRead=WorldQuestStateRead)
QuestListItem.update_forward_refs(WorldQuestStateRead=WorldQuestStateRead)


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
    kind: str = "reward"  # FEAT-229: reward | issue (given at accept) | stolen (a parcel turned stolen)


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
    stage_id: Optional[int] = None  # FEAT-220
    attempts_used: int = 0  # FEAT-225: riddle answers spent (0 for other types)


class AdminQuestPartyParticipantRead(BaseModel):
    """FEAT-221: a participant of a holder's party run (admin progress panel)."""
    character_id: int
    name: Optional[str] = None
    status: str


class AdminQuestHolderRead(BaseModel):
    character_quest_id: int
    character_id: int
    character_name: Optional[str] = None
    accepted_at: Optional[datetime] = None
    objectives: List[AdminProgressObjectiveRead] = []
    # FEAT-220: the holder's stage (None = stageless quest)
    current_stage_id: Optional[int] = None
    current_stage_title: Optional[str] = None
    # FEAT-221: deadline (UTC, None = no limit) and the party run of the row: every participant of the run
    # with the status of his row (active / completed / failed) and the party's current leader
    deadline_at: Optional[datetime] = None
    party_run_id: Optional[int] = None
    party_leader_character_id: Optional[int] = None
    party_participants: List[AdminQuestPartyParticipantRead] = []


ADMIN_FAIL_SCOPES = ("character", "party")


class AdminQuestFailRequest(BaseModel):
    """FEAT-221 §3.2.3: fail a holder's quest by hand. `reason` = the text the player sees (None = «Провалено
    администрацией»); `scope` 'party' fails the whole party run (ignored for solo rows)."""
    reason: Optional[constr(strip_whitespace=True, max_length=255)] = None
    scope: Literal["character", "party"] = "party"


class AdminQuestFailResponse(BaseModel):
    failed_character_quest_ids: List[int] = []


class AdminStageMoveRequest(BaseModel):
    """FEAT-220: move a holder of a staged quest to a stage (stuck players)."""
    stage_id: int = Field(..., ge=1)


class AdminStageMoveResponse(BaseModel):
    character_quest_id: int
    current_stage_id: Optional[int] = None
    current_stage_title: Optional[str] = None


class AdminQuestProgressPage(BaseModel):
    total: int
    items: List[AdminQuestHolderRead] = []


class AdminProgressToggleRequest(BaseModel):
    completed: bool

class QuestEndingRead(BaseModel):
    """FEAT-220: the ending a staged quest reached / will reach (`ending_title`, else the stage title).
    FEAT-227: + the ending's own reputation / fame (null = the quest's values apply)."""
    stage_id: int
    title: Optional[str] = None
    reputation: Optional[int] = None
    fame: Optional[int] = None
    shadow: Optional[int] = None  # FEAT-228


class QuestCurrentStageRead(BaseModel):
    """FEAT-220 §3.7: the holder's current stage (journal). `number` = position on the holder's own path
    (passed stages + 1) — future stages / how many remain are never sent. `awaiting_choice` = a fork (waits
    for a dialogue choice). Ending only: `ending_title` + the ending bonus (added to the base reward and the
    chosen option at turn-in)."""
    id: int
    number: int = 1
    title: str
    description: Optional[str] = None
    is_ending: bool = False
    ending_title: Optional[str] = None
    awaiting_choice: bool = False
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: List[QuestRewardItemRead] = []


class QuestStagePathObjective(BaseModel):
    description: str
    target_count: int = 1


class QuestStagePathStep(BaseModel):
    title: str
    objectives: List[QuestStagePathObjective] = []


class QuestStagePathRead(BaseModel):
    """FEAT-258: the visible stages (from the first / current one up to the first fork). A whitelist: nothing about
    endings, branches, rewards, descriptions or ids. `decision_ahead` = the rest depends on the player's choice."""
    stages: List[QuestStagePathStep] = []
    decision_ahead: bool = False


class QuestPastStageRead(BaseModel):
    """FEAT-220: a passed stage of the holder's path. `choice_text` = the dialogue answer given ON this
    stage (the one that took the player out of it), None when it was left by objectives / admin."""
    stage_id: int
    title: str
    choice_text: Optional[str] = None
    entered_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class QuestFailConditionRead(BaseModel):
    """FEAT-221 decision 21: a fail condition as the player sees it («Провал, если: <text>»)."""
    kind: str
    text: str


class QuestPartyParticipantRead(BaseModel):
    """FEAT-221 §3.7: a participant of a party run; `active` False = dropped out (left / failed / overdue);
    `status` = his row's status (active / completed / failed)."""
    character_id: int
    name: Optional[str] = None
    avatar: Optional[str] = None
    active: bool = True
    status: Optional[str] = None


class QuestPartyRead(BaseModel):
    """FEAT-221 §3.7: the party block of a journal entry (None for solo quests). `leader_character_id` = the
    party's CURRENT leader; `can_turn_in` = the viewer may turn the run in (the current leader when he is still
    a participant, else any active participant — decision 14)."""
    run_id: int
    party_id: Optional[int] = None
    leader_character_id: Optional[int] = None
    is_leader: bool = False
    can_turn_in: bool = False
    participants: List[QuestPartyParticipantRead] = []


class ActiveQuestRead(BaseModel):
    id: int
    quest_id: int
    title: str
    description: Optional[str] = None
    quest_type: str
    npc_id: Optional[int] = None  # FEAT-222: NULL for a board quest
    status: str
    accepted_at: Optional[datetime] = None
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[QuestRewardItemRead]] = None
    objectives: List[ObjectiveProgressRead] = []
    # FEAT-219 §3.2: EFFECTIVE turn-in place ('npc' only while that NPC is alive and placed; otherwise the
    # quest falls back to the journal) and the reward variants (§3.3)
    turn_in_mode: str = 'journal'
    turn_in_npc_id: Optional[int] = None
    turn_in_npc_name: Optional[str] = None
    turn_in_location_id: Optional[int] = None
    turn_in_location_name: Optional[str] = None
    can_turn_in_from_journal: bool = True
    reward_options: List[RewardOptionRead] = []
    # FEAT-220: stages. Stageless: has_stages False, at_ending True, current_stage None, past_stages [];
    # `objectives` = the current stage's objectives only (stageless: all). Turn-in-able = objectives done
    # AND at_ending.
    has_stages: bool = False
    at_ending: bool = True
    current_stage: Optional[QuestCurrentStageRead] = None
    past_stages: List[QuestPastStageRead] = []
    # FEAT-258: the way ahead, `stages[0]` = the current stage; None = stageless or hidden (`has_stages` tells which)
    stage_path: Optional[QuestStagePathRead] = None
    # FEAT-221: timer (deadline in UTC + seconds left at the moment of the response; None = no limit), fail
    # conditions of the quest + the current stage, the party block (task #3; None = solo)
    deadline_at: Optional[datetime] = None
    seconds_left: Optional[int] = None
    time_limit_minutes: Optional[int] = None
    expires_quietly: bool = False  # FEAT-242: daily / weekly limit — expiry removes the quest without a penalty
    fail_conditions: List[QuestFailConditionRead] = []
    party: Optional[QuestPartyRead] = None
    # FEAT-222: where a board quest came from (the board + its location, the customer signature) and the
    # EFFECTIVE turn-in board (turn_in_mode 'board'; its location = turn_in_location_id / _name)
    source_type: str = QUEST_SOURCE_NPC
    board_id: Optional[int] = None
    board_name: Optional[str] = None
    board_location_id: Optional[int] = None
    board_location_name: Optional[str] = None
    customer_text: Optional[str] = None
    turn_in_board_id: Optional[int] = None
    turn_in_board_name: Optional[str] = None
    # FEAT-223: an item quest — the note read to take it; a place quest — the location of the «находка»
    source_item_id: Optional[int] = None
    source_item_name: Optional[str] = None
    source_location_id: Optional[int] = None
    source_location_name: Optional[str] = None
    # FEAT-224 D10: given by a GM (any source) — the constant signature «Летописец» and the GM's message; never
    # the moderator's identity
    assigned_by_gm: bool = False
    gm_signature: Optional[str] = None
    gm_message: Optional[str] = None
    is_world: bool = False  # FEAT-227: «Мировое событие»
    reward_shadow: int = 0  # FEAT-228: «Тень +N» this turn-in gives now (the reached ending's value wins)
    reward_wanted: Optional[QuestWantedRead] = None  # FEAT-271: the reached ending puts the character under the law
    # FEAT-233: titles this turn-in would give now (the quest's + the reached ending's)
    reward_titles: List[QuestRewardTitleRead] = []
    # FEAT-229: the items issued at accept and the penalty of a failure (same shape as the quest card)
    issued_items: List[dict] = []
    issued_become_stolen: bool = False
    fail_reputation_penalty: int = 0
    fail_shadow_penalty: int = 0

    class Config:
        orm_mode = True

class QuestPartyRewardRead(BaseModel):
    """FEAT-221 §3.4.5: the full quest reward one participant of a party run received."""
    character_id: int
    name: Optional[str] = None
    reward_currency: int = 0
    reward_exp: int = 0


class QuestCompleteResponse(BaseModel):
    success: bool
    message: str
    # FEAT-219: totals — base reward + the chosen option
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: Optional[List[QuestRewardItemRead]] = None
    new_balance: Optional[int] = None
    # FEAT-218 R13: reward items not delivered yet (retry from the journal)
    pending_rewards: List[RewardGrantRead] = []
    chosen_option: Optional[RewardOptionRead] = None  # FEAT-219 §3.3
    ending: Optional[QuestEndingRead] = None  # FEAT-220: the ending reached (bonus already in the totals)
    # FEAT-221 §3.4.5: a party quest — what every rewarded participant got (the caller included); [] = solo
    party_rewards: List[QuestPartyRewardRead] = []
    reward_shadow: int = 0  # FEAT-228: the shadow sent to character-service (0 = none)
    reward_titles: List[QuestRewardTitleRead] = []  # FEAT-233: titles sent to character-service ([] = none)
    reward_wanted: Optional[QuestWantedRead] = None  # FEAT-271: the wanted sent to character-service (None = none)


# -------------------------------
#   FEAT-219: requirements, turn-in offers, history (player)
# -------------------------------
class QuestRequirementRead(BaseModel):
    kind: str  # quest_completed | min_level | reputation_tier | fame_tier
    text: str  # Russian, without «Нужно: »
    met: bool
    # FEAT-245: an unmet «задание «X»» line — where X is given («Где взять: Застава — Наставник»); the key is
    # left out when there is no hint (hidden by the admin, secret faction, inactive, item / personal source …)
    source_hint: Optional[str] = None


class TurnInOffer(BaseModel):
    """§3.2: an active quest of the caller's character that is turned in at this NPC."""
    quest_id: int
    character_quest_id: int
    title: str
    ready: bool
    missing: List[str] = []  # unfinished objectives «описание: 1/3» when not ready
    # FEAT-220: totals include the ending bonus of the current ending stage
    reward_currency: int = 0
    reward_exp: int = 0
    reward_items: List[QuestRewardItemRead] = []
    reward_options: List[RewardOptionRead] = []
    ending: Optional[QuestEndingRead] = None  # FEAT-220: the current stage when it is an ending
    reward_titles: List[QuestRewardTitleRead] = []  # FEAT-233: the quest's + the current ending's titles
    # FEAT-222: the board of a `board`-mode offer (None for NPC offers)
    board_id: Optional[int] = None
    board_name: Optional[str] = None


DialogueNodeResponse.update_forward_refs(TurnInOffer=TurnInOffer)


class CompletedQuestOption(BaseModel):
    id: int
    title: Optional[str] = None


class CompletedQuestRewards(BaseModel):
    currency: int = 0
    exp: int = 0
    items: List[QuestRewardItemRead] = []
    option: Optional[CompletedQuestOption] = None
    shadow: int = 0  # FEAT-228 (from the reward snapshot)
    titles: List[QuestRewardTitleRead] = []  # FEAT-233 (from the reward snapshot)
    wanted: Optional[QuestWantedRead] = None  # FEAT-271 (from the reward snapshot)


class CompletedQuestStageRead(BaseModel):
    title: str
    choice_text: Optional[str] = None
    entered_at: Optional[datetime] = None


class CompletedQuestRead(BaseModel):
    id: int  # character_quests.id (one entry per completion)
    quest_id: int
    title: str
    description: Optional[str] = None
    quest_type: str
    npc_id: Optional[int] = None
    npc_name: Optional[str] = None
    accepted_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    rewards: CompletedQuestRewards
    # FEAT-220: the ending reached + the stage path (`choice_text` = the answer given ON that stage)
    ending: Optional[QuestEndingRead] = None
    stages: List[CompletedQuestStageRead] = []
    # FEAT-222: a board quest — the board («Доска «X»») and the customer signature (npc_name is None)
    source_type: str = QUEST_SOURCE_NPC
    board_name: Optional[str] = None
    customer_text: Optional[str] = None
    # FEAT-223: «Найдено: записка «X»» / «Найдено в локации «Y»»
    source_item_id: Optional[int] = None
    source_item_name: Optional[str] = None
    source_location_id: Optional[int] = None
    source_location_name: Optional[str] = None
    # FEAT-224 D10: given by a GM (any source) — the constant signature «Летописец» and the GM's message; never
    # the moderator's identity
    assigned_by_gm: bool = False
    gm_signature: Optional[str] = None
    gm_message: Optional[str] = None
    is_world: bool = False  # FEAT-227


class CompletedQuestPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[CompletedQuestRead] = []


class FailedQuestRead(BaseModel):
    """FEAT-221 «Проваленные»: one entry per failure. `fail_reason` timeout | condition | dialogue | admin |
    abandoned | party_left | party_disbanded; `fail_text` = what the player reads; `final` = the quest is
    closed for good; `available_again_at` = end of the retake cooldown (UTC) while it runs, else None."""
    character_quest_id: int
    quest_id: int
    title: str
    accepted_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None
    fail_reason: Optional[str] = None
    fail_text: Optional[str] = None
    party: bool = False
    available_again_at: Optional[datetime] = None
    final: bool = False
    stages: List[CompletedQuestStageRead] = []
    # FEAT-223: source of the quest (item / place)
    source_type: str = QUEST_SOURCE_NPC
    source_item_id: Optional[int] = None
    source_item_name: Optional[str] = None
    source_location_id: Optional[int] = None
    source_location_name: Optional[str] = None
    # FEAT-224 D10: given by a GM (any source) — the constant signature «Летописец» and the GM's message; never
    # the moderator's identity
    assigned_by_gm: bool = False
    gm_signature: Optional[str] = None
    gm_message: Optional[str] = None
    is_world: bool = False  # FEAT-227
    # FEAT-229: what THIS failure cost (0 for a non-penalising one) and the issued items that turned stolen
    penalty_reputation: int = 0
    penalty_shadow: int = 0
    stolen_items: List[dict] = []


class FailedQuestPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[FailedQuestRead] = []


# -------------------------------
#   FEAT-224: personal quests / GM assignments
# -------------------------------
QUEST_ASSIGN_MAX_CHARACTERS = 50
QUEST_ASSIGN_MESSAGE_MAX = 500
QUEST_ASSIGN_MODE_OFFER = "offer"
QUEST_ASSIGN_MODE_DIRECT = "direct"
QUEST_ASSIGNMENT_STATUSES = ("offered", "accepted", "declined", "revoked", "failed_to_assign")
QUEST_ASSIGN_SEARCH_MAX_IDS = 100


class QuestAssignRequest(BaseModel):
    """POST /locations/admin/quests/{quest_id}/assign. `message` '' / blanks -> None."""
    character_ids: conlist(conint(ge=1), min_items=1, max_items=QUEST_ASSIGN_MAX_CHARACTERS)
    mode: constr(regex=r"^(offer|direct)$") = QUEST_ASSIGN_MODE_OFFER
    ignore_requirements: bool = False
    message: Optional[constr(strip_whitespace=True, max_length=QUEST_ASSIGN_MESSAGE_MAX)] = None

    @validator("message")
    def _blank_message(cls, value):
        return value or None


class QuestAssignTarget(BaseModel):
    character_id: int
    name: Optional[str] = None


class QuestAssignResult(BaseModel):
    """One picked character: `status` offered | assigned | failed; `delivered_to` = the party leader when a party
    quest was redirected (None otherwise)."""
    character_id: int
    character_name: Optional[str] = None
    status: str
    reason: Optional[str] = None
    assignment_id: Optional[int] = None
    delivered_to: Optional[QuestAssignTarget] = None


class QuestAssignResponse(BaseModel):
    quest_id: int
    results: List[QuestAssignResult] = []


class QuestAssignmentUser(BaseModel):
    user_id: int
    username: Optional[str] = None


class QuestAssignmentRead(BaseModel):
    """Admin row (audit). `character_name` None = the character was deleted; `quest_id` None = the quest was
    deleted (`quest_title` = snapshot)."""
    id: int
    quest_id: Optional[int] = None
    quest_title: str
    character_id: int
    character_name: Optional[str] = None
    requested_character_id: Optional[int] = None
    requested_character_name: Optional[str] = None
    mode: str
    ignore_requirements: bool = False
    message: Optional[str] = None
    status: str
    fail_reason: Optional[str] = None
    assigned_by: QuestAssignmentUser
    revoked_by: Optional[QuestAssignmentUser] = None
    created_at: Optional[datetime] = None
    responded_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    character_quest_id: Optional[int] = None


class QuestAssignmentPage(BaseModel):
    items: List[QuestAssignmentRead] = []
    total: int
    page: int
    page_size: int


class AssignCharacterOption(BaseModel):
    id: int
    name: Optional[str] = None
    level: Optional[int] = None
    avatar: Optional[str] = None
    location_name: Optional[str] = None
    user_id: Optional[int] = None


class QuestOfferRead(BaseModel):
    """Player side: an open offer. Never the moderator's identity — only `signature` «Летописец»."""
    assignment_id: int
    offered_at: Optional[datetime] = None
    message: Optional[str] = None
    signature: str = GM_SIGNATURE
    ignore_requirements: bool = False
    available: bool = True
    unavailable_reason: Optional[str] = None
    quest_id: Optional[int] = None
    quest_title: str
    quest: Optional[dict] = None


class QuestOffersView(BaseModel):
    offers: List[QuestOfferRead] = []


class QuestOfferActionRequest(BaseModel):
    character_id: conint(ge=1)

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
    player_status: str = 'available'  # available, active, completed; FEAT-221: failed_final, cooldown
    # FEAT-218 R11: a daily quest done today — when it can be taken again (UTC); FEAT-221: end of the cooldown;
    # FEAT-227: a weekly quest done this week — next Monday 00:00 UTC
    available_again_at: Optional[datetime] = None
    min_reputation_tier: Optional[str] = None
    min_fame_tier: Optional[str] = None
    # FEAT-205: faction_id / min_faction_rank_id / faction_points_rewards are deliberately NOT exposed here
    # (they would leak secret factions' ids and points to every player); admins see them in QuestRead.
    # FEAT-197: «Нужна репутация: X» when the NPC or quest tier gate is not met (the quest cannot be taken)
    # FEAT-199: «Нужна слава: X» when the fame gate is not met (the reputation reason takes precedence)
    # FEAT-219: faction gate > NPC reputation gate > «Нужно: уровень 5; задание «X»; слава: Y»
    locked_reason: Optional[str] = None
    # FEAT-219 (documentation only — the route returns plain dicts)
    requirements: List[QuestRequirementRead] = []
    turn_in_mode: str = 'journal'
    turn_in_npc_id: Optional[int] = None
    turn_in_npc_name: Optional[str] = None
    reward_options: List[RewardOptionRead] = []
    has_stages: bool = False  # FEAT-220: `objectives` = the first stage only
    # FEAT-258: the first stage and the way ahead up to the first fork; None = stageless or hidden
    stage_path: Optional[QuestStagePathRead] = None
    # FEAT-221: time limit, retake rule, party flag, quest-level fail conditions («Провал, если: …»)
    time_limit_minutes: Optional[int] = None
    retry_cooldown_minutes: Optional[int] = None
    fail_is_final: bool = False
    is_party: bool = False
    fail_conditions: List[QuestFailConditionRead] = []
    is_world: bool = False  # FEAT-227: «Мировое событие» — the first who turns it in wins
    rotates: Optional[str] = None  # FEAT-230: 'daily' | 'weekly' — part of its source's rotating pool
    reward_shadow: int = 0  # FEAT-228: the quest-level shadow (endings' own values are not revealed)
    reward_titles: List[QuestRewardTitleRead] = []  # FEAT-233: the quest-level title (an ending's stays a surprise)
    # FEAT-229: «Вам выдадут: …» ([{item_id, item_name, item_image, quantity}]), whether they turn stolen after a
    # failure, and «При провале: −N репутации, тень +M»
    issued_items: List[dict] = []
    issued_become_stolen: bool = False
    fail_reputation_penalty: int = 0
    fail_shadow_penalty: int = 0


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

# FEAT-276: gathering skills have ranks 1..5 (inventory-service gathering_skill_ranks)
GATHER_SKILL_RANK_MIN = 1
GATHER_SKILL_RANK_MAX = 5


def _validate_required_skill_rank(v):
    if v is None:
        return v
    if v < GATHER_SKILL_RANK_MIN or v > GATHER_SKILL_RANK_MAX:
        raise ValueError(
            f"Ранг навыка сбора должен быть от {GATHER_SKILL_RANK_MIN} до {GATHER_SKILL_RANK_MAX}"
        )
    return v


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
    # FEAT-276: minimum gathering-skill rank for this node; None = no gate
    required_skill_rank: Optional[int] = None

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

    @validator('required_skill_rank')
    def _vskill_rank(cls, v):
        return _validate_required_skill_rank(v)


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
    # FEAT-276: null removes the gate
    required_skill_rank: Optional[int] = None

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

    @validator('required_skill_rank')
    def _vskill_rank(cls, v):
        return _validate_required_skill_rank(v)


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
    required_skill_rank: Optional[int] = None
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
    # FEAT-276: minimum gathering-skill rank; None = no gate
    required_skill_rank: Optional[int] = None
    active_sessions: List[ActiveGatherer] = []

    class Config:
        orm_mode = True


# Resolve forward reference: `LocationClientDetails` declares
# `gathering_nodes: List["GatheringNodeClient"]` before this class exists.
LocationClientDetails.update_forward_refs(GatheringNodeClient=GatheringNodeClient, QuestBoardClient=QuestBoardClient)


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


# -------------------------------
#   FEAT-227: world quests — admin «Мир» + the internal unique-mob sync
# -------------------------------
class WorldWinnerRead(BaseModel):
    character_id: int
    name: Optional[str] = None


class WorldEndingRead(BaseModel):
    stage_id: Optional[int] = None
    title: Optional[str] = None


class WorldQuestAdminRead(BaseModel):
    quest_id: int
    title: str
    status: str  # open | reserved | closed
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None
    winner: Optional[WorldWinnerRead] = None
    party_member_names: List[str] = []
    ending: Optional[WorldEndingRead] = None
    active_holders: int = 0


class WorldQuestAdminPage(BaseModel):
    items: List[WorldQuestAdminRead] = []
    total: int = 0


class WorldQuestResetResponse(BaseModel):
    ok: bool = True
    quest_id: int
    status: str


class WorldEventRead(BaseModel):
    id: int
    event_type: str
    created_at: Optional[datetime] = None
    quest_id: Optional[int] = None
    quest_title: Optional[str] = None
    mob_template_id: Optional[int] = None
    mob_name: Optional[str] = None
    character_name: Optional[str] = None
    participant_names: List[str] = []
    ending_title: Optional[str] = None
    closed_by: Optional[str] = None
    location_name: Optional[str] = None


class WorldEventPage(BaseModel):
    items: List[WorldEventRead] = []
    total: int = 0


class WorldChronicleItem(BaseModel):
    """FEAT-262: one public chronicle row (no staff-only fields)."""
    id: int
    event_type: str
    created_at: Optional[datetime] = None
    quest_title: Optional[str] = None
    mob_name: Optional[str] = None
    character_name: Optional[str] = None
    participant_names: List[str] = []
    ending_title: Optional[str] = None
    location_id: Optional[int] = None
    location_name: Optional[str] = None


class WorldChronicleResponse(BaseModel):
    items: List[WorldChronicleItem] = []


class UniqueMobSyncRequest(BaseModel):
    death_id: conint(ge=1)


class UniqueMobSyncResponse(BaseModel):
    ok: bool = True
    processed: bool = False


# -------------------------------
#   FEAT-231: «Квесты краёв» — region quest map, «Требует внимания», admin notes
# -------------------------------
class RegionQuestSourceRead(BaseModel):
    kind: str  # npc | board | item | place | personal
    id: Optional[int] = None
    name: Optional[str] = None
    location_id: Optional[int] = None
    location_name: Optional[str] = None


class RegionQuestEditorRef(BaseModel):
    kind: str
    id: Optional[int] = None
    name: Optional[str] = None
    location_id: Optional[int] = None


class RegionQuestWorldRead(BaseModel):
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None
    winner_character_id: Optional[int] = None
    winner_name: Optional[str] = None
    ending_title: Optional[str] = None


class RegionQuestPoolRead(BaseModel):
    rotation: str  # daily | weekly
    in_today: bool
    pinned: bool = False


class RegionQuestRow(BaseModel):
    quest_id: int
    title: str
    group: str  # world | one_time | routine | courier | inactive
    quest_type: str
    is_world: bool = False
    is_active: bool = True
    state: str  # open | closed | waiting | off | gone
    source: RegionQuestSourceRead
    region_id: Optional[int] = None
    anchor: Optional[str] = None  # source | turn_in | customer | objective
    holders: int = 0
    completed: int = 0
    failed: int = 0
    last_completed_at: Optional[datetime] = None
    avg_completion_minutes: Optional[float] = None
    fail_rate: Optional[float] = None
    world: Optional[RegionQuestWorldRead] = None
    pool: Optional[RegionQuestPoolRead] = None
    editor: Optional[RegionQuestEditorRef] = None
    admin_note: Optional[str] = None
    attention_count: int = 0


class RegionInfoRead(BaseModel):
    id: int
    name: str
    country_id: Optional[int] = None
    country_name: Optional[str] = None


class RegionQuestPage(BaseModel):
    region: Optional[RegionInfoRead] = None
    items: List[RegionQuestRow] = []
    counts: Dict[str, int] = {}


class RegionTreeRegion(BaseModel):
    id: int
    name: str
    quest_count: int = 0
    attention_new: int = 0


class RegionTreeCountry(BaseModel):
    id: int
    name: str
    regions: List[RegionTreeRegion] = []


class RegionTreeNoRegion(BaseModel):
    quest_count: int = 0
    attention_new: int = 0


class RegionTreeRead(BaseModel):
    countries: List[RegionTreeCountry] = []
    no_region: RegionTreeNoRegion = RegionTreeNoRegion()
    attention_new: int = 0
    attention_in_progress: int = 0


class AttentionItemRead(BaseModel):
    key: str
    rule: str
    severity: str  # red | orange | yellow
    message: str
    region_id: Optional[int] = None
    region_name: Optional[str] = None
    quest_id: Optional[int] = None
    quest_title: Optional[str] = None
    state: str  # new | in_progress | accepted
    note: Optional[str] = None
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None


class AttentionPage(BaseModel):
    items: List[AttentionItemRead] = []
    new: int = 0
    in_progress: int = 0
    accepted: int = 0


class AttentionCount(BaseModel):
    new: int = 0
    in_progress: int = 0


class AttentionAckWrite(BaseModel):
    key: constr(strip_whitespace=True, min_length=1, max_length=191)
    status: Literal["accepted", "in_progress", "open"]
    note: Optional[constr(max_length=2000)] = None
    region_id: Optional[conint(ge=1)] = None


class AttentionAckRead(BaseModel):
    key: str
    state: str
    note: Optional[str] = None
    updated_at: Optional[datetime] = None


class QuestAdminNoteWrite(BaseModel):
    note: constr(max_length=2000) = ""


class QuestAdminNoteRead(BaseModel):
    quest_id: int
    note: Optional[str] = None
    updated_at: Optional[datetime] = None


# --------------------------------------------------------------------------------------------------- FEAT-246 B8

class LastPostIdResponse(BaseModel):
    last_post_id: Optional[int] = None
    # FEAT-250: the newest movement-feed row of the location (additive; the page polls both)
    last_movement_id: Optional[int] = None


# --------------------------------------------------------------------------------------------------- FEAT-250

MOVEMENT_BATCH_MAX = 500
MOVEMENT_KIND_MAX = 16


class MovementBatchItem(BaseModel):
    character_id: int = Field(..., ge=1)
    from_location_id: Optional[int] = Field(None, ge=1)
    to_location_id: Optional[int] = Field(None, ge=1)
    # unknown values are stored as "appear"
    kind: Optional[str] = Field(None, max_length=MOVEMENT_KIND_MAX)
    # the arrival is already announced by a post (move-and-post) → no favourites arrival notice
    announced: bool = False


class MovementBatchRequest(BaseModel):
    moves: conlist(MovementBatchItem, min_items=1, max_items=MOVEMENT_BATCH_MAX)


class MovementBatchResponse(BaseModel):
    written: int


class MovementPart(BaseModel):
    type: Literal["character", "text", "location"]
    text: Optional[str] = None


class MovementItem(BaseModel):
    id: int
    character_id: int
    user_id: Optional[int] = None
    character_name: str
    character_avatar: Optional[str] = None
    direction: Literal["arrive", "leave"]
    kind: str
    other_location_id: Optional[int] = None
    other_location_name: Optional[str] = None
    created_at: datetime
    parts: List[MovementPart]


class MovementFeedResponse(BaseModel):
    items: List[MovementItem]


class NpcAiKeys(BaseModel):
    """FEAT-247: which provider keys are set (booleans only — the keys are never returned)."""
    anthropic: bool
    openrouter: bool


class NpcAiSettingsRead(BaseModel):
    enabled: bool
    monthly_limit_usd: Decimal
    model: str
    models: List[str]
    api_key_configured: bool            # the key of the SELECTED model
    keys: NpcAiKeys
    month: str
    spent_usd: Decimal
    calls: int
    fuse_tripped: bool
    # FEAT-247: editable style (effective values + defaults)
    style_text: str
    style_is_default: bool
    default_style_text: str
    reply_examples: str                 # '' = default (player-post fragments)
    examples_is_default: bool


# FEAT-247: limits of the admin-edited style texts (chars, after stripping)
NPC_AI_STYLE_TEXT_MAX = 6000
NPC_AI_REPLY_EXAMPLES_MAX = 12000


class NpcAiSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    monthly_limit_usd: Optional[condecimal(ge=0, le=1000, decimal_places=2)] = None
    model: Optional[str] = None
    style_text: Optional[constr(strip_whitespace=True, max_length=NPC_AI_STYLE_TEXT_MAX)] = None
    reply_examples: Optional[constr(strip_whitespace=True, max_length=NPC_AI_REPLY_EXAMPLES_MAX)] = None
    reset_style: bool = False
    reset_examples: bool = False


class NpcAiReplyLogItem(BaseModel):
    id: int
    created_at: Optional[datetime] = None
    npc_id: int
    npc_name: Optional[str] = None
    character_id: int
    character_name: Optional[str] = None
    purpose: str
    status: str
    reason: Optional[str] = None
    location_id: int                    # where both posts are (admin page links to the location)
    source_post_id: int
    source_excerpt: Optional[str] = None
    reply_post_id: Optional[int] = None
    reply_excerpt: Optional[str] = None
    cost_usd: Decimal
    model: Optional[str] = None
    retried: Optional[str] = None


class NpcAiRepliesPage(BaseModel):
    items: List[NpcAiReplyLogItem]
    total: int


class NpcAiMemoryRead(BaseModel):
    character_id: int
    character_name: Optional[str] = None
    note: str
    updated_at: Optional[datetime] = None
    updated_by_user_id: Optional[int] = None


class NpcAiMemoryUpdate(BaseModel):
    note: constr(strip_whitespace=True, min_length=1, max_length=1500)


# -------------------------------------------------------------------------------------------------------------
# FEAT-249: quest leads («Зацепки») and the NPC markers «!» / «?»
# -------------------------------------------------------------------------------------------------------------
QUEST_LEAD_VIEWS = ("active", "archive", "hidden")


class NpcMarker(BaseModel):
    npc_id: int
    offer: bool = False                                  # «!»: a known quest takeable now
    turn_in: Optional[Literal["ready", "pending"]] = None  # «?»: a quest of the character is handed in here


class NpcMarkersResponse(BaseModel):
    location_id: int
    markers: List[NpcMarker] = []


class QuestLeadEntry(BaseModel):
    """One record of the notebook. Never the quest title (only `quest_id`, the row key of pin / hide)."""
    quest_id: int
    kind: Literal["npc", "board", "place"]
    npc_id: Optional[int] = None
    npc_name: Optional[str] = None
    npc_avatar: Optional[str] = None
    source: str
    knowledge: Literal["heard", "knows"]
    status: Literal["ready", "early", "taken", "done", "failed", "missed"]
    # source 7 only: 'where' = the giver is known (filed there), 'unknown' = «где взять — не знаю» (the title is in
    # `text`, the giver is not revealed)
    hint: Optional[Literal["where", "unknown"]] = None
    text: str
    status_note: Optional[str] = None
    pinned: bool = False
    hidden: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    unread: bool = False                                                       # changed since the last read
    change_kind: Optional[Literal["new", "knows", "where", "ready", "missed"]] = None  # unread only
    change_note: Optional[str] = None                                          # «узнала, где взять» …
    # stage 3: the quest's «намёк» (never the title; hidden while the letter is sealed) and the letter of this
    # quest, if one was sent: {sealed, seal_name} (its text: GET …/quest-leads/{quest_id}/letter, once opened)
    gist: Optional[str] = None
    letter: Optional["QuestLeadLetterInfo"] = None


class QuestLeadLetterInfo(BaseModel):
    sealed: bool
    seal_name: str


class QuestLeadLocation(BaseModel):
    location_id: Optional[int] = None
    location_name: Optional[str] = None
    unread: int = 0
    entries: List[QuestLeadEntry] = []


class QuestLeadRegion(BaseModel):
    region_id: Optional[int] = None
    region_name: str
    unread: int = 0
    locations: List[QuestLeadLocation] = []


class QuestLeadCounts(BaseModel):
    active: int = 0
    archive: int = 0
    hidden: int = 0
    unread: int = 0   # unread records outside «Скрытые»


class QuestLeadsResponse(BaseModel):
    character_id: int
    view: Literal["active", "archive", "hidden"]
    counts: QuestLeadCounts
    regions: List[QuestLeadRegion] = []


class QuestLeadUpdate(BaseModel):
    """PATCH /locations/quest-leads/{quest_id}: at least one of `pinned` / `hidden` (else 422 «Нечего менять»)."""
    character_id: int
    pinned: Optional[bool] = None
    hidden: Optional[bool] = None


class QuestLeadUpdateResponse(BaseModel):
    quest_id: int
    pinned: bool
    hidden: bool


class QuestLeadReadRequest(BaseModel):
    """POST /locations/quest-leads/read."""
    character_id: int


class QuestLeadReadResponse(BaseModel):
    character_id: int
    seen_at: datetime
    unread: int = 0


class QuestLeadUnreadResponse(BaseModel):
    character_id: int
    unread: int = 0


class AdminQuestLeadEntry(QuestLeadEntry):
    quest_title: Optional[str] = None


class AdminQuestLeadLocation(QuestLeadLocation):
    entries: List[AdminQuestLeadEntry] = []


class AdminQuestLeadRegion(QuestLeadRegion):
    locations: List[AdminQuestLeadLocation] = []


class AdminQuestLeadViews(BaseModel):
    active: List[AdminQuestLeadRegion] = []
    archive: List[AdminQuestLeadRegion] = []
    hidden: List[AdminQuestLeadRegion] = []


class AdminQuestLeadsResponse(BaseModel):
    character_id: int
    counts: QuestLeadCounts
    views: AdminQuestLeadViews


# ============================================================
# FEAT-252: «Судьбы жителей» — admin queue
# ============================================================

class NpcFateRejectRequest(BaseModel):
    note: Optional[constr(max_length=500)] = None


class NpcAiPinnedFactRead(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str] = None
    npc_id: int
    fact: str
    source: str                       # 'quest' | 'admin' | 'choice'
    quest_id: Optional[int] = None
    quest_title: Optional[str] = None
    created_by_user_id: Optional[int] = None
    created_at: Optional[datetime] = None
    # FEAT-261: a row about another resident = an acquaintance (given to the AI always, to every player)
    counterpart_is_npc: bool = False
    mutual: bool = False                       # the other resident has a line about this one too
    counterpart_dead: bool = False             # an NPC counterpart who is dead («умер(ла)» badge)
    counterpart_location: Optional[str] = None


class NpcAiPinnedFactCreate(BaseModel):
    npc_id: conint(ge=1)
    character_id: conint(ge=1)               # a player character, or (FEAT-261) another resident
    fact: constr(strip_whitespace=True, min_length=1, max_length=NPC_PINNED_FACT_MAX)
    # FEAT-261: «взаимно» — the other resident gets his own line about this one (NPC counterparts only)
    mutual: bool = False
    mutual_fact: Optional[constr(strip_whitespace=True, max_length=NPC_PINNED_FACT_MAX)] = None


# ============================================================
# FEAT-261: what AI residents know — knowledge cards by layer, crafts / organisations, acquaintances
# ============================================================

NPC_KNOWLEDGE_LAYER_WORLD = "world"
NPC_KNOWLEDGE_LAYER_COUNTRY = "country"
NPC_KNOWLEDGE_LAYER_REGION = "region"
NPC_KNOWLEDGE_LAYER_CRAFT = "craft"
NPC_KNOWLEDGE_LAYER_ORGANIZATION = "organization"
NPC_KNOWLEDGE_LAYERS = (NPC_KNOWLEDGE_LAYER_WORLD, NPC_KNOWLEDGE_LAYER_COUNTRY, NPC_KNOWLEDGE_LAYER_REGION,
                        NPC_KNOWLEDGE_LAYER_CRAFT, NPC_KNOWLEDGE_LAYER_ORGANIZATION)
NPC_KNOWLEDGE_TOPIC_KINDS = (NPC_KNOWLEDGE_LAYER_CRAFT, NPC_KNOWLEDGE_LAYER_ORGANIZATION)
NPC_KNOWLEDGE_CARD_MAX = 800        # chars of one card's text (validated on save)
NPC_KNOWLEDGE_NPC_MAX = 4000        # chars of card text one NPC gets (a card that does not fit is skipped whole)
NPC_KNOWLEDGE_TITLE_MAX = 100
NPC_KNOWLEDGE_TOPIC_NAME_MAX = 100
NPC_ORGANIZATIONS_MAX = 3
NPC_ACQ_MAX = 8                     # acquaintances in one reply
NPC_ACQ_LINES_MAX = 2               # the newest lines about one acquaintance
NPC_ACQ_TOTAL_MAX = 3000            # chars of the whole <знакомые> block (whole entries skipped)
NPC_KNOWLEDGE_BULK_MAX = 500        # items of one bulk upload (topics + cards + npc_tags)
NPC_KNOWLEDGE_PAGE_SIZE = 50
NPC_KNOWLEDGE_CHARS_PER_TOKEN = 3   # Russian text, rough estimate for the preview


class NpcKnowledgeTopicCreate(BaseModel):
    kind: Literal["craft", "organization"]
    name: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TOPIC_NAME_MAX)
    sort_order: int = 0


class NpcKnowledgeTopicUpdate(BaseModel):
    """The kind is fixed (tags and cards depend on it)."""
    name: Optional[constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TOPIC_NAME_MAX)] = None
    sort_order: Optional[int] = None


class NpcKnowledgeTopicRead(BaseModel):
    id: int
    kind: str
    name: str
    sort_order: int = 0
    npc_count: int = 0
    card_count: int = 0
    created_at: Optional[datetime] = None


class NpcKnowledgeCardCreate(BaseModel):
    layer: Literal["world", "country", "region", "craft", "organization"]
    target_id: conint(ge=0) = 0
    title: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TITLE_MAX)
    text: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_CARD_MAX)
    source_note: Optional[constr(max_length=5000)] = None
    sort_order: int = 0


class NpcKnowledgeCardUpdate(BaseModel):
    """Only the given fields change; a new text / layer / target sends the card back to draft."""
    layer: Optional[Literal["world", "country", "region", "craft", "organization"]] = None
    target_id: Optional[conint(ge=0)] = None
    title: Optional[constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TITLE_MAX)] = None
    text: Optional[constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_CARD_MAX)] = None
    source_note: Optional[constr(max_length=5000)] = None
    sort_order: Optional[int] = None


class NpcKnowledgeCardApprove(BaseModel):
    approved: bool


class NpcKnowledgeCardRead(BaseModel):
    id: int
    layer: str
    target_id: int
    target_name: Optional[str] = None
    target_missing: bool = False
    title: str
    text: str
    chars: int
    source_note: Optional[str] = None
    approved: bool
    approved_by_user_id: Optional[int] = None
    approved_at: Optional[datetime] = None
    sort_order: int = 0
    updated_by_user_id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class NpcKnowledgeCardList(BaseModel):
    items: List[NpcKnowledgeCardRead]
    total: int
    page: int
    page_size: int


class NpcKnowledgeTagsUpdate(BaseModel):
    craft_topic_id: Optional[conint(ge=1)] = None
    organization_topic_ids: conlist(conint(ge=1), max_items=NPC_ORGANIZATIONS_MAX) = []


class NpcKnowledgeTagsRead(BaseModel):
    npc_id: int
    craft_topic_id: Optional[int] = None
    craft_name: Optional[str] = None
    organization_topic_ids: List[int] = []
    organization_names: List[str] = []


class NpcKnowledgePreviewCard(BaseModel):
    id: int
    layer: str
    title: str
    chars: int
    approved: bool
    included: bool
    reason: Optional[str] = None


class NpcKnowledgePreviewAcquaintance(BaseModel):
    counterpart_id: int
    name: str
    lines: List[str]
    dead: bool = False
    nearby: bool = False
    included: bool
    reason: Optional[str] = None


class NpcKnowledgeSecretQuest(BaseModel):
    id: int
    title: str


class NpcKnowledgePreview(BaseModel):
    npc_id: int
    header: Optional[str] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None
    craft_name: Optional[str] = None
    organization_names: List[str] = []
    cards: List[NpcKnowledgePreviewCard] = []
    acquaintances: List[NpcKnowledgePreviewAcquaintance] = []
    wip_region: bool = False
    hidden_country: bool = False
    notes: List[str] = []
    secret_quests: List[NpcKnowledgeSecretQuest] = []
    knowledge_chars: int = 0
    acquaintance_chars: int = 0
    budget: int = NPC_KNOWLEDGE_NPC_MAX
    acquaintance_budget: int = NPC_ACQ_TOTAL_MAX
    est_tokens: int = 0
    text: str = ""                              # exactly what is appended to the resident's prompt


class NpcKnowledgeBulkTopic(BaseModel):
    kind: Literal["craft", "organization"]
    name: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TOPIC_NAME_MAX)
    sort_order: Optional[int] = None


class NpcKnowledgeBulkCard(BaseModel):
    """The target by id or by its exact name (a country / region / topic of the card's layer); world: neither."""
    layer: Literal["world", "country", "region", "craft", "organization"]
    target_id: Optional[conint(ge=0)] = None
    target_name: Optional[constr(strip_whitespace=True, max_length=255)] = None
    title: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_TITLE_MAX)
    text: constr(strip_whitespace=True, min_length=1, max_length=NPC_KNOWLEDGE_CARD_MAX)
    source_note: Optional[constr(max_length=5000)] = None
    sort_order: Optional[int] = None


class NpcKnowledgeBulkNpcTags(BaseModel):
    """Sets the NPC's tags completely (like PUT): the craft by id or name, the organisations by ids or names."""
    npc_id: conint(ge=1)
    craft_topic_id: Optional[conint(ge=1)] = None
    craft_name: Optional[constr(strip_whitespace=True, max_length=NPC_KNOWLEDGE_TOPIC_NAME_MAX)] = None
    organization_topic_ids: List[conint(ge=1)] = []
    organization_names: List[constr(strip_whitespace=True, max_length=NPC_KNOWLEDGE_TOPIC_NAME_MAX)] = []


class NpcKnowledgeBulkRequest(BaseModel):
    dry_run: bool = True
    topics: List[NpcKnowledgeBulkTopic] = []
    cards: List[NpcKnowledgeBulkCard] = []
    npc_tags: List[NpcKnowledgeBulkNpcTags] = []

    @root_validator(skip_on_failure=True)
    def _size(cls, values):
        total = len(values.get("topics") or []) + len(values.get("cards") or []) + len(values.get("npc_tags") or [])
        if total > NPC_KNOWLEDGE_BULK_MAX:
            raise ValueError(f"Не больше {NPC_KNOWLEDGE_BULK_MAX} записей за одну загрузку")
        return values


class NpcKnowledgeBulkError(BaseModel):
    section: str                               # 'topics' | 'cards' | 'npc_tags'
    index: int
    message: str


class NpcKnowledgeBulkResult(BaseModel):
    dry_run: bool
    written: bool
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    errors: List[NpcKnowledgeBulkError] = []


# ------------------------------------------------------------------------------------------------ FEAT-249 stage 3
class QuestLetterSummary(BaseModel):
    """One letter of the character (the «Вскрыть письмо» picker): the seal, sealed / opened — never the text."""
    quest_id: int
    seal_name: str
    sealed: bool
    sent_at: Optional[datetime] = None
    opened_at: Optional[datetime] = None


class QuestLettersResponse(BaseModel):
    character_id: int
    letters: List[QuestLetterSummary] = []


class QuestLetterView(BaseModel):
    """`GET /locations/quest-leads/{quest_id}/letter`: `text` is null while the letter is sealed."""
    quest_id: int
    seal_name: str
    sender_avatar: Optional[str] = None
    sealed: bool
    sent_at: Optional[datetime] = None
    opened_at: Optional[datetime] = None
    text: Optional[str] = None


class QuestLeadContentItem(BaseModel):
    """Bulk content (`PUT /locations/admin/quests/lead-content`): absent = unchanged, as in the quest PUT."""
    quest_id: conint(ge=1)
    lead_hint: Optional[constr(max_length=LEAD_HINT_MAX)] = None
    lead_letter: Optional[constr(max_length=LEAD_LETTER_MAX)] = None
    lead_letter_trigger: Optional[LeadLetterTrigger] = None
    after_lead_quest_ids: Optional[conlist(conint(ge=1), max_items=AFTER_LEADS_MAX)] = None

    _lead_text = validator("lead_hint", "lead_letter", allow_reuse=True)(_strip_lead_text)


LEAD_CONTENT_BULK_MAX = 200


class QuestLeadContentBulk(BaseModel):
    items: conlist(QuestLeadContentItem, min_items=1, max_items=LEAD_CONTENT_BULK_MAX)

    @validator("items")
    def _unique_quests(cls, items):
        ids = [int(i.quest_id) for i in items]
        if len(set(ids)) != len(ids):
            raise ValueError("Задание указано в списке дважды")
        return items


class QuestLeadContentBulkResponse(BaseModel):
    updated: int
    quest_ids: List[int] = []


QuestLeadEntry.update_forward_refs()
