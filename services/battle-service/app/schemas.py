from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class BattleCreated(BaseModel):
    battle_id: int
    participants: List[int]
    next_actor: int
    deadline_at: datetime

class PlayerIn(BaseModel):
    character_id: int
    team: int | None = None


class DungeonBattleCreate(BaseModel):
    """FEAT-175: internal create used by dungeon-service only."""
    dungeon_session_id: int
    players: List[PlayerIn]


class DialogueBattleCreate(BaseModel):
    """FEAT-218 R14: internal create used by locations-service only — the NPC
    dialogue action `start_battle`. The dialogue gate replaces the combat post."""
    character_id: int
    mob_character_id: int
    location_id: int


class GuardBattleCreate(BaseModel):
    """FEAT-198: internal create used by character-service only (law encounter fight)."""
    law_encounter_id: int
    character_id: int
    guard_npc_id: int


class CaravanRaidBattleCreate(BaseModel):
    """FEAT-211: internal create used by character-service only (caravan raid).
    Team 0 = the raider (or their co-located squad), team 1 = the guards."""
    caravan_raid_id: int
    caravan_id: int
    leader_character_id: int
    group: bool = False
    guard_character_ids: List[int] = Field(..., min_items=1, max_items=5)
    location_id: int
    # FEAT-212: hired player escorts riding inside the caravan (team 1 with the guards).
    # Unavailable ones are silently skipped; the response lists the ones actually placed.
    escort_character_ids: List[int] = Field(default_factory=list, max_items=4)


class CaravanRaidBattleCreated(BattleCreated):
    """FEAT-211: B1 response — BattleCreated + the attackers actually pulled in.
    FEAT-212: + the escorts actually placed on the caravan team."""
    attacker_character_ids: List[int]
    escort_character_ids: List[int] = Field(default_factory=list)


class CustomsFightCreate(BaseModel):
    """FEAT-216 B1: internal create used by character-service only (customs / patrol fight on a
    contraband caravan). Exactly one enforcer mode: `leader_character_id` (a customs officer,
    optionally with his free squad when `group`) OR a non-empty `enforcer_npc_ids` (law guards).
    Team 0 = the enforcers, team 1 = the caravan mobs (`guard_character_ids`, may be empty for a
    patrol) + the hired player escorts that are actually available."""
    caravan_raid_id: int
    caravan_id: int
    location_id: int
    leader_character_id: Optional[int] = None
    group: bool = False
    enforcer_npc_ids: List[int] = Field(default_factory=list, max_items=5)
    guard_character_ids: List[int] = Field(default_factory=list, max_items=5)
    escort_character_ids: List[int] = Field(default_factory=list, max_items=4)


class SeaRaidBattleCreate(BaseModel):
    """FEAT-214: internal create used by character-service only (sea monsters on a ship deck).
    Team 0 = the deck players (unavailable ones are silently skipped), team 1 = the monsters."""
    sea_raid_id: int
    location_id: int
    player_character_ids: List[int] = Field(..., min_items=1, max_items=5)
    mob_character_ids: List[int] = Field(..., min_items=1, max_items=5)


class SeaRaidBattleCreated(BattleCreated):
    """FEAT-214: BattleCreated + the deck players actually placed on team 0."""
    player_character_ids: List[int]


class SeaBoardingBattleCreate(BaseModel):
    """FEAT-217: internal create used by character-service only (one battle group of a boarding).
    Team 0 = the boarding party standing on the pirate deck (`attacker_location_id`), team 1 =
    the players on the victim deck (`location_id`, also the battle's location) + guard mobs
    spawned there. Unavailable players are silently skipped."""
    sea_boarding_group_id: int = Field(..., ge=1)
    location_id: int
    attacker_location_id: int
    attacker_character_ids: List[int] = Field(..., min_items=1, max_items=5)
    defender_character_ids: List[int] = Field(default_factory=list, max_items=5)
    guard_mob_ids: List[int] = Field(default_factory=list, max_items=5)


class SeaBoardingBattleCreated(BattleCreated):
    """FEAT-217: BattleCreated + the players actually placed on each side."""
    attacker_character_ids: List[int]
    defender_character_ids: List[int]


class BattleCreate(BaseModel):
    players: List[PlayerIn]
    battle_type: Optional[str] = None


class SkillSelection(BaseModel):
    attack_skill_id: int | None = None
    defense_skill_id: int | None = None
    support_skill_id: int | None = None
    item_id: Optional[int] = Field(
        default=None,
        description="ID предмета из fast-слота; None, если предмет не используется",
    )


class ActionRequest(BaseModel):
    participant_id: int
    skills: SkillSelection
    # Whom the offensive part of this action hits. Must be an alive enemy
    # participant. Optional for backward compat / NPCs: when omitted the server
    # auto-targets the first alive enemy.
    target_id: int | None = None
    # Whom support/defense/attack "ally" effects (buffs/heals) apply to — a living
    # teammate (self allowed). Optional; falls back to self (FEAT-143).
    ally_target_id: int | None = None


