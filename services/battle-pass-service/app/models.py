from sqlalchemy import (
    Column, Integer, String, Boolean, Date, DateTime, ForeignKey, UniqueConstraint, Index, Text
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


class BpSeason(Base):
    __tablename__ = "bp_seasons"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    segment_name = Column(String(50), nullable=False)
    year = Column(Integer, nullable=False)
    start_date = Column(DateTime, nullable=False)
    end_date = Column(DateTime, nullable=False)
    grace_end_date = Column(DateTime, nullable=False)
    is_active = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("segment_name", "year", name="uq_segment_year"),
    )

    levels = relationship("BpLevel", back_populates="season", cascade="all, delete-orphan")
    missions = relationship("BpMission", back_populates="season", cascade="all, delete-orphan")


class BpLevel(Base):
    __tablename__ = "bp_levels"

    id = Column(Integer, primary_key=True, autoincrement=True)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    level_number = Column(Integer, nullable=False)
    required_xp = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("season_id", "level_number", name="uq_season_level"),
    )

    season = relationship("BpSeason", back_populates="levels")
    rewards = relationship("BpReward", back_populates="level", cascade="all, delete-orphan")


class BpReward(Base):
    __tablename__ = "bp_rewards"

    id = Column(Integer, primary_key=True, autoincrement=True)
    level_id = Column(Integer, ForeignKey("bp_levels.id", ondelete="CASCADE"), nullable=False)
    track = Column(String(10), nullable=False)  # "free" or "premium"
    reward_type = Column(String(20), nullable=False)  # gold, xp, item, diamonds, frame, chat_background
    reward_value = Column(Integer, nullable=False)
    item_id = Column(Integer, nullable=True)
    cosmetic_slug = Column(String(50), nullable=True)

    level = relationship("BpLevel", back_populates="rewards")


class BpMission(Base):
    __tablename__ = "bp_missions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    week_number = Column(Integer, nullable=False)
    mission_type = Column(String(50), nullable=False)
    description = Column(String(500), nullable=False)
    target_count = Column(Integer, nullable=False)
    xp_reward = Column(Integer, nullable=False)

    __table_args__ = (
        Index("idx_season_week", "season_id", "week_number"),
    )

    season = relationship("BpSeason", back_populates="missions")


class BpUserProgress(Base):
    __tablename__ = "bp_user_progress"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    current_level = Column(Integer, nullable=False, default=0)
    current_xp = Column(Integer, nullable=False, default=0)
    is_premium = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "season_id", name="uq_user_season"),
        Index("idx_user_id", "user_id"),
    )


class BpUserReward(Base):
    __tablename__ = "bp_user_rewards"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    level_id = Column(Integer, ForeignKey("bp_levels.id", ondelete="CASCADE"), nullable=False)
    track = Column(String(10), nullable=False)
    claimed_at = Column(DateTime, nullable=False, server_default=func.now())
    delivered_to_character_id = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "level_id", "track", name="uq_user_level_track"),
        Index("idx_user_season_rewards", "user_id", "season_id"),
    )


class BpUserMissionProgress(Base):
    __tablename__ = "bp_user_mission_progress"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    mission_id = Column(Integer, ForeignKey("bp_missions.id", ondelete="CASCADE"), nullable=False)
    current_count = Column(Integer, nullable=False, default=0)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "mission_id", name="uq_user_mission"),
        Index("idx_user_mission_user_id", "user_id"),
    )


class BpLocationVisit(Base):
    __tablename__ = "bp_location_visits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    location_id = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)
    visited_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "season_id", "location_id", name="uq_user_season_location"),
        Index("idx_user_season_visits", "user_id", "season_id"),
    )


class BpUserSnapshot(Base):
    __tablename__ = "bp_user_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    season_id = Column(Integer, ForeignKey("bp_seasons.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    snapshot_type = Column(String(50), nullable=False)  # "pve_kills", "level"
    value_at_enrollment = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "user_id", "season_id", "character_id", "snapshot_type",
            name="uq_user_season_char_type",
        ),
    )


# ---------------------------------------------------------------------------
# FEAT-265: daily activities («Активности»): «Карты Таро» (daily draw) and the login calendar.
# Limits are per account (user_id); the prize goes to the account's active character.
# A day is a calendar day in Europe/Kyiv (`day_key`), a month is its "YYYY-MM" (`month_key`).
# ---------------------------------------------------------------------------

class ActCalendarSlot(Base):
    """The reward of one of the 20 slots of a month: an item x quantity and/or marks."""
    __tablename__ = "act_calendar_slots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    month_key = Column(String(7), nullable=False)  # "YYYY-MM"
    slot = Column(Integer, nullable=False)  # 1..20
    item_id = Column(Integer, nullable=True)
    quantity = Column(Integer, nullable=False, default=0)
    marks = Column(Integer, nullable=False, default=0)
    # A milestone day is drawn bigger on the player page (defaults: slots 5/10/15/20; admin can toggle any).
    is_milestone = Column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("month_key", "slot", name="uq_calendar_month_slot"),
    )


