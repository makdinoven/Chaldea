# battle-service/app/models.py
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    Column, Integer, BigInteger, Boolean, DateTime, ForeignKey,
    Enum as SQLEnum, String, JSON, UniqueConstraint,
)
from sqlalchemy.orm import relationship, Mapped, mapped_column
from database import Base


class BattleStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    finished = "finished"
    forfeit = "forfeit"


class BattleType(str, Enum):
    pve = "pve"
    pvp_training = "pvp_training"
    pvp_death = "pvp_death"
    pvp_attack = "pvp_attack"


class BattleResult(str, Enum):
    victory = "victory"
    defeat = "defeat"


class PvpInvitationStatus(str, Enum):
    pending = "pending"
    accepted = "accepted"
    declined = "declined"
    expired = "expired"
    cancelled = "cancelled"


class Battle(Base):
    __tablename__ = "battles"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    status: Mapped[BattleStatus] = mapped_column(
        SQLEnum(BattleStatus), default=BattleStatus.in_progress
    )
    battle_type: Mapped[BattleType] = mapped_column(
        SQLEnum(BattleType), default=BattleType.pve
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow
    )
    location_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    is_paused: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    # FEAT-163: why the battle is paused, shown to players verbatim.
    pause_reason: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    # FEAT-163: an admin freeze outranks the join-request pause and must not be
    # lifted by resume_battle_if_ready.
    paused_by_admin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )
    # FEAT-175: set for battles created by dungeon-service; battle-service then
    # reports the outcome back (POST /dungeons/internal/battle-callback).
    dungeon_session_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    # FEAT-198: set for guard battles (character-service law encounter id);
    # the outcome is reported to POST /characters/internal/law/battle-result.
    law_encounter_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # FEAT-211: set for caravan raid battles (character-service raid id);
    # the outcome is reported to POST /characters/internal/caravans/raid-result.
    caravan_raid_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # FEAT-214: set for sea raid battles (character-service `sea_raids` id);
    # the outcome is reported to POST /characters/internal/sea/raid-result.
    sea_raid_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # FEAT-217: set for boarding battles (character-service `sea_boarding_groups` id);
    # the outcome is reported to POST /characters/internal/sea/boarding-result.
    sea_boarding_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )

    participants = relationship(
        "BattleParticipant",
        back_populates="battle",
        cascade="all, delete-orphan",
    )
    turns = relationship(
        "BattleTurn",
        back_populates="battle",
        cascade="all, delete-orphan",
    )


class BattleParticipant(Base):
    """
    Один персонаж-участник в бою. team — любое целое (0 или 1 для 1×1,
    0,1,2… для FFA).
    """
    __tablename__ = "battle_participants"

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(
        ForeignKey("battles.id"), index=True
    )
    character_id: Mapped[int] = mapped_column(index=True)
    team: Mapped[int] = mapped_column(Integer, default=0)
    # FEAT-163: set when the participant is dropped from the battle (turn
    # timeout or admin force-finish). Releases the in-battle lock while a team
    # battle keeps running without them.
    dropped_out_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    # FEAT-164: when this participant entered the battle (naive UTC). Start of
    # the "busy" interval for passive regen; NULL for historical rows
    # (character-attributes-service falls back to battles.created_at).
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, default=datetime.utcnow
    )

    battle = relationship("Battle", back_populates="participants")