class PartyMobAttack(BaseModel):
    """Leader-initiated group fight against a mob (FEAT-144 Ф3). Team 0 = the
    leader's co-located squadmates, team 1 = the mob."""
    leader_character_id: int
    mob_character_id: int


class MobAttack(BaseModel):
    """Solo attack on a location mob (FEAT-145), gated by a combat post."""
    character_id: int
    mob_character_id: int


class PackAttack(BaseModel):
    """Solo attack on a whole mob pack (FEAT-147). Team 0 = the player,
    team 1 = all living pack members (truncated to the team cap)."""
    character_id: int
    active_pack_id: int


class PartyPackAttack(BaseModel):
    """Group fight against a whole mob pack (FEAT-147). Team 0 = the leader's
    co-located squadmates, team 1 = all living pack members."""
    leader_character_id: int
    active_pack_id: int


class BattleRewardItem(BaseModel):
    item_id: int
    item_name: Optional[str] = None
    quantity: int


class BattleRewards(BaseModel):
    xp: int = 0
    gold: int = 0
    items: list[BattleRewardItem] = []


class ActionResponse(BaseModel):
    ok: bool
    turn_number: int
    next_actor: int
    deadline_at: datetime
    events: list[dict]
    battle_finished: Optional[bool] = None
    winner_team: Optional[int] = None
    rewards: Optional[BattleRewards] = None

class BattleLog(BaseModel):
    battle_id: int
    turn_number: int
    events: list[dict]
    timestamp: datetime

class LogResponse(BaseModel):                # ← новый
    logs: list[BattleLog]


# --- PvP Invitation schemas ---

class PvpInviteRequest(BaseModel):
    initiator_character_id: int
    target_character_id: int
    battle_type: str  # "pvp_training" or "pvp_death"


class PvpInviteResponse(BaseModel):
    invitation_id: int
    initiator_character_id: int
    target_character_id: int
    battle_type: str
    status: str
    expires_at: datetime


class PvpRespondRequest(BaseModel):
    action: str  # "accept" or "decline"


class PvpRespondAcceptResponse(BaseModel):
    invitation_id: int
    status: str
    battle_id: Optional[int] = None
    battle_url: Optional[str] = None


class IncomingInvitation(BaseModel):
    invitation_id: int
    initiator_character_id: int
    initiator_name: str
    initiator_avatar: Optional[str] = None
    initiator_level: int
    battle_type: str
    created_at: datetime
    expires_at: datetime


class OutgoingInvitation(BaseModel):
    invitation_id: int
    target_character_id: int
    target_name: str
    battle_type: str
    status: str
    created_at: datetime


class PendingInvitationsResponse(BaseModel):
    incoming: List[IncomingInvitation]
    outgoing: List[OutgoingInvitation]


class CancelInvitationResponse(BaseModel):
    invitation_id: int
    status: str


# --- In-battle check ---

class InBattleResponse(BaseModel):
    in_battle: bool
    battle_id: Optional[int] = None


# --- PvP Attack schemas ---

class PvpAttackRequest(BaseModel):
    attacker_character_id: int
    victim_character_id: int


class NpcAttackRequest(BaseModel):
    """FEAT-237 stage 3: attack a non-mob NPC on the location, gated by an `npc_attack` post."""
    character_id: int
    npc_id: int


# --- Battle History schemas ---

class BattleHistoryItem(BaseModel):
    battle_id: int
    opponent_names: List[str]
    opponent_character_ids: List[int]
    battle_type: str
    result: str
    finished_at: datetime

    class Config:
        orm_mode = True


class BattleStats(BaseModel):
    total: int
    wins: int
    losses: int
    winrate: float


class BattleHistoryResponse(BaseModel):
    history: List[BattleHistoryItem]
    stats: BattleStats
    page: int
    per_page: int
    total_count: int
    total_pages: int


# --- Admin Battle Monitor schemas ---

class AdminBattleParticipant(BaseModel):
    participant_id: int
    character_id: int
    character_name: str
    level: int
    team: int
    is_npc: bool


class AdminBattleListItem(BaseModel):
    id: int
    status: str
    battle_type: str
    created_at: datetime
    updated_at: datetime
    participants: List[AdminBattleParticipant]


class AdminBattleListResponse(BaseModel):
    battles: List[AdminBattleListItem]
    total: int
    page: int
    per_page: int


class AdminBattleStateResponse(BaseModel):
    battle: dict
    snapshot: Optional[list] = None
    runtime: Optional[dict] = None
    has_redis_state: bool


class AdminForceFinishResponse(BaseModel):
    ok: bool
    battle_id: int
    message: str


# --- Admin freeze / unfreeze schemas (FEAT-163) ---

class AdminFreezeRequest(BaseModel):
    # Typed by the admin and shown to the players verbatim; optional, an empty
    # value falls back to the default reason in main.py.
    reason: Optional[str] = Field(None, max_length=255)


class AdminFreezeResponse(BaseModel):
    ok: bool
    battle_id: int
    is_paused: bool
    reason: Optional[str] = None
    message: str


# --- Location Battles schemas ---