class ActCalendarTheme(Base):
    """Optional look of one month's calendar: a title («Месяц Инея»), a line of flavour, an illustration."""
    __tablename__ = "act_calendar_themes"

    month_key = Column(String(7), primary_key=True)  # "YYYY-MM"
    title = Column(String(64), nullable=True)
    flavor = Column(String(200), nullable=True)
    image_url = Column(String(512), nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class ActCalendarClaim(Base):
    """A claimed calendar slot: one per account per Kyiv day and one per (account, month, slot)."""
    __tablename__ = "act_calendar_claims"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    month_key = Column(String(7), nullable=False)
    slot = Column(Integer, nullable=False)
    day_key = Column(Date, nullable=False)
    character_id = Column(Integer, nullable=False)
    item_id = Column(Integer, nullable=True)
    quantity = Column(Integer, nullable=False, default=0)
    marks = Column(Integer, nullable=False, default=0)
    status = Column(String(10), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(255), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    granted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "month_key", "slot", name="uq_calendar_user_month_slot"),
        UniqueConstraint("user_id", "day_key", name="uq_calendar_user_day"),
        Index("idx_calendar_user_status", "user_id", "status"),
    )


class ActTarotCard(Base):
    """One of the 22 major arcana (id 0..21 = the arcana number, seeded by migration 0004)."""
    __tablename__ = "act_tarot_cards"

    id = Column(Integer, primary_key=True, autoincrement=False)
    name = Column(String(64), nullable=False)
    weight = Column(Integer, nullable=False, default=1)
    image_url = Column(String(512), nullable=True)

    rewards = relationship(
        "ActTarotReward", back_populates="card", cascade="all, delete-orphan",
        order_by="ActTarotReward.sort_order",
    )


class ActTarotReward(Base):
    """One line of a card's reward set. `kind` is extensible: item / active_xp / marks / donate_coins.
    `amount` is the item quantity for `item`, else the amount of XP / marks / coins."""
    __tablename__ = "act_tarot_rewards"

    id = Column(Integer, primary_key=True, autoincrement=True)
    card_id = Column(Integer, ForeignKey("act_tarot_cards.id", ondelete="CASCADE"), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)
    kind = Column(String(20), nullable=False)
    item_id = Column(Integer, nullable=True)
    amount = Column(Integer, nullable=False)

    card = relationship("ActTarotCard", back_populates="rewards")


class ActTarotSettings(Base):
    """Single row (id=1): the card back image."""
    __tablename__ = "act_tarot_settings"

    id = Column(Integer, primary_key=True, autoincrement=False)
    back_image_url = Column(String(512), nullable=True)


class ActTarotDraw(Base):
    """The six cards an account drew for one Kyiv day (`uq_tarot_user_day`).

    `card_ids` = the six arcana ids in position order ("3,17,0,9,21,5"), fixed on the first GET of the day.
    `status`: drawn (no pick yet) -> pending (picked, rewards being delivered) -> granted.
    `rewards_json` is a snapshot of the picked card's reward set at pick time; `xp_done` marks the
    active-XP grant (written in the same transaction as the XP itself, so it is exactly-once).
    """
    __tablename__ = "act_tarot_draws"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    day_key = Column(Date, nullable=False)
    card_ids = Column(String(64), nullable=False)
    status = Column(String(10), nullable=False, default="drawn")
    picked_position = Column(Integer, nullable=True)
    picked_card_id = Column(Integer, nullable=True)
    character_id = Column(Integer, nullable=True)
    rewards_json = Column(Text, nullable=True)
    xp_done = Column(Boolean, nullable=False, default=False)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(255), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    picked_at = Column(DateTime, nullable=True)
    granted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "day_key", name="uq_tarot_user_day"),
        Index("idx_tarot_user_status", "user_id", "status"),
    )


class SiteTheme(Base):
    """FEAT-263 — a seasonal site theme («winter» = New Year) with its own schedule and an optional gift.

    `starts_at` / `ends_at` are naive UTC; the theme is live while `enabled` and starts_at <= now < ends_at
    (the admin enters Kyiv local time, the API converts). Enabled windows never overlap (checked on save).
    The gift («Зимний свёрток») is any mix of a title, an item × quantity and marks; all empty = no gift.
    """
    __tablename__ = "site_themes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(32), nullable=False)
    name = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False, default=False)
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    gift_title_id = Column(Integer, nullable=True)
    gift_item_id = Column(Integer, nullable=True)
    gift_item_quantity = Column(Integer, nullable=False, default=0)
    gift_marks = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_site_theme_window", "enabled", "starts_at"),
    )


class SiteThemeGiftClaim(Base):
    """One gift of a theme per CHARACTER (`uq_theme_gift_character`). The contents are a snapshot taken at
    claim time; status pending -> granted, delivery uses idempotency keys built from (theme, character)."""
    __tablename__ = "site_theme_gift_claims"

    id = Column(Integer, primary_key=True, autoincrement=True)
    theme_id = Column(Integer, ForeignKey("site_themes.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    user_id = Column(Integer, nullable=False)
    title_id = Column(Integer, nullable=True)
    item_id = Column(Integer, nullable=True)
    quantity = Column(Integer, nullable=False, default=0)
    marks = Column(Integer, nullable=False, default=0)
    status = Column(String(10), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(255), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    granted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("theme_id", "character_id", name="uq_theme_gift_character"),
        Index("idx_theme_gift_user_status", "user_id", "status"),
    )