class BattleTurn(Base):
    """
    Действие одного участника за ход.
    В 1×1 turn_number идёт 0,1,2…; actor_id — FK на battle_participants.id
    """
    __tablename__ = "battle_turns"

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(
        ForeignKey("battles.id"), index=True
    )
    actor_participant_id: Mapped[int] = mapped_column(
        ForeignKey("battle_participants.id"), index=True
    )

    turn_number: Mapped[int] = mapped_column(Integer)

    # FEAT-125: ranks removed. DB column names kept as `*_rank_id` to avoid a
    # migration on the local battle log table; Python attribute names now
    # reflect that the stored values are skill ids.
    attack_skill_id: Mapped[int | None] = mapped_column(
        "attack_rank_id", Integer, nullable=True
    )
    defense_skill_id: Mapped[int | None] = mapped_column(
        "defense_rank_id", Integer, nullable=True
    )
    support_skill_id: Mapped[int | None] = mapped_column(
        "support_rank_id", Integer, nullable=True
    )
    item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    submitted_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow
    )
    deadline_at: Mapped[datetime] = mapped_column(DateTime)

    battle = relationship("Battle", back_populates="turns")


class PvpInvitation(Base):
    __tablename__ = "pvp_invitations"

    id: Mapped[int] = mapped_column(primary_key=True)
    initiator_character_id: Mapped[int] = mapped_column(Integer, index=True)
    target_character_id: Mapped[int] = mapped_column(Integer, index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    battle_type: Mapped[BattleType] = mapped_column(
        SQLEnum('pvp_training', 'pvp_death', name='pvp_invitation_battle_type')
    )
    status: Mapped[PvpInvitationStatus] = mapped_column(
        SQLEnum(PvpInvitationStatus), default=PvpInvitationStatus.pending
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class BattleHistory(Base):
    __tablename__ = "battle_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(Integer, index=True)
    character_id: Mapped[int] = mapped_column(Integer, index=True)
    character_name: Mapped[str] = mapped_column(String(100))
    opponent_names = Column(JSON, nullable=False)
    opponent_character_ids = Column(JSON, nullable=False)
    battle_type: Mapped[BattleType] = mapped_column(
        SQLEnum(BattleType), nullable=False
    )
    result: Mapped[BattleResult] = mapped_column(
        SQLEnum(BattleResult), nullable=False
    )
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class JoinRequestStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class BattleJoinRequest(Base):
    __tablename__ = "battle_join_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(
        ForeignKey("battles.id"), index=True
    )
    character_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    team: Mapped[int] = mapped_column(Integer)
    status: Mapped[JoinRequestStatus] = mapped_column(
        SQLEnum(JoinRequestStatus), default=JoinRequestStatus.pending
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    reviewed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            'battle_id', 'character_id', name='uq_bjr_battle_character'
        ),
    )


class BattlePartyStatus(str, Enum):
    forming = "forming"
    started = "started"
    cancelled = "cancelled"
    expired = "expired"


class PartyMemberStatus(str, Enum):
    invited = "invited"
    accepted = "accepted"
    declined = "declined"


class BattleParty(Base):
    """
    A pre-battle lobby. The leader assembles teams and invites players (all on
    the same location). Members accept/decline; the leader starts the battle,
    which creates a real Battle with everyone's team assignment.
    """
    __tablename__ = "battle_parties"

    id: Mapped[int] = mapped_column(primary_key=True)
    leader_character_id: Mapped[int] = mapped_column(Integer, index=True)
    location_id: Mapped[int] = mapped_column(Integer, index=True)
    battle_type: Mapped[BattleType] = mapped_column(
        SQLEnum(BattleType), default=BattleType.pvp_training
    )
    status: Mapped[BattlePartyStatus] = mapped_column(
        SQLEnum(BattlePartyStatus), default=BattlePartyStatus.forming
    )
    battle_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)

    members = relationship(
        "BattlePartyMember", back_populates="party", cascade="all, delete-orphan"
    )


class BattlePartyMember(Base):
    __tablename__ = "battle_party_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    party_id: Mapped[int] = mapped_column(
        ForeignKey("battle_parties.id"), index=True
    )
    character_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    team: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[PartyMemberStatus] = mapped_column(
        SQLEnum(PartyMemberStatus), default=PartyMemberStatus.invited
    )
    is_leader: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    party = relationship("BattleParty", back_populates="members")

    __table_args__ = (
        UniqueConstraint("party_id", "character_id", name="uq_party_member"),
    )