class LocationBattleParticipant(BaseModel):
    participant_id: int
    character_id: int
    character_name: str
    level: int
    team: int
    is_npc: bool


class LocationBattleItem(BaseModel):
    id: int
    status: str
    battle_type: str
    is_paused: bool
    created_at: datetime
    participants: List[LocationBattleParticipant]


class LocationBattlesResponse(BaseModel):
    battles: List[LocationBattleItem]


# --- Spectate schemas ---

class SpectateStateResponse(BaseModel):
    snapshot: Optional[list] = None
    runtime: Optional[dict] = None


# --- Battle runtime participant (FEAT-163 T8) ---

class BattleRuntimeParticipant(BaseModel):
    """Shape of one entry in ``runtime.participants`` (see main._build_runtime).

    The runtime payload itself is still returned as a plain ``dict`` by
    ``GET /battles/{id}/state``, ``/state/internal`` and the WS ``battle_state``
    message, so this model documents and validates the contract rather than
    replacing it. ``dropped_out`` is the additive field from FEAT-163 §3.8: it
    defaults to ``False``, so pre-deploy battles and the current frontend keep
    working unchanged.
    """
    hp: float
    mana: float = 0
    energy: float = 0
    stamina: float = 0
    team: int
    character_id: int
    cooldowns: dict = {}
    fast_slots: list = []
    max_hp: float = 0
    max_mana: float = 0
    max_energy: float = 0
    max_stamina: float = 0
    dropped_out: bool = False
    # FEAT-168 §3.5: яд, нанесённый на оружие участника
    # ({item_id, name, bonus_damage, turns_left, effects}) — или None.
    # Поле additive и необязательное: у боёв, начатых до FEAT-168, его в
    # состоянии нет, и клиент получает None.
    weapon_coating: Optional[dict] = None

    class Config:
        orm_mode = True


# --- Battle preview schemas (FEAT-151, profile Battles tab) ---

class BattlePreviewTurnEntry(BaseModel):
    participant_id: str
    name: str
    is_current: bool = False


class BattlePreviewParticipant(BaseModel):
    participant_id: str
    character_id: Optional[int] = None
    name: str
    avatar: Optional[str] = None
    team: str
    is_ally: bool
    is_alive: bool
    hp: int
    max_hp: int
    mana: int
    max_mana: int
    # FEAT-190: current passive shield pool (passives.shield_total), 0 = none
    shield: int = 0


class BattlePreviewOut(BaseModel):
    battle_id: int
    battle_type: Optional[str] = None
    turn_number: int
    location_id: Optional[int] = None
    location_name: Optional[str] = None
    turn_order: List[BattlePreviewTurnEntry] = []
    participants: List[BattlePreviewParticipant] = []


# --- Join Request schemas ---

class JoinRequestCreate(BaseModel):
    character_id: int
    team: int


class JoinRequestResponse(BaseModel):
    id: int
    battle_id: int
    character_id: int
    team: int
    status: str
    created_at: datetime


class JoinRequestListItem(BaseModel):
    id: int
    character_id: int
    character_name: str
    character_level: int
    character_avatar: Optional[str] = None
    team: int
    status: str
    created_at: datetime


class JoinRequestListResponse(BaseModel):
    requests: List[JoinRequestListItem]


# --- Admin Join Request schemas ---

class AdminJoinRequestItem(BaseModel):
    id: int
    battle_id: int
    character_id: int
    character_name: str
    character_level: int
    team: int
    status: str
    created_at: datetime
    battle_type: str
    battle_participants_count: int


class AdminJoinRequestListResponse(BaseModel):
    requests: List[AdminJoinRequestItem]
    total: int
    page: int
    per_page: int


class AdminJoinRequestActionResponse(BaseModel):
    ok: bool
    request_id: int
    message: str


# --- Party (pre-battle lobby) schemas ---

class PartyCreateRequest(BaseModel):
    leader_character_id: int
    battle_type: str  # "pvp_training" | "pvp_death"


class PartyInviteRequest(BaseModel):
    character_id: int     # whom to invite
    team: int             # which team they join


class PartyRespondRequest(BaseModel):
    character_id: int     # the responding character (must be the invitee)
    action: str           # "accept" | "decline"


class PartyMemberOut(BaseModel):
    character_id: int
    character_name: str
    character_level: int
    character_avatar: Optional[str] = None
    team: int
    status: str
    is_leader: bool


class PartyStateResponse(BaseModel):
    id: int
    leader_character_id: int
    location_id: int
    battle_type: str
    status: str
    battle_id: Optional[int] = None
    expires_at: datetime
    members: List[PartyMemberOut]


class IncomingPartyInvite(BaseModel):
    party_id: int
    leader_character_id: int
    leader_name: str
    battle_type: str
    team: int
    member_count: int
    created_at: datetime
    expires_at: datetime


class IncomingPartyInvitesResponse(BaseModel):
    invites: List[IncomingPartyInvite]


class PartyStartResponse(BaseModel):
    ok: bool
    battle_id: int
    battle_url: str


class PartyActionResponse(BaseModel):
    ok: bool
    party_id: int
    message: str