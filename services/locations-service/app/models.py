# models.py

import uuid

from sqlalchemy import (
    Column, Integer, String, ForeignKey, Text, Boolean, Enum, BigInteger, TIMESTAMP,
    func, Float, JSON, text, UniqueConstraint, Index, DateTime, CHAR, Computed, SmallInteger, Numeric, Date
)
from sqlalchemy.dialects import mysql
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()


class Area(Base):
    __tablename__ = 'Areas'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    map_image_url = Column(String(255), nullable=True)
    # JSON {"samples": [{x, y}], "tolerance": n}: how photo-service tells land from water
    map_land_settings = Column(Text, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)

    countries = relationship("Country", back_populates="area")


class Country(Base):
    __tablename__ = 'Countries'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    leader_id = Column(BigInteger, nullable=True)
    map_image_url = Column(String(255), nullable=True)
    emblem_url = Column(String(255), nullable=True)
    # JSON {"samples": [{x, y}], "tolerance": n}: how photo-service tells land from water
    map_land_settings = Column(Text, nullable=True)
    area_id = Column(BigInteger, ForeignKey('Areas.id', ondelete="SET NULL"), nullable=True)
    x = Column(Float, nullable=True)
    y = Column(Float, nullable=True)
    is_hidden = Column(Boolean, nullable=False, default=False, server_default='0')
    # Manual override of the recommended level range; NULL bound = computed from locations
    recommended_level_min = Column(Integer, nullable=True)
    recommended_level_max = Column(Integer, nullable=True)
    # FEAT-202: the country prison (a district subtree, admin-assigned, must be in this country); NULL = none
    prison_district_id = Column(BigInteger, ForeignKey('Districts.id', ondelete="SET NULL"),
                                nullable=True, index=True)

    area = relationship("Area", back_populates="countries")
    regions = relationship("Region", back_populates="country")


class Region(Base):
    __tablename__ = 'Regions'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    country_id = Column(BigInteger, ForeignKey('Countries.id', ondelete="CASCADE"), nullable=False)
    description = Column(Text, nullable=False)
    map_image_url = Column(String(255), nullable=True)
    image_url = Column(String(255), nullable=True)
    entrance_location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete="SET NULL"))
    leader_id = Column(BigInteger, nullable=True)
    # FEAT-198: the region's jail (admin-assigned, must belong to this region); NULL = no jail
    jail_location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete="SET NULL"),
                              nullable=True, index=True)
    # Manual override of the recommended level range; NULL bound = computed from locations
    recommended_level_min = Column(Integer, nullable=True)
    recommended_level_max = Column(Integer, nullable=True)

    x = Column(Float, nullable=True)
    y = Column(Float, nullable=True)

    country = relationship("Country", back_populates="regions")
    districts = relationship("District", back_populates="region")
    standalone_locations = relationship(
        "Location",
        back_populates="region",
        foreign_keys="[Location.region_id]"
    )


class District(Base):
    __tablename__ = 'Districts'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    region_id = Column(BigInteger, ForeignKey('Regions.id', ondelete="CASCADE"), nullable=False)
    parent_district_id = Column(BigInteger, ForeignKey('Districts.id', ondelete="CASCADE"), nullable=True)
    description = Column(Text, nullable=False)
    image_url = Column(String(255), nullable=True)
    entrance_location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete="SET NULL"))
    recommended_level = Column(Integer, nullable=True, default=1)
    marker_type = Column(Enum('safe', 'dangerous', 'dungeon', 'farm', name='district_marker_type'), nullable=True, default='safe')

    x = Column(Float, nullable=True)
    y = Column(Float, nullable=True)
    map_icon_url = Column(String(255), nullable=True)
    map_image_url = Column(String(255), nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)

    region = relationship("Region", back_populates="districts")
    parent_district = relationship("District", remote_side=[id], back_populates="sub_districts")
    sub_districts = relationship("District", back_populates="parent_district")

    # ВАЖНО: указываем, что в таблице Locations есть district_id,
    # который связан именно с этим relationship.
    locations = relationship(
        "Location",
        back_populates="district",
        foreign_keys="[Location.district_id]"  # <-- явная привязка
    )

    entrance_location_detail = relationship(
        "Location",
        foreign_keys=[entrance_location_id]  # <-- указываем, что entrance_location ссылается на Location.id
    )


class Location(Base):
    __tablename__ = 'Locations'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    district_id = Column(BigInteger, ForeignKey('Districts.id', ondelete="CASCADE"), nullable=True)
    region_id = Column(BigInteger, ForeignKey('Regions.id', ondelete='CASCADE'), nullable=True)
    type = Column(Enum('location', 'subdistrict', name='location_type'), nullable=False)
    image_url = Column(String(255), nullable=True)
    recommended_level = Column(Integer, nullable=False)
    quick_travel_marker = Column(Boolean, nullable=False)
    parent_id = Column(BigInteger, ForeignKey('Locations.id', ondelete="CASCADE"))
    description = Column(Text, nullable=False)
    marker_type = Column(Enum('safe', 'dangerous', 'dungeon', 'farm', name='location_marker_type'), nullable=False, default='safe')
    map_icon_url = Column(String(255), nullable=True)
    map_x = Column(Float, nullable=True)
    map_y = Column(Float, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    no_quick_move = Column(Boolean, nullable=False, default=False, server_default="0")
    is_starting = Column(Boolean, nullable=False, default=False, server_default="0")
    starting_blurb = Column(Text, nullable=True)
    # FEAT-213: a port — ships (character-service sea_ships) stop here.
    is_port = Column(Boolean, nullable=False, default=False, server_default="0")
    # FEAT-213: a sea zone (a location of the hidden «Моря» country); zones link only to zones.
    is_sea_zone = Column(Boolean, nullable=False, default=False, server_default="0")
    # FEAT-213: the sea zone a port opens to (ports only).
    port_sea_zone_id = Column(
        BigInteger,
        ForeignKey('Locations.id', ondelete='SET NULL', name='fk_locations_port_sea_zone'),
        nullable=True,
    )
    # FEAT-216: a customs post («Таможня») — caravans crossing into this country stop here.
    is_customs = Column(Boolean, nullable=False, default=False, server_default="0")
    # FEAT-217: a pirate haven («Пиратская гавань») — ports only, never a customs post;
    # wanted captains are not refused here (character-service reads it by raw SQL).
    is_pirate_haven = Column(Boolean, nullable=False, default=False, server_default="0")
    # FEAT-250: the genitive of the name («Холма Эха») for «со стороны …» / «в сторону …» in the movement feed;
    # NULL = auto-inflected (location_cases) or the case-free «локации «X»» slot.
    name_genitive = Column(String(255), nullable=True)

    __table_args__ = (
        Index('ix_locations_is_starting', 'is_starting'),
        Index('ix_locations_is_port', 'is_port'),
        Index('ix_locations_is_sea_zone', 'is_sea_zone'),
        Index('ix_locations_port_sea_zone', 'port_sea_zone_id'),
        Index('ix_locations_is_customs', 'is_customs'),
        Index('ix_locations_is_pirate_haven', 'is_pirate_haven'),
    )

    # ЯВНО указываем, какие колонке использовать в ForeignKey для district:
    district = relationship(
        "District",
        back_populates="locations",
        foreign_keys=[district_id]
    )

    region = relationship(
        "Region",
        back_populates="standalone_locations",
        foreign_keys=[region_id]
    )

    # для иерархии self -> children
    # foreign_keys: Locations has a second self-FK (port_sea_zone_id, FEAT-213).
    parent = relationship("Location", remote_side=[id], foreign_keys=[parent_id], backref="children")


class LocationNeighbor(Base):
    __tablename__ = "LocationNeighbors"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    neighbor_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    energy_cost = Column(Integer, nullable=False)
    path_data = Column(JSON, nullable=True)
    is_auto_arrow = Column(Boolean, nullable=False, default=False, server_default="0")

    # One row per direction: a manual and an arrow link of the same pair used
    # to coexist and show up as a duplicated transition (migration 059).
    __table_args__ = (
        UniqueConstraint('location_id', 'neighbor_id', name='uq_location_neighbor_pair'),
    )


class Post(Base):
    __tablename__ = "posts"

    id = Column(Integer, primary_key=True, index=True)
    character_id = Column(Integer, nullable=False)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    content = Column(Text, nullable=False)
    # Declared intent of the post (FEAT-145): regular | combat | pvp | gathering |
    # dungeon | npc_dialogue. Non-regular posts gate the matching action.
    post_type = Column(String(20), server_default='regular', nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    # FEAT-159: the «изменено» marker. NULL until the post is edited for the
    # first time; the hour-long edit window is always measured from created_at,
    # never from edited_at, so repeated edits cannot extend it.
    edited_at = Column(TIMESTAMP, nullable=True, server_default=None)
    # Who performed the last edit (the author, or an admin). Audit trail only —
    # never sent to clients; get_post_details derives `edited_by_admin` from it.
    edited_by_user_id = Column(Integer, nullable=True, server_default=None)

    __table_args__ = (
        Index('idx_posts_character_id', 'character_id'),
    )


class ActionGate(Base):
    """A right, granted by an intent post, to perform an action on a location
    (FEAT-145). Consumed when the action fires; expired when the character leaves
    the location."""
    __tablename__ = "action_gates"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    post_id = Column(Integer, ForeignKey("posts.id", ondelete="SET NULL"), nullable=True)
    action_type = Column(String(20), nullable=False)   # combat | pvp | gathering | dungeon | npc_dialogue
    target_ref = Column(Integer, nullable=True)        # mob/player character_id, node_id, npc_id, ...
    status = Column(String(12), server_default='open', nullable=False)  # open | consumed | expired
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    consumed_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        Index('idx_action_gates_lookup', 'character_id', 'location_id', 'action_type', 'status'),
    )


class CharacterPostCounter(Base):
    """FEAT-238: how many WRITTEN posts a character has published (location + house posts; auto-posts do not
    count). Monotonic — the clock of the skill cooldown («N постов персонажа»)."""
    __tablename__ = "character_post_counters"

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    post_seq = Column(Integer, nullable=False, server_default=text("0"), default=0)
    updated_at = Column(TIMESTAMP, nullable=False, server_default=func.now())


class PostSkillUse(Base):
    """FEAT-238: a skill used in a post (the «Навык» gate) — cooldown anchor + snapshot of the card + the
    peaceful effect really applied. No FKs (posts are hard-deleted; rows stay for cooldown / audit)."""
    __tablename__ = "post_skill_uses"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    post_id = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)
    skill_id = Column(Integer, nullable=False)
    post_seq = Column(Integer, nullable=False)            # the author's counter value OF THIS post
    cooldown = Column(Integer, nullable=False, default=0)  # resolved cooldown at use time
    skill_name = Column(String(100), nullable=False)
    skill_image = Column(Text, nullable=True)
    skill_level = Column(Integer, nullable=False, default=0)
    perk_names = Column(JSON, nullable=True)
    cost_mana = Column(Integer, nullable=False, default=0)
    cost_energy = Column(Integer, nullable=False, default=0)
    target_character_id = Column(Integer, nullable=True)
    target_name = Column(String(255), nullable=True)
    applied = Column(JSON, nullable=True)                  # [{character_id, resource, amount}]
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'skill_id', name='uq_psu_post_skill'),
        Index('ix_psu_char_skill_seq', 'character_id', 'skill_id', 'post_seq'),
    )


class PostQuestObjective(Base):
    """FEAT-237: a quest objective (``rp_post``) a post was written for — chosen by the author at publication,
    immutable afterwards. Audit + the feed's ``quest_marks``; ``UNIQUE(post_id, objective_id)`` = one post counts
    once per objective. No FKs (posts may be hard-deleted)."""
    __tablename__ = "post_quest_objectives"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    post_id = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)
    character_quest_id = Column(BigInteger, nullable=False)   # the author's row at publication time
    objective_id = Column(BigInteger, nullable=False)         # quest_objectives.id
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'objective_id', name='uq_pqo_post_objective'),
    )


class PostLike(Base):
    __tablename__ = "post_likes"

    id = Column(Integer, primary_key=True, index=True)
    post_id = Column(Integer, ForeignKey("posts.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'character_id', name='uq_post_character'),
    )


class PostVersion(Base):
    """The text a post had BEFORE an edit (FEAT-160).

    A row stores the content the edit *destroyed*, not the content it produced.
    Storing the "after" text would lose the original at the very first edit —
    and the original wording is exactly what gets quoted and then disputed. The
    post's current text is never duplicated here; it is read live from
    ``posts.content``.

    Hence the deliberate off-by-one: ``edited_by_user_id`` and ``created_at``
    describe the edit that **replaced** ``content``, not the one that wrote it.
    ``crud.get_post_versions`` flips this once, server-side, into the shape an
    admin thinks in.

    Unlike ``post_gate_requests`` / ``post_deletion_requests`` / ``post_reports``
    (``SET NULL``, migrations 037/039), ``post_id`` is NOT NULL and cascades: a
    version is a copy of the post's content, not a staff decision about it. Once
    the post is deleted — often deleted by moderation *for* that content — an
    orphaned copy would defeat the deletion instead of documenting it.
    """
    __tablename__ = "post_versions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    post_id = Column(
        Integer,
        ForeignKey("posts.id", ondelete="CASCADE", name="fk_post_versions_post_id"),
        nullable=False,
    )
    # 1 = the oldest stored text. Assigned as MAX(version_no) + 1 under the
    # SELECT ... FOR UPDATE in crud.edit_post; the unique key is the backstop.
    version_no = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    # Who performed the edit that replaced `content` (author or admin).
    edited_by_user_id = Column(Integer, nullable=False)
    # MEANINGFUL ONLY ON version_no = 1. Set at write time to
    # (posts.edited_at IS NULL): True when this row really holds the original,
    # False when the post had already been edited before history existed and
    # the true original is unrecoverable. Ignore it on every later row.
    is_original = Column(Boolean, nullable=False, server_default=text("1"))
    # When the edit that replaced `content` happened.
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'version_no', name='uq_post_versions_post_version'),
    )


class ClickableZone(Base):
    __tablename__ = 'ClickableZones'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    parent_type = Column(Enum('area', 'country', name='clickable_zone_parent_type'), nullable=False)
    parent_id = Column(BigInteger, nullable=False)
    target_type = Column(Enum('country', 'region', 'area', name='clickable_zone_target_type'), nullable=False)
    target_id = Column(BigInteger, nullable=False)
    zone_data = Column(JSON, nullable=False)
    label = Column(String(255), nullable=True)
    stroke_color = Column(String(20), nullable=True)
    # Exact coastline of the zone (SVG path in the same 0..100 space as zone_data),
    # computed by photo-service from the map image. NULL = draw the rough polygon.
    precise_path = Column(Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True)
    # JSON {"samples": [{x, y}], "tolerance": n}: this zone's own water samples,
    # overriding the map-level map_land_settings. NULL = use the map's.
    land_settings = Column(Text, nullable=True)


class GameRule(Base):
    __tablename__ = 'game_rules'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    title = Column(String(255), nullable=False)
    # Which of the three guide sections this rule belongs to (FEAT-173).
    # server_default so the DB itself backfills any writer that forgets the field.
    section = Column(
        Enum('site', 'roleplay', 'technobook', name='game_rule_section'),
        nullable=False,
        server_default='site',
    )
    image_url = Column(String(512), nullable=True)
    # MEDIUMTEXT (16 MB, migration 076): Technobook articles outgrew TEXT's 64 KB
    content = Column(MEDIUMTEXT, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False)


class LocationLoot(Base):
    __tablename__ = 'location_loot'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete='CASCADE'), nullable=False, index=True)
    item_id = Column(Integer, nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    dropped_by_character_id = Column(Integer, nullable=True)
    dropped_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)


class LocationFavorite(Base):
    __tablename__ = "location_favorites"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'location_id', name='uq_user_location_favorite'),
    )


class PostDeletionRequest(Base):
    __tablename__ = "post_deletion_requests"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # post_id survives post deletion as NULL (migration 037, FEAT-158 bug 4):
    # moderation decision history must outlive the post it is about.
    post_id = Column(
        Integer,
        ForeignKey("posts.id", ondelete="SET NULL", name="fk_post_deletion_requests_post_id"),
        nullable=True,
    )
    user_id = Column(Integer, nullable=False)
    reason = Column(String(500), nullable=True)
    status = Column(String(20), default="pending", nullable=False)
    reviewed_by_user_id = Column(Integer, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    reviewed_at = Column(TIMESTAMP, nullable=True)


class PostReport(Base):
    __tablename__ = "post_reports"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # post_id survives post deletion as NULL (migration 037, FEAT-158 bug 4):
    # moderation decision history must outlive the post it is about.
    post_id = Column(
        Integer,
        ForeignKey("posts.id", ondelete="SET NULL", name="fk_post_reports_post_id"),
        nullable=True,
    )
    user_id = Column(Integer, nullable=False)
    reason = Column(String(500), nullable=True)
    status = Column(String(20), default="pending", nullable=False)
    reviewed_by_user_id = Column(Integer, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    reviewed_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        UniqueConstraint('post_id', 'user_id', name='uq_post_report_user'),
    )


class PostGateRequest(Base):
    """A moderation request to grant intent gates that were added to a post
    *after* publication, during an edit (FEAT-159, Phase B).

    A retro-added gate never fires on its own: the edit writes a row here and
    nothing else. ``action_gates`` rows are created only when an admin approves
    (see the review endpoint), so a rejected request leaves no rights behind.

    Deliberately NOT folded into ``post_deletion_requests``: that table's
    approve branch deletes the post, and a "grant rights" conditional has no
    business living next to it (FEAT-159 section 3.7).
    """
    __tablename__ = "post_gate_requests"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # post_id survives post deletion as NULL — the policy of migration 037:
    # a moderation decision must outlive the post it is about.
    post_id = Column(
        Integer,
        ForeignKey("posts.id", ondelete="SET NULL", name="fk_post_gate_requests_post_id"),
        nullable=True,
    )
    character_id = Column(Integer, nullable=False)
    location_id = Column(
        BigInteger,
        ForeignKey("Locations.id", ondelete="CASCADE", name="fk_post_gate_requests_location_id"),
        nullable=False,
    )
    # The requester. Not derivable from character_id: an admin may file a
    # request while editing somebody else's post.
    user_id = Column(Integer, nullable=False)
    # [{"action_type": "...", "targets": [...]}] — the gates to grant on approval.
    gates = Column(JSON, nullable=False)
    # pending | approved | rejected | expired
    status = Column(String(20), server_default='pending', nullable=False)
    reviewed_by_user_id = Column(Integer, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    reviewed_at = Column(TIMESTAMP, nullable=True, server_default=None)

    __table_args__ = (
        Index('idx_pgr_queue', 'status', 'created_at'),
        Index('idx_pgr_post', 'post_id'),
    )


class GameTimeConfig(Base):
    __tablename__ = 'game_time_config'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    epoch = Column(TIMESTAMP, nullable=False, server_default=text("'2026-03-19 00:00:00'"))
    offset_days = Column(Integer, nullable=False, server_default=text("0"))
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False)


# FEAT-218: dialogue claim keys are ASCII UUIDs; one fixed collation on every claim_key column
# keeps JOINs between dialogue_nodes and dialogue_node_claims legal (migration 063).
CLAIM_KEY_TYPE = CHAR(36).with_variant(mysql.CHAR(36, charset='ascii', collation='ascii_bin'), 'mysql')


class DialogueTree(Base):
    __tablename__ = 'dialogue_trees'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    npc_id = Column(Integer, nullable=False, index=True)
    title = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    nodes = relationship("DialogueNode", back_populates="tree", cascade="all, delete-orphan")


class DialogueNode(Base):
    __tablename__ = 'dialogue_nodes'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tree_id = Column(BigInteger, ForeignKey('dialogue_trees.id', ondelete='CASCADE'), nullable=False, index=True)
    npc_text = Column(Text, nullable=False)
    is_root = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    sort_order = Column(Integer, nullable=False, default=0)
    action_type = Column(String(50), nullable=True)
    action_data = Column(JSON, nullable=True)
    # FEAT-218: stable identity of a node across tree re-saves (the editor re-creates nodes);
    # `dialogue_node_claims` keys "once per character" gifts on it (migration 063).
    claim_key = Column(CLAIM_KEY_TYPE, nullable=False, index=True, default=lambda: str(uuid.uuid4()))

    tree = relationship("DialogueTree", back_populates="nodes")
    options = relationship("DialogueOption", back_populates="node",
                           foreign_keys="[DialogueOption.node_id]",
                           cascade="all, delete-orphan")


class NpcShopItem(Base):
    """A merchant's assortment row and stock (FEAT-183).

    buy_price / sell_price are BASE prices at region multiplier 1; stock NULL = unlimited
    (legacy merchants only; a living merchant treats NULL as 0); restock_target = «норма склада»;
    origin = admin (set by an admin, restocked) | player (bought from players, resold only).
    """
    __tablename__ = 'npc_shop_items'
    __table_args__ = (
        UniqueConstraint('npc_id', 'item_id', name='uq_npc_shop_items_npc_item'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    npc_id = Column(Integer, nullable=False, index=True)
    item_id = Column(Integer, nullable=False)
    buy_price = Column(Integer, nullable=False)
    sell_price = Column(Integer, nullable=False, default=0)
    stock = Column(Integer, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    restock_target = Column(Integer, nullable=False, default=0, server_default=text("0"))
    origin = Column(String(16), nullable=False, default='admin', server_default='admin')
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, server_default=func.now(), onupdate=func.now())


class QuestBoard(Base):
    """FEAT-222: a notice board of a location — a second quest source next to NPCs. `access_conditions` =
    all-of dialogue-condition records ({kind, ...params, not}; NULL = open), `faction_id` /
    `min_faction_rank_id` = a «faction board» (character-service `factions.id`, no FK)."""
    __tablename__ = 'quest_boards'
    __table_args__ = (
        Index('ix_quest_boards_location', 'location_id', 'sort_order'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete='CASCADE', name='fk_quest_boards_location'),
                         nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(String(500), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    access_conditions = Column(JSON(none_as_null=True), nullable=True)
    faction_id = Column(Integer, nullable=True)
    min_faction_rank_id = Column(Integer, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)


class QuestSourcePool(Base):
    """FEAT-230: the daily / weekly pool of a quest source — a board (`source_kind` 'board', `quest_boards.id`) or an
    NPC giver ('npc', `characters.id`). The source shows `daily_size` of its rotating daily quests per quest day
    and `weekly_size` of its rotating weekly quests per quest week (the same subset for everyone); NULL / 0 = no
    pool (every quest shown). Polymorphic source, so no FK (a board delete removes its row in crud)."""
    __tablename__ = 'quest_source_pools'
    __table_args__ = (
        UniqueConstraint('source_kind', 'source_id', name='uq_quest_source_pools_source'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_kind = Column(String(10), nullable=False)
    source_id = Column(Integer, nullable=False)
    daily_size = Column(Integer, nullable=True)
    weekly_size = Column(Integer, nullable=True)
    updated_at = Column(DateTime, nullable=True)


class Quest(Base):
    __tablename__ = 'quests'
    __table_args__ = (
        Index('ix_quests_board', 'board_id'),  # FEAT-222 (backs fk_quests_board)
        Index('ix_quests_place_location', 'place_location_id'),  # FEAT-223 (backs fk_quests_place_location)
        Index('ix_quests_turn_in_board', 'turn_in_board_id'),  # FEAT-223 (backs fk_quests_turn_in_board)
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # the giver NPC; FEAT-222: NULL for a board quest (source_type 'board')
    npc_id = Column(Integer, nullable=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    quest_type = Column(String(50), nullable=False, default='standard', server_default=text("'standard'"))
    min_level = Column(Integer, nullable=False, default=1, server_default=text("1"))
    reward_currency = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_exp = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_items = Column(JSON, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    # FEAT-197: reputation for completing (NULL = the action default, +10) and the tier needed to take it
    reputation_reward = Column(Integer, nullable=True)
    min_reputation_tier = Column(String(20), nullable=True)
    # FEAT-199: fame tier needed to take it (NULL = no gate) and fame for completing
    # (NULL = character-service default `shadow_settings.fame_quest_default`; 0 = none)
    min_fame_tier = Column(String(20), nullable=True)
    fame_reward = Column(Integer, nullable=True)
    # FEAT-228: «тень» (character-service `character_renown.infamy`) for completing; NULL / 0 = none
    shadow_reward = Column(Integer, nullable=True)
    # FEAT-233: a title (character-service `titles.id_title`, no FK) for completing; NULL = none
    reward_title_id = Column(Integer, nullable=True)
    # FEAT-229: courier quests — items put into the bag at accept ([{item_id, quantity, stolen_item_id|null}];
    # never taken back) and the penalty of a penalising failure (reputation subtracted, «тень» added; NULL / 0 = none)
    issue_items = Column(JSON(none_as_null=True), nullable=True)
    fail_reputation_penalty = Column(Integer, nullable=True)
    fail_shadow_penalty = Column(Integer, nullable=True)
    # FEAT-205: faction quest (members only; character-service `factions.id`, no FK), the faction rank needed
    # to take it, and faction points for completing ([{faction_id, points}], paid by character-service)
    faction_id = Column(Integer, nullable=True)  # index ix_quests_faction (migration 058)
    min_faction_rank_id = Column(Integer, nullable=True)
    faction_points_rewards = Column(JSON, nullable=True)
    # FEAT-219: where the quest is turned in — 'journal' (anywhere) | 'npc' (at `turn_in_npc_id`,
    # NULL = the quest giver; an unavailable NPC falls back to the journal)
    turn_in_mode = Column(String(10), nullable=False, default='journal', server_default=text("'journal'"))
    turn_in_npc_id = Column(Integer, nullable=True)
    # FEAT-221: time limit from accept (NULL = none), retake after a failure (NULL / 0 = right away) or never
    # (`fail_is_final`), quest-level fail conditions (any-of records {kind, ...params, not}) and the party flag
    time_limit_minutes = Column(Integer, nullable=True)
    retry_cooldown_minutes = Column(Integer, nullable=True)
    fail_is_final = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    fail_conditions = Column(JSON(none_as_null=True), nullable=True)
    is_party = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # FEAT-222: source 'npc' (giver = npc_id) | 'board' (board_id; NULL after the board was deleted = «без
    # источника»), the customer signature of a board note (+ an optional real NPC, link only), the note look
    # ('plain' | 'wanted' | 'seal', NULL = read-time default) and the wax seal colour
    source_type = Column(String(10), nullable=False, default='npc', server_default=text("'npc'"))
    board_id = Column(Integer, ForeignKey('quest_boards.id', ondelete='SET NULL', name='fk_quests_board'),
                      nullable=True)
    customer_text = Column(String(120), nullable=True)
    customer_npc_id = Column(Integer, nullable=True)
    notice_style = Column(String(10), nullable=True)
    seal_color = Column(String(10), nullable=True)
    # FEAT-223: source 'item' (linked items in `quest_source_items`; take the note at accept unless
    # `consume_source_item` is off) | 'place' (a «находка» at `place_location_id` with `discovery_text`, invisible
    # until the requirements are met when `discovery_hidden_until_met`). `turn_in_board_id` = the board where
    # the quest is turned in with turn_in_mode 'board' (NULL = a board quest's own board).
    consume_source_item = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    place_location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete='SET NULL',
                                                      name='fk_quests_place_location'), nullable=True)
    discovery_text = Column(Text, nullable=True)
    discovery_hidden_until_met = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    turn_in_board_id = Column(Integer, ForeignKey('quest_boards.id', ondelete='SET NULL',
                                                  name='fk_quests_turn_in_board'), nullable=True)
    # FEAT-227: a world quest exists once in the world (race: the first turn-in wins; only `standard` quests),
    # `world_closed_at` = the denormalised «closed for the world» marker every listing filters on, and the take
    # conditions (all-of dialogue-condition records {kind, ...params, not}, <= 10)
    is_world = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    world_closed_at = Column(DateTime, nullable=True)
    take_conditions = Column(JSON(none_as_null=True), nullable=True)
    # FEAT-230: «всегда на доске / у жителя» — a daily / weekly quest of a pooled source shown every day, outside
    # the rotating N of M (e.g. weekly bounties); ignored when the source has no pool
    pool_pinned = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # FEAT-245: «Скрыть, где берут это задание» — when another quest requires this one, its requirement line
    # does NOT show where this quest is given (secret chain starts stay a riddle)
    hide_source_hint = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # FEAT-258: «Показывать этапы заранее» — the player sees the stages up to the first fork (cards + journal);
    # off = future stages are never sent. Default: on for ordinary quests, off for world ones (set by crud)
    show_stages = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    # FEAT-252: «судьба жителя» rules fired on ANY completion of the quest ([{npc_id, die, move_location_id, hide,
    # set_role, bio_append, deactivate_content, mode}], <= 5; see `npc_fates.py`); NULL = none
    npc_fates = Column(JSON(none_as_null=True), nullable=True)
    # FEAT-260: what NPCs must not know ([{npc_id, mode, learns_at_stage_ids | hidden_stage_ids}], see
    # `quest_secrets.py`); NULL = nothing is hidden. Admins only — never in a player's answer
    npc_secrets = Column(JSON(none_as_null=True), nullable=True)
    # FEAT-249 stage 3: «намёк» (rumours / the notebook; never the title), «письмо-зазывалка» + when it goes out
    # ({kind: enter_region|reach_level|complete_quest, region_id|level|quest_id}; see `quest_letters.py`)
    lead_hint = Column(Text, nullable=True)
    lead_letter = Column(Text, nullable=True)
    lead_letter_trigger = Column(JSON(none_as_null=True), nullable=True)

    objectives = relationship("QuestObjective", back_populates="quest", cascade="all, delete-orphan")
    # FEAT-219: 0 or 2..6 reward variants, the player picks one at turn-in
    reward_options = relationship(
        "QuestRewardOption", back_populates="quest", cascade="all, delete-orphan", passive_deletes=True,
        order_by="(QuestRewardOption.sort_order, QuestRewardOption.id)",
    )
    # FEAT-220: 0 (stageless = one implicit stage) or 1..20 stages; objectives then all carry a stage_id
    stages = relationship(
        "QuestStage", back_populates="quest", cascade="all, delete-orphan", passive_deletes=True,
        order_by="(QuestStage.sort_order, QuestStage.id)",
    )


class QuestStage(Base):
    """FEAT-220: one stage of a quest. Kind is derived: ending (`is_ending`), fork (not ending, no
    objectives — waits for a dialogue choice) or normal (auto-advances to `next_stage_id`, else the next
    stage by (sort_order, id)). Ending stages carry an ending title and a fixed reward bonus."""
    __tablename__ = 'quest_stages'
    __table_args__ = (
        Index('ix_qs_quest', 'quest_id', 'sort_order'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qs_quest'), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    is_ending = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    next_stage_id = Column(BigInteger, nullable=True)  # same quest, validated by the app (no FK)
    ending_title = Column(String(100), nullable=True)
    reward_currency = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_exp = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_items = Column(JSON, nullable=True)
    # FEAT-221: fail conditions active only while a holder stands on this stage
    fail_conditions = Column(JSON(none_as_null=True), nullable=True)
    # FEAT-227: ending only — reputation / fame of this ending, REPLACING the quest's values (NULL = the quest's)
    reward_reputation = Column(Integer, nullable=True)
    reward_fame = Column(Integer, nullable=True)
    reward_shadow = Column(Integer, nullable=True)  # FEAT-228: same override rule (0 = no shadow for this ending)
    reward_title_id = Column(Integer, nullable=True)  # FEAT-233: ending only — a title IN ADDITION to the quest's
    # FEAT-252: ending only — «судьба жителя» rules of this ending (same records as `Quest.npc_fates`; a rule here
    # wins over the quest-level rule of the same NPC)
    npc_fates = Column(JSON(none_as_null=True), nullable=True)
    # FEAT-271: ending only — «розыск за концовку»: wanted points added in one region OR every region of a country
    # (character-service law; no FK); NULL points = none
    wanted_region_id = Column(Integer, nullable=True)
    wanted_country_id = Column(Integer, nullable=True)
    wanted_points = Column(Integer, nullable=True)

    quest = relationship("Quest", back_populates="stages")


class QuestPrerequisite(Base):
    """FEAT-219: quest chains — `quest_id` can be taken only after `required_quest_id` was completed
    (all-of). A required quest cannot be deleted (FK RESTRICT; the admin route answers 409 first)."""
    __tablename__ = 'quest_prerequisites'
    __table_args__ = (
        Index('ix_qp_required', 'required_quest_id'),
    )

    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qp_quest'),
                      primary_key=True)
    required_quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='RESTRICT', name='fk_qp_required'),
                               primary_key=True)


class QuestRewardOption(Base):
    """FEAT-219: one reward variant of a quest (gold / XP / items [{item_id, quantity}])."""
    __tablename__ = 'quest_reward_options'
    __table_args__ = (
        Index('ix_qro_quest', 'quest_id'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qro_quest'), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    title = Column(String(100), nullable=True)
    reward_currency = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_exp = Column(Integer, nullable=False, default=0, server_default=text("0"))
    reward_items = Column(JSON, nullable=True)

    quest = relationship("Quest", back_populates="reward_options")


class QuestObjective(Base):
    __tablename__ = 'quest_objectives'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE'), nullable=False, index=True)
    description = Column(String(500), nullable=False)
    objective_type = Column(String(50), nullable=False)
    target_id = Column(Integer, nullable=True)
    target_count = Column(Integer, nullable=False, default=1, server_default=text("1"))
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # FEAT-218: `deliver` objective — NPC who takes the item (NULL = the quest giver `quests.npc_id`)
    target_npc_id = Column(Integer, nullable=True)
    # FEAT-219: per-type parameters (whitelisted in schemas.validate_objective_params), e.g.
    # {"location_id"} / {"region_id"} of kill objectives, {"min_chars", "intent", "intent_target_id"} of rp_post
    params = Column(JSON, nullable=True)
    # FEAT-220: the stage of a staged quest (NULL = the quest has no stages)
    stage_id = Column(BigInteger, ForeignKey('quest_stages.id', ondelete='CASCADE', name='fk_qo_stage'),
                      nullable=True)

    quest = relationship("Quest", back_populates="objectives")

    __table_args__ = (
        Index('ix_qo_stage', 'stage_id'),
    )


class CharacterQuest(Base):
    __tablename__ = 'character_quests'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False, index=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE'), nullable=False)
    status = Column(String(20), nullable=False, default='active', server_default=text("'active'"))
    accepted_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    completed_at = Column(TIMESTAMP, nullable=True)
    # FEAT-218: every accept keeps its row (history of repeatables / dailies). The stored generated
    # column is 1 for the active row and NULL otherwise, so the unique key below allows at most one
    # active row per character and quest while NULLs (completed / abandoned history) never collide.
    active_slot = Column(
        SmallInteger().with_variant(TINYINT(), "mysql"),
        Computed("CASE WHEN status = 'active' THEN 1 ELSE NULL END", persisted=True),
        nullable=True,
    )
    # FEAT-219: the reward option picked at turn-in (no FK — history survives option deletion), what the
    # completion really gave ({currency, exp, items, option}) and when «можно сдать» was pushed (once)
    reward_option_id = Column(BigInteger, nullable=True)
    reward_snapshot = Column(JSON, nullable=True)
    ready_notified_at = Column(DateTime, nullable=True)
    # FEAT-220: the stage the character is on (NULL = stageless quest) and the ending reached at completion.
    # No FKs: reconciled by the app on admin edits; the history survives stage deletion.
    current_stage_id = Column(BigInteger, nullable=True)
    ending_stage_id = Column(BigInteger, nullable=True)
    # FEAT-221: deadline (naive UTC, fixed at accept), failure (status 'failed' + when / why / text), the
    # turn-in reservation against expiry, the sweep's fail-condition stamp and the party run of the row
    deadline_at = Column(DateTime, nullable=True)
    # FEAT-242: the deadline is the daily / weekly repeat limit — expiry sets status 'expired' (no failure)
    quiet_expiry = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    failed_at = Column(DateTime, nullable=True)
    fail_reason = Column(String(20), nullable=True)
    fail_text = Column(String(255), nullable=True)
    turn_in_started_at = Column(DateTime, nullable=True)
    fail_checked_at = Column(DateTime, nullable=True)
    party_run_id = Column(BigInteger, ForeignKey('quest_party_runs.id', ondelete='SET NULL', name='fk_cq_party_run'),
                          nullable=True)
    # FEAT-223: the region anchor of an item quest turned in from the journal (the character's — party: the
    # leader's — location at accept; no FK, history) and the note read to take it (inventory items.id, no FK)
    anchor_location_id = Column(BigInteger, nullable=True)
    source_item_id = Column(Integer, nullable=True)
    # FEAT-224: the GM assignment the row was taken through (quest_assignments.id; no FK — history)
    assignment_id = Column(BigInteger, nullable=True)
    # FEAT-229: the consequences of a penalising failure, claimed together with the failure (exactly once):
    # state pending -> done (`quest_courier.settle`), snapshot {reputation, shadow, stolen: [{item_id, stolen_item_id}]}
    fail_penalty_state = Column(String(10), nullable=True)
    fail_penalty = Column(JSON(none_as_null=True), nullable=True)

    quest = relationship("Quest")
    progress = relationship("CharacterQuestProgress", back_populates="character_quest", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('character_id', 'quest_id', 'active_slot', name='uq_character_quest_active'),
        # FEAT-219: completed-quests history (paged by completed_at)
        Index('ix_cq_char_status_done', 'character_id', 'status', 'completed_at'),
        # FEAT-221: party run rows (backs fk_cq_party_run), «Проваленные» history, expiry sweep
        Index('ix_cq_party_run', 'party_run_id'),
        Index('ix_cq_char_status_failed', 'character_id', 'status', 'failed_at'),
        Index('ix_cq_status_deadline', 'status', 'deadline_at'),
        Index('ix_cq_assignment', 'assignment_id'),  # FEAT-224
        Index('ix_cq_fail_penalty_state', 'fail_penalty_state'),  # FEAT-229: the sweep's «consequences» step
    )


class QuestAssignment(Base):
    """FEAT-224: a GM gave / offered a quest to a character — the offer AND the audit row (who / whom / what /
    when / outcome). mode offer | direct; status offered -> accepted | declined | revoked, a refused attempt =
    failed_to_assign (+ fail_reason). `quest_id` SET NULL + `quest_title` snapshot: the audit outlives the quest.
    `character_id` = the target (party quest: the leader), `requested_character_id` = the character the GM
    picked when redirected. User ids / character ids have no FK (convention). The stored generated `open_slot`
    (1 while 'offered') + UNIQUE(character_id, quest_id, open_slot) = at most one open offer per pair."""
    __tablename__ = 'quest_assignments'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='SET NULL', name='fk_qa_quest'), nullable=True)
    quest_title = Column(String(255), nullable=False)
    character_id = Column(Integer, nullable=False)
    requested_character_id = Column(Integer, nullable=True)
    mode = Column(String(10), nullable=False, default='offer', server_default=text("'offer'"))
    ignore_requirements = Column(Boolean, nullable=False, default=False, server_default=text('0'))
    message = Column(String(500), nullable=True)
    status = Column(String(20), nullable=False, default='offered', server_default=text("'offered'"))
    fail_reason = Column(String(255), nullable=True)
    character_quest_id = Column(BigInteger, nullable=True)
    assigned_by_user_id = Column(Integer, nullable=False)
    revoked_by_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)
    responded_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    open_slot = Column(
        SmallInteger().with_variant(TINYINT(), "mysql"),
        Computed("CASE WHEN status = 'offered' THEN 1 ELSE NULL END", persisted=True),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint('character_id', 'quest_id', 'open_slot', name='uq_quest_assignments_open'),
        Index('ix_qa_character_status', 'character_id', 'status'),
        Index('ix_qa_quest', 'quest_id'),
        Index('ix_qa_created', 'created_at'),
    )


class QuestSourceItem(Base):
    """FEAT-223: an item that opens an item-source quest (one item -> at most one quest; a quest -> 1..20 items).
    `item_id` = inventory-service `items.id`, no FK (cross-service convention)."""
    __tablename__ = 'quest_source_items'
    __table_args__ = (
        UniqueConstraint('item_id', name='uq_quest_source_items_item'),
        Index('ix_quest_source_items_quest', 'quest_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_quest_source_items_quest'),
                      nullable=False)
    item_id = Column(Integer, nullable=False)


class CharacterQuestDiscovery(Base):
    """FEAT-223: per-character state of a place quest («находка»): the one «вы что-то заметили» push
    (`notified_at`, claimed once ever) and «Пройти мимо» (`dismissed_at`, cleared on the next arrival)."""
    __tablename__ = 'character_quest_discoveries'
    __table_args__ = (
        Index('ix_cqd_quest', 'quest_id'),
    )

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_cqd_quest'),
                      primary_key=True, autoincrement=False)
    notified_at = Column(DateTime, nullable=True)
    dismissed_at = Column(DateTime, nullable=True)


class QuestLead(Base):
    """FEAT-249: what a character knows about a quest («Зацепки») — one row per (character, quest). Only the
    knowledge level (heard | knows), the memory (where / from whom) and the player's flags are stored; taken /
    missed / early / archived are derived at read time (`quest_leads`). No FK to characters (like
    `character_quest_discoveries`); a deleted quest cascades."""
    __tablename__ = 'quest_leads'
    __table_args__ = (
        Index('ix_quest_leads_quest', 'quest_id'),
    )

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_quest_leads_quest'),
                      primary_key=True, autoincrement=False)
    npc_id = Column(Integer, nullable=True)
    location_id = Column(BigInteger, nullable=True)
    source = Column(String(16), nullable=False)
    knowledge = Column(String(8), nullable=False)
    source_npc_id = Column(Integer, nullable=True)
    source_quest_id = Column(BigInteger, nullable=True)
    pinned = Column(Boolean, nullable=False, default=False, server_default=text('0'))
    hidden_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    changed_at = Column(DateTime, nullable=True)       # the last change worth telling (unread = > seen_at)
    change_kind = Column(String(16), nullable=True)    # new | knows | where | ready | missed


class QuestLeadRead(Base):
    """FEAT-249: when the character last read the notebook (one row per character; unread = changed_at > seen_at)."""
    __tablename__ = 'quest_lead_reads'

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    seen_at = Column(DateTime, nullable=False)


class QuestAfterLead(Base):
    """FEAT-249 stage 3: «после сдачи даёт зацепки» — completing `quest_id` writes a lead of `lead_quest_id`."""
    __tablename__ = 'quest_after_leads'
    __table_args__ = (
        Index('ix_qal_lead', 'lead_quest_id'),
    )

    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qal_quest'),
                      primary_key=True, autoincrement=False)
    lead_quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qal_lead'),
                           primary_key=True, autoincrement=False)


class QuestLetterSent(Base):
    """FEAT-249 stage 3: a letter sent to a character (the exactly-once claim). It arrives sealed (`seal_name` = the
    sender at sending time) and is opened by a post with the «Вскрыть письмо» action (`opened_post_id`)."""
    __tablename__ = 'quest_letters_sent'
    __table_args__ = (
        Index('ix_qls_quest', 'quest_id'),
        Index('ix_qls_post', 'opened_post_id'),
    )

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qls_quest'),
                      primary_key=True, autoincrement=False)
    seal_name = Column(String(255), nullable=True)
    sent_at = Column(DateTime, nullable=False)
    opened_at = Column(DateTime, nullable=True)
    opened_post_id = Column(BigInteger, nullable=True)


class QuestItemTake(Base):
    """FEAT-223 D7: item-loss safety ledger of «take the note, then accept». status taking | not_taken |
    accepted | refunded | refund_failed. The inventory keys are `quest_item_take:{op_key}` /
    `quest_item_refund:{op_key}` (exactly-once). No FK to quests: the record outlives a deleted quest."""
    __tablename__ = 'quest_item_takes'
    __table_args__ = (
        UniqueConstraint('op_key', name='uq_quest_item_takes_op_key'),
        Index('ix_qit_character_status', 'character_id', 'status'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    op_key = Column(CLAIM_KEY_TYPE, nullable=False, default=lambda: str(uuid.uuid4()))
    character_id = Column(Integer, nullable=False)
    quest_id = Column(BigInteger, nullable=False)
    item_id = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default='taking', server_default=text("'taking'"))
    character_quest_id = Column(BigInteger, nullable=True)
    last_error = Column(String(255), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True)


class QuestPartyRun(Base):
    """FEAT-221: one party run of a party quest — the leader took it for the party; every participant has a
    normal `character_quests` row linked by `party_run_id` (progress mirrored). The run row is the single
    claim for the turn-in. status active | completed | failed. `party_id` has no FK (party-service table,
    rows deleted on disband)."""
    __tablename__ = 'quest_party_runs'
    __table_args__ = (
        Index('ix_qpr_quest', 'quest_id'),
        Index('ix_qpr_status_checked', 'status', 'checked_at'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qpr_quest'), nullable=False)
    party_id = Column(Integer, nullable=False)
    leader_character_id = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default='active', server_default=text("'active'"))
    fail_reason = Column(String(20), nullable=True)
    created_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)
    checked_at = Column(DateTime, nullable=True)


class CharacterQuestStage(Base):
    """FEAT-220: the stage path of a character quest — one row per entered stage (title snapshot, how it
    was entered: start | objectives | dialogue | admin | edit, the dialogue choice that led there)."""
    __tablename__ = 'character_quest_stages'
    __table_args__ = (
        Index('ix_cqs_cq', 'character_quest_id', 'entered_at'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_quest_id = Column(
        BigInteger, ForeignKey('character_quests.id', ondelete='CASCADE', name='fk_cqs_cq'), nullable=False)
    stage_id = Column(BigInteger, nullable=False)  # no FK: the history survives stage deletion
    stage_title = Column(String(255), nullable=False)
    via = Column(String(16), nullable=False)
    choice_text = Column(String(500), nullable=True)
    npc_id = Column(Integer, nullable=True)
    entered_at = Column(DateTime, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class CharacterQuestProgress(Base):
    __tablename__ = 'character_quest_progress'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_quest_id = Column(BigInteger, ForeignKey('character_quests.id', ondelete='CASCADE'), nullable=False, index=True)
    objective_id = Column(BigInteger, ForeignKey('quest_objectives.id', ondelete='CASCADE'), nullable=False)
    current_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    is_completed = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # FEAT-225: `riddle` objectives — answers spent (a party run counts on its lowest row) + the last claim
    attempts_used = Column(Integer, nullable=False, default=0, server_default=text("0"))
    last_attempt_at = Column(DateTime, nullable=True)

    character_quest = relationship("CharacterQuest", back_populates="progress")
    objective = relationship("QuestObjective")


class QuestRewardGrant(Base):
    """FEAT-218: one reward item of one quest completion and its delivery state.

    Written as `pending` in the completion commit, then granted through inventory-service with
    `operation_key = "quest_reward:grant:{grant_key}"` (exactly-once); status pending | granted | failed |
    failed_permanent. A failed grant is retried from the quest journal.
    """
    __tablename__ = 'quest_reward_grants'
    __table_args__ = (
        Index('ix_qrg_character_status', 'character_id', 'status'),
        Index('uq_quest_reward_grants_grant_key', 'grant_key', unique=True),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_quest_id = Column(
        BigInteger, ForeignKey('character_quests.id', ondelete='CASCADE'), nullable=False, index=True
    )
    character_id = Column(Integer, nullable=False)
    quest_id = Column(BigInteger, nullable=False)
    item_id = Column(Integer, nullable=False)
    quantity = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default='pending', server_default=text("'pending'"))
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    last_error = Column(String(255), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    granted_at = Column(TIMESTAMP, nullable=True)
    # stable UUID: the inventory operation key is `quest_reward:grant:{grant_key}` (ids restart after a rebuild)
    grant_key = Column(CLAIM_KEY_TYPE, nullable=False, default=lambda: str(uuid.uuid4()))
    # FEAT-229: reward (a completion) | issue (put into the bag at accept) | stolen (the stolen version of an issued
    # item after a penalising failure; `source_item_id` = the issued item taken from the bag for it)
    kind = Column(String(10), nullable=False, default='reward', server_default=text("'reward'"))
    source_item_id = Column(Integer, nullable=True)


class QuestEventReceipt(Base):
    """FEAT-218: processed `source_key` of a quest-progress batch (e.g. "battle:123") — a replay is a no-op."""
    __tablename__ = 'quest_event_receipts'

    source_key = Column(String(128), primary_key=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)


class DialogueNodeClaim(Base):
    """FEAT-218: a character's claim of a dialogue node action ("once per character" gifts).

    Keyed by the node's stable `claim_key` (node ids change on every tree save). status pending | done
    (start_battle: active, `ref_id` = the spawned mob character id).
    """
    __tablename__ = 'dialogue_node_claims'
    __table_args__ = (
        UniqueConstraint('character_id', 'claim_key', name='uq_dialogue_claim'),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    claim_key = Column(CLAIM_KEY_TYPE, nullable=False)
    node_id = Column(BigInteger, nullable=True)  # informational only (ids change on tree save)
    action_type = Column(String(30), nullable=False)
    status = Column(String(20), nullable=False)
    ref_id = Column(BigInteger, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True)


class DialogueOption(Base):
    __tablename__ = 'dialogue_options'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    node_id = Column(BigInteger, ForeignKey('dialogue_nodes.id', ondelete='CASCADE'), nullable=False, index=True)
    text = Column(String(500), nullable=False)
    next_node_id = Column(BigInteger, ForeignKey('dialogue_nodes.id', ondelete='SET NULL'), nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    condition = Column(JSON, nullable=True)  # legacy, unused (FEAT-220 uses `conditions`)
    # FEAT-220: all-of requirement records [{kind, ...params, not}], hidden / shown locked when unmet,
    # and the branch effect {"type": "quest_set_stage", quest_id, to_stage_id, from_stage_ids?}
    conditions = Column(JSON, nullable=True)
    quest_effect = Column(JSON, nullable=True)
    show_locked = Column(Boolean, nullable=False, default=False, server_default="0")  # `text` is a column here

    node = relationship("DialogueNode", back_populates="options", foreign_keys=[node_id])
    next_node = relationship("DialogueNode", foreign_keys=[next_node_id])


class ArchiveCategory(Base):
    __tablename__ = 'archive_categories'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    slug = Column(String(255), nullable=False, unique=True)
    description = Column(Text, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False)

    articles = relationship(
        "ArchiveArticle",
        secondary="archive_article_categories",
        back_populates="categories"
    )


class ArchiveArticle(Base):
    __tablename__ = 'archive_articles'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    title = Column(String(500), nullable=False)
    slug = Column(String(255), nullable=False, unique=True)
    content = Column(Text, nullable=True)
    summary = Column(String(500), nullable=True)
    cover_image_url = Column(String(512), nullable=True)
    cover_text_color = Column(String(20), nullable=True, default="#FFFFFF", server_default="'#FFFFFF'")
    is_featured = Column(Boolean, nullable=False, default=False)
    featured_sort_order = Column(Integer, nullable=False, default=0)
    created_by_user_id = Column(Integer, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False)

    categories = relationship(
        "ArchiveCategory",
        secondary="archive_article_categories",
        back_populates="articles"
    )


class RegionTransitionArrow(Base):
    __tablename__ = 'region_transition_arrows'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    region_id = Column(BigInteger, ForeignKey('Regions.id', ondelete='CASCADE'), nullable=False, index=True)
    target_region_id = Column(BigInteger, ForeignKey('Regions.id', ondelete='CASCADE'), nullable=False, index=True)
    paired_arrow_id = Column(BigInteger, ForeignKey('region_transition_arrows.id', ondelete='SET NULL'), nullable=True)
    x = Column(Float, nullable=True)
    y = Column(Float, nullable=True)
    label = Column(String(255), nullable=True)
    rotation = Column(Float, nullable=True, server_default="0")


class ArrowNeighbor(Base):
    __tablename__ = 'arrow_neighbors'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey('Locations.id', ondelete='CASCADE'), nullable=False, index=True)
    arrow_id = Column(BigInteger, ForeignKey('region_transition_arrows.id', ondelete='CASCADE'), nullable=False, index=True)
    energy_cost = Column(Integer, nullable=False, default=0)
    path_data = Column(JSON, nullable=True)

    __table_args__ = (
        UniqueConstraint('location_id', 'arrow_id', name='uq_arrow_neighbor_location'),
    )


class FloatingStructure(Base):
    __tablename__ = 'floating_structures'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=True)
    icon_url = Column(String(500), nullable=True)
    route_json = Column(JSON, nullable=False)
    speed = Column(Float, nullable=False, server_default=text("0"))
    started_at = Column(TIMESTAMP, nullable=False, server_default=func.now())
    internal_district_id = Column(
        BigInteger,
        ForeignKey('Districts.id', ondelete='SET NULL'),
        nullable=True,
    )
    area_id = Column(
        BigInteger,
        ForeignKey('Areas.id', ondelete='SET NULL'),
        nullable=True,
    )
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at = Column(
        TIMESTAMP,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ArchiveArticleCategory(Base):
    __tablename__ = 'archive_article_categories'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    article_id = Column(BigInteger, ForeignKey('archive_articles.id', ondelete='CASCADE'), nullable=False)
    category_id = Column(BigInteger, ForeignKey('archive_categories.id', ondelete='CASCADE'), nullable=False)

    __table_args__ = (
        UniqueConstraint('article_id', 'category_id', name='uq_article_category'),
    )


class GatheringNode(Base):
    """Admin-configured ore/herb/wood gathering node attached to a Location.

    Cross-service note: ``result_item_id`` references the items table owned by
    inventory-service. Per the codebase convention (see LocationLoot.item_id,
    npc_shop_items.item_id) cross-service references are plain Integer columns
    with NO ForeignKey declared.
    """

    __tablename__ = 'gathering_nodes'

    id = Column(Integer, primary_key=True, autoincrement=True)
    location_id = Column(
        BigInteger,
        ForeignKey('Locations.id', ondelete='CASCADE'),
        nullable=False,
    )
    node_name = Column(String(120), nullable=False)
    category = Column(
        Enum('ore', 'herb', 'wood', 'ingredient', name='gathering_node_category'),
        nullable=False,
    )
    # Cross-service: inventory-service owns the items table — no FK.
    result_item_id = Column(Integer, nullable=False)
    result_quantity_per_gather = Column(Integer, nullable=False, default=1, server_default=text('1'))
    stamina_per_gather = Column(Integer, nullable=False)
    daily_bank_max = Column(Integer, nullable=False)
    current_bank = Column(Integer, nullable=False)
    allow_concurrent_gather = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text('0'),
    )
    depleted_at = Column(TIMESTAMP, nullable=True)
    restore_at = Column(TIMESTAMP, nullable=True)
    is_enabled = Column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text('1'),
    )
    # FEAT-276: minimum gathering-skill rank (1-5) for the node category; NULL = no gate
    required_skill_rank = Column(Integer, nullable=True)
    created_at = Column(
        TIMESTAMP,
        nullable=False,
        server_default=text('CURRENT_TIMESTAMP'),
    )
    updated_at = Column(
        TIMESTAMP,
        nullable=False,
        server_default=text('CURRENT_TIMESTAMP'),
        onupdate=func.now(),
    )

    location = relationship('Location', foreign_keys=[location_id])
    sessions = relationship(
        'GatheringSession',
        back_populates='node',
        cascade='all, delete-orphan',
    )

    __table_args__ = (
        Index('ix_gathering_nodes_location', 'location_id'),
        Index('ix_gathering_nodes_category', 'category'),
        Index('ix_gathering_nodes_restore_at', 'restore_at'),
        {'mysql_engine': 'InnoDB'},
    )


class GatheringSession(Base):
    """Per-character gathering session on a gathering_node.

    ``effective_*`` fields are snapshots taken at session start so that admin
    edits to the node mid-session do not affect the in-flight calculation.

    Cross-service columns (``character_id``, ``tool_inventory_item_id``) have
    NO ForeignKey declared — characters and inventory items are owned by other
    services. ``tool_inventory_item_id`` is null when the player chose to
    gather without a tool.
    """

    __tablename__ = 'gathering_sessions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    node_id = Column(
        Integer,
        ForeignKey('gathering_nodes.id', ondelete='CASCADE'),
        nullable=False,
    )
    # Cross-service: character-service owns characters — no FK.
    character_id = Column(Integer, nullable=False)
    # Cross-service: inventory-service owns inventory items — no FK.
    # null = "without tool"
    tool_inventory_item_id = Column(Integer, nullable=True)
    started_at = Column(
        TIMESTAMP,
        nullable=False,
        server_default=text('CURRENT_TIMESTAMP'),
    )
    complete_at = Column(TIMESTAMP, nullable=False)
    effective_speed_bonus_pct = Column(Float, nullable=False, default=0, server_default=text('0'))
    effective_double_chance_pct = Column(Float, nullable=False, default=0, server_default=text('0'))
    effective_stamina_bonus_pct = Column(Float, nullable=False, default=0, server_default=text('0'))
    stamina_paid = Column(Integer, nullable=False)
    status = Column(
        Enum(
            'active',
            'completed',
            'cancelled',
            'interrupted_by_battle',
            'inventory_full',
            name='gathering_session_status',
        ),
        nullable=False,
        default='active',
        server_default=text("'active'"),
    )
    finished_at = Column(TIMESTAMP, nullable=True)
    result_quantity = Column(Integer, nullable=True)
    xp_awarded = Column(Integer, nullable=True)

    node = relationship('GatheringNode', back_populates='sessions')

    __table_args__ = (
        Index('ix_gathering_sessions_character', 'character_id'),
        Index('ix_gathering_sessions_node', 'node_id'),
        Index('ix_gathering_sessions_status', 'status'),
        Index('ix_gathering_sessions_complete_at', 'complete_at'),
        {'mysql_engine': 'InnoDB'},
    )


class OriginCountry(Base):
    """Справочник происхождения персонажа (FEAT-154).

    Шире, чем игровые страны на карте: сюда входят и неигровые державы.
    ``archive_slug`` — мягкая ссылка на ``archive_articles.slug`` (без FK,
    статьи — контент и могут быть переименованы).

    FEAT-155: связь с игровой картой (``country_id``) и флаг ``is_playable``
    удалены — они дублировали друг друга и могли противоречить. Связь
    происхождения с миром выражается только через ``origin_starting_points``.
    """

    __tablename__ = 'origin_countries'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    summary = Column(Text, nullable=True)
    skitaltsy_attitude = Column(Text, nullable=True)
    emblem_url = Column(String(255), nullable=True)
    map_image_url = Column(String(255), nullable=True)
    archive_slug = Column(String(255), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default='1')
    sort_order = Column(Integer, nullable=False, default=0, server_default='0')

    __table_args__ = (
        UniqueConstraint('name', name='uq_origin_countries_name'),
        Index('ix_origin_countries_active_sort', 'is_active', 'sort_order'),
        {'mysql_engine': 'InnoDB'},
    )


class OriginStartingPoint(Base):
    """Рекомендованные стартовые точки происхождения (FEAT-155).

    Полноценная таблица связи, а не JSON-колонка: обе стороны (``origin_countries``
    и ``Locations``) принадлежат locations-service и лежат в одной БД, поэтому
    внешние ключи технически возможны — в отличие от ``subraces.typical_origin_ids``,
    где связь пересекала границу сервисов.

    ``ON DELETE CASCADE`` с обеих сторон закрывает правило 9 брифа: удалённая
    локация исчезает из набора сама, без «висячих» идентификаторов и без
    фильтрации на чтении.
    """

    __tablename__ = 'origin_starting_points'

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    origin_id = Column(
        BigInteger,
        ForeignKey('origin_countries.id', ondelete='CASCADE'),
        nullable=False,
    )
    location_id = Column(
        BigInteger,
        ForeignKey('Locations.id', ondelete='CASCADE'),
        nullable=False,
    )
    sort_order = Column(Integer, nullable=False, default=0, server_default='0')

    __table_args__ = (
        UniqueConstraint('origin_id', 'location_id', name='uq_origin_starting_point'),
        Index('ix_origin_starting_points_origin', 'origin_id', 'sort_order'),
        Index('ix_origin_starting_points_location', 'location_id'),
        {'mysql_engine': 'InnoDB'},
    )


class PostDraft(Base):
    """Черновик ролевого поста — пара «персонаж + локация» (FEAT-156).

    ``content`` — ``MEDIUMTEXT``, а не ``TEXT``: ``TEXT`` вмещает 64 КБ, кириллица
    в ``utf8mb4`` стоит 2 байта на символ, плюс разметка TipTap. Длинный пост
    упёрся бы в потолок и молча обрезался — ровно тот баг, ради которого фича и
    делается.

    ``active`` — намеренно nullable-флаг, а не boolean. MySQL не умеет частично
    уникальные индексы, но считает ``NULL`` различными внутри UNIQUE-ключа,
    поэтому ``UNIQUE (character_id, location_id, active)`` даёт ровно один живой
    черновик на пару «персонаж + локация» и при этом не ограничивает число
    архивных строк. Это гарантия на уровне БД против гонки «две вкладки сразу».
    Код пишет только ``1`` или ``NULL``, никогда ``0``.

    FK только на ``Locations.id`` — внешних ключей в таблицы чужих сервисов в
    этом сервисе нет; очистка по персонажу делается admin-эндпоинтом (см. 3.12).
    """

    __tablename__ = "post_drafts"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    location_id = Column(
        BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False
    )
    content = Column(MEDIUMTEXT, nullable=False)
    # 1 = живой черновик локации; NULL = архивная строка (вытесненная или отправленная)
    active = Column(TINYINT, nullable=True)
    # NOT NULL => этот текст стал настоящим постом («дописанный» из брифа)
    sent_at = Column(TIMESTAMP, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    # Проставляется явно в crud (datetime.now(timezone.utc)), без MySQL ON UPDATE —
    # чтобы порядок вытеснения был детерминированным и тестируемым.
    updated_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            'character_id', 'location_id', 'active', name='uq_post_drafts_active'
        ),
        Index('idx_post_drafts_char_updated', 'character_id', 'updated_at'),
        {'mysql_engine': 'InnoDB'},
    )

    # Производные флаги для Pydantic-схем (orm_mode читает их как обычные атрибуты).
    @property
    def is_sent(self) -> bool:
        """Текст стал настоящим постом («дописанный» из брифа)."""
        return self.sent_at is not None

    @property
    def is_active(self) -> bool:
        """Это живой черновик своей локации, а не архивная строка."""
        return self.active == 1


# ---------------------------------------------------------------------------
# Эпизоды (FEAT-179): игроки ведут свои истории вне основного мира. Раздел со
# своими локациями, участниками и мини-ролями; посты пишутся от мини-ролей и
# ничего не дают основному персонажу.
# ---------------------------------------------------------------------------

class Episode(Base):
    __tablename__ = "episodes"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    owner_user_id = Column(Integer, nullable=False)
    category = Column(Enum('world', 'separate', name='episode_category'), nullable=False)
    title = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    # Only members (and the top admin role) open a private episode.
    is_private = Column(Boolean, nullable=False, default=False, server_default="0")
    # Hidden by staff: seen by its members and staff only.
    is_hidden = Column(Boolean, nullable=False, default=False, server_default="0")
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_episodes_owner', 'owner_user_id'),
    )


class EpisodeMember(Base):
    __tablename__ = "episode_members"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    episode_id = Column(BigInteger, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, nullable=False)
    role = Column(Enum('owner', 'master', 'player', name='episode_member_role'), nullable=False, default='player')
    joined_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('episode_id', 'user_id', name='uq_episode_member'),
        Index('ix_episode_members_user', 'user_id'),
    )


class EpisodeRole(Base):
    """A mini-role: a slot the owner or a master gives a member; its holder
    names and dresses it. A role that already wrote posts is archived instead
    of deleted, so its posts keep their author."""
    __tablename__ = "episode_roles"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    episode_id = Column(BigInteger, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, nullable=False)
    name = Column(String(100), nullable=False)
    avatar_url = Column(String(512), nullable=True)
    description = Column(Text, nullable=True)
    archived = Column(Boolean, nullable=False, default=False, server_default="0")
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_episode_roles_episode', 'episode_id'),
    )


class EpisodeLocation(Base):
    __tablename__ = "episode_locations"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    episode_id = Column(BigInteger, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_episode_locations_episode', 'episode_id'),
    )


class EpisodePost(Base):
    __tablename__ = "episode_posts"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey("episode_locations.id", ondelete="CASCADE"), nullable=False)
    role_id = Column(BigInteger, ForeignKey("episode_roles.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, nullable=False)
    content = Column(MEDIUMTEXT, nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    edited_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        Index('ix_episode_posts_location', 'location_id', 'id'),
    )


class EpisodePostLike(Base):
    __tablename__ = "episode_post_likes"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    post_id = Column(BigInteger, ForeignKey("episode_posts.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'user_id', name='uq_episode_post_like'),
    )


class EpisodeJoinRequest(Base):
    __tablename__ = "episode_join_requests"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    episode_id = Column(BigInteger, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, nullable=False)
    message = Column(String(500), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('episode_id', 'user_id', name='uq_episode_join_request'),
    )


# ---------------------------------------------------------------------------
# Дома игроков (FEAT-180). Админ размечает участки в городских локациях; на
# участке стоит готовый дом из комнат-шаблонов. Персонаж покупает его за золото,
# вписывает жильцов и даёт им доступ к комнатам и кладовой. Комнаты — ролевые
# локации со своими постами (опыт как за обычный пост, в ленту не попадают).
# Вещи кладовой лежат в inventory-service (`house_storage`).
# ---------------------------------------------------------------------------

# Stage 6a: the generic workshop gave way to profession rooms (forge ... study),
# plus a cellar, a garden, a greenhouse, an apiary and a bath.
# Stage 6b: library, shrine, trophy hall, guest room, return circle.
HOUSE_ROOM_TYPES = ('hall', 'bedroom', 'storage', 'cellar', 'garden', 'greenhouse', 'apiary', 'bath',
                    'forge', 'alchemy_lab', 'kitchen', 'jewelry', 'enchanting', 'study',
                    'library', 'shrine', 'trophy_hall', 'guest_room', 'return_circle')
# Stage 5: a plot's plan is a grid on up to four layers, switched between.
HOUSE_LAYERS = ('floor1', 'floor2', 'basement', 'yard')


class HousePlot(Base):
    __tablename__ = "house_plots"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    # Region of the location, kept for the region map's markers.
    region_id = Column(BigInteger, nullable=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    price = Column(Integer, nullable=False)
    # Stage 5: the plan's grid (the same size on every layer) and the price of
    # one extension cell the owner may add.
    grid_w = Column(Integer, nullable=False, default=3, server_default="3")
    grid_h = Column(Integer, nullable=False, default=1, server_default="1")
    extension_price = Column(Integer, nullable=True)
    # ready: sold with the template rooms; empty: land only, the owner builds rooms.
    kind = Column(Enum('ready', 'empty', name='house_plot_kind'), nullable=False, default='ready',
                  server_default='ready')
    map_x = Column(Float, nullable=True)
    map_y = Column(Float, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    # FEAT-197: reputation tier needed to buy (or buy back) the house on this plot; NULL = no gate
    min_reputation_tier = Column(String(20), nullable=True)

    __table_args__ = (
        Index('ix_house_plots_location', 'location_id'),
        Index('ix_house_plots_region', 'region_id'),
    )


class HousePlotRoom(Base):
    """A room the house on a plot comes with; copied into `house_rooms` on purchase."""
    __tablename__ = "house_plot_rooms"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    plot_id = Column(BigInteger, ForeignKey("house_plots.id", ondelete="CASCADE"), nullable=False)
    room_type = Column(Enum(*HOUSE_ROOM_TYPES, name='house_room_type'), nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    cell_id = Column(BigInteger, ForeignKey("house_plot_cells.id", ondelete="CASCADE"), nullable=True)


class HousePlotLayer(Base):
    """A layer of the plot's plan; with an unlock price the owner buys it first (a second floor)."""
    __tablename__ = "house_plot_layers"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    plot_id = Column(BigInteger, ForeignKey("house_plots.id", ondelete="CASCADE"), nullable=False)
    layer = Column(Enum(*HOUSE_LAYERS, name='house_layer'), nullable=False)
    unlock_price = Column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint('plot_id', 'layer', name='uq_house_plot_layer'),
    )


class HousePlotCell(Base):
    """A place on the plan where one room stands. 'extension' cells are bought first.
    `allowed_types` (comma separated) narrows what the layer allows there."""
    __tablename__ = "house_plot_cells"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    plot_id = Column(BigInteger, ForeignKey("house_plots.id", ondelete="CASCADE"), nullable=False)
    layer = Column(Enum(*HOUSE_LAYERS, name='house_layer'), nullable=False)
    x = Column(Integer, nullable=False)
    y = Column(Integer, nullable=False)
    kind = Column(Enum('open', 'extension', name='house_cell_kind'), nullable=False, default='open',
                  server_default='open')
    allowed_types = Column(String(255), nullable=True)

    __table_args__ = (
        UniqueConstraint('plot_id', 'layer', 'x', 'y', name='uq_house_plot_cell'),
    )


class House(Base):
    __tablename__ = "houses"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # One house per plot; a plot with a house cannot be deleted. A seized house
    # leaves its plot (plot_id NULL, the plot sells again) and stays as an archive.
    plot_id = Column(BigInteger, ForeignKey("house_plots.id"), nullable=True, unique=True)
    owner_character_id = Column(Integer, nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    purchased_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    # Stage 4. active / frozen (a season's tax unpaid) / seized (archived).
    status = Column(Enum('active', 'frozen', 'seized', name='house_status'), nullable=False,
                    default='active', server_default='active')
    # Last tax period (game season + its transition, 49 real days) that is paid.
    tax_paid_through = Column(Integer, nullable=True)
    heir_character_id = Column(Integer, nullable=True)
    sale_price = Column(Integer, nullable=True)
    listed_at = Column(TIMESTAMP, nullable=True)
    former_plot_id = Column(BigInteger, nullable=True)
    seized_at = Column(TIMESTAMP, nullable=True)
    seized_reason = Column(String(20), nullable=True)

    __table_args__ = (
        Index('ix_houses_owner', 'owner_character_id'),
    )


class HouseVoucher(Base):
    """FEAT-205: a right to a free house (kind ready) / free empty plot (kind empty) in a location.

    Granted by character-service as a faction rank reward (idempotent by `source_key`); the player claims
    it on any free plot of that kind in that location (`POST /locations/houses/plots/{id}/claim`)."""
    __tablename__ = "house_vouchers"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(10), nullable=False)
    source_key = Column(String(120), nullable=False, unique=True)
    source_text = Column(String(255), nullable=True)
    status = Column(String(10), nullable=False, default="unclaimed", server_default="unclaimed")
    claimed_house_id = Column(BigInteger, nullable=True)
    claimed_at = Column(DateTime, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_house_vouchers_character', 'character_id'),
        Index('ix_house_vouchers_location', 'location_id'),
    )


class HouseRoom(Base):
    __tablename__ = "house_rooms"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    house_id = Column(BigInteger, ForeignKey("houses.id", ondelete="CASCADE"), nullable=False)
    room_type = Column(Enum(*HOUSE_ROOM_TYPES, name='house_room_type'), nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(String(512), nullable=True)
    # Open: anyone reads its posts. Writing is always for the owner and residents let in.
    is_open = Column(Boolean, nullable=False, default=False, server_default="0")
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    # Stage 2: 0 while being built for the first time, then 1..3. An upgrade (or
    # the first build) finishes by itself once upgrade_complete_at has passed.
    level = Column(Integer, nullable=False, default=1, server_default="1")
    upgrade_to_level = Column(Integer, nullable=True)
    upgrade_complete_at = Column(TIMESTAMP, nullable=True)
    # A workshop's profession (inventory-service `professions.id`); only that profession gets its bonus.
    workshop_profession_id = Column(Integer, nullable=True)
    # Stage 5: where on the plan it stands (NULL once the admin removed the place).
    cell_id = Column(BigInteger, ForeignKey("house_plot_cells.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        Index('ix_house_rooms_house', 'house_id'),
        UniqueConstraint('house_id', 'cell_id', name='uq_house_room_cell'),
    )


class HouseLayerUnlock(Base):
    __tablename__ = "house_layer_unlocks"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    house_id = Column(BigInteger, ForeignKey("houses.id", ondelete="CASCADE"), nullable=False)
    layer = Column(Enum(*HOUSE_LAYERS, name='house_layer'), nullable=False)

    __table_args__ = (
        UniqueConstraint('house_id', 'layer', name='uq_house_layer_unlock'),
    )


class HouseCellUnlock(Base):
    __tablename__ = "house_cell_unlocks"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    house_id = Column(BigInteger, ForeignKey("houses.id", ondelete="CASCADE"), nullable=False)
    cell_id = Column(BigInteger, ForeignKey("house_plot_cells.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        UniqueConstraint('house_id', 'cell_id', name='uq_house_cell_unlock'),
    )


class HouseResident(Base):
    __tablename__ = "house_residents"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    house_id = Column(BigInteger, ForeignKey("houses.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    can_take = Column(Boolean, nullable=False, default=False, server_default="0")
    can_put = Column(Boolean, nullable=False, default=True, server_default="1")
    added_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('house_id', 'character_id', name='uq_house_resident'),
        Index('ix_house_residents_character', 'character_id'),
    )


class HouseResidentRoom(Base):
    """A room a resident may enter and write in."""
    __tablename__ = "house_resident_rooms"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    resident_id = Column(BigInteger, ForeignKey("house_residents.id", ondelete="CASCADE"), nullable=False)
    room_id = Column(BigInteger, ForeignKey("house_rooms.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        UniqueConstraint('resident_id', 'room_id', name='uq_house_resident_room'),
    )


class HousePost(Base):
    __tablename__ = "house_posts"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("house_rooms.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    content = Column(MEDIUMTEXT, nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    edited_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        Index('ix_house_posts_room', 'room_id', 'id'),
    )


class HouseBuildCost(Base):
    """What building a room of a type up to a level costs (set by admins)."""
    __tablename__ = "house_build_costs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    room_type = Column(Enum(*HOUSE_ROOM_TYPES, name='house_room_type'), nullable=False)
    level = Column(Integer, nullable=False)
    gold = Column(Integer, nullable=False, default=0, server_default="0")
    build_hours = Column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (
        UniqueConstraint('room_type', 'level', name='uq_house_build_cost'),
    )


class HouseBuildCostItem(Base):
    """A material (inventory-service `items.id`) a build step takes from the bag."""
    __tablename__ = "house_build_cost_items"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    cost_id = Column(BigInteger, ForeignKey("house_build_costs.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(Integer, nullable=False)
    quantity = Column(Integer, nullable=False)


class HouseFurniture(Base):
    """A piece of furniture (inventory-service `items.id`, item_type 'furniture')
    standing in a room. Rooms holding furniture cannot be pulled down, so the
    FK has no cascade: furniture never disappears with a room."""
    __tablename__ = "house_furniture"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("house_rooms.id"), nullable=False)
    item_id = Column(Integer, nullable=False)
    placed_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_house_furniture_room', 'room_id'),
    )


class HouseSettings(Base):
    """Singleton (id 1): the tax rates admins set."""
    __tablename__ = "house_settings"

    id = Column(Integer, primary_key=True)
    tax_price_pct = Column(Float, nullable=False, default=5.0, server_default="5")
    tax_per_room_level = Column(Integer, nullable=False, default=50, server_default="50")


class HouseGardenBed(Base):
    """A planted bed of a garden, greenhouse or apiary (stage 6a). The seed's
    result, quantity and herbalism experience are copied in at planting, so a
    seed changed later by admins does not change what grows."""
    __tablename__ = "house_garden_beds"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("house_rooms.id", ondelete="CASCADE"), nullable=False)
    bed_no = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)
    seed_item_id = Column(Integer, nullable=False)
    result_item_id = Column(Integer, nullable=False)
    result_quantity = Column(Integer, nullable=False)
    herbalism_xp = Column(Integer, nullable=False, default=0, server_default="0")
    planted_at = Column(TIMESTAMP, nullable=False)
    ready_at = Column(TIMESTAMP, nullable=False)

    __table_args__ = (
        UniqueConstraint('room_id', 'bed_no', name='uq_house_garden_bed'),
    )


class HouseBathUse(Base):
    """When a character last bathed in any house's bath (one bath per 24 h)."""
    __tablename__ = "house_bath_uses"

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    last_at = Column(TIMESTAMP, nullable=False)


class HouseBuff(Base):
    """A house blessing of a character (stage 6b): a library's bonus to all character
    experience, or a shrine's blessing (gathering experience, rest, post experience).
    One row per source; an expired row means nothing (inventory-service and
    attributes-service read it with `expires_at` in the future)."""
    __tablename__ = "house_buffs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    source = Column(Enum('library', 'shrine', name='house_buff_source'), nullable=False)
    kind = Column(Enum('character_xp', 'gathering_xp', 'regen', 'post_xp', name='house_buff_kind'), nullable=False)
    value = Column(Float, nullable=False)
    expires_at = Column(TIMESTAMP, nullable=False)

    __table_args__ = (
        UniqueConstraint('character_id', 'source', name='uq_house_buff'),
    )


class HouseShrineUse(Base):
    """When a character last prayed in any house's shrine (once per 24 h)."""
    __tablename__ = "house_shrine_uses"

    character_id = Column(Integer, primary_key=True, autoincrement=False)
    last_at = Column(TIMESTAMP, nullable=False)


class HouseGuest(Base):
    """A character the owner invited as a guest (stage 6b): it may enter the guest
    rooms of the house and sleep there, nothing else."""
    __tablename__ = "house_guests"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    house_id = Column(BigInteger, ForeignKey("houses.id", ondelete="CASCADE"), nullable=False)
    character_id = Column(Integer, nullable=False)
    invited_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('house_id', 'character_id', name='uq_house_guest'),
        Index('ix_house_guests_character', 'character_id'),
    )


class WorldQuestState(Base):
    """FEAT-227: the world state of a world quest — open -> reserved (a turn-in is in flight; TTL 120 s) ->
    closed (``closed_by`` turn_in | target_gone | admin) with the winner / ending snapshot. The PK doubles as the
    index of ``fk_wqs_quest``."""
    __tablename__ = 'world_quest_states'
    __table_args__ = (
        Index('ix_wqs_status', 'status'),
    )

    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_wqs_quest'),
                      primary_key=True, autoincrement=False)
    status = Column(String(10), nullable=False, default='open', server_default=text("'open'"))
    reserved_cq_id = Column(BigInteger, nullable=True)
    reserved_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    closed_by = Column(String(12), nullable=True)
    winner_character_id = Column(Integer, nullable=True)
    winner_character_quest_id = Column(BigInteger, nullable=True)
    winner_party_run_id = Column(BigInteger, nullable=True)  # no FK (history)
    ending_stage_id = Column(BigInteger, nullable=True)
    ending_title = Column(String(100), nullable=True)


class WorldEvent(Base):
    """FEAT-227: the append-only world chronicle (future newspaper) — world_quest_closed | world_quest_reset |
    unique_mob_killed | unique_mob_reset. Idempotent by ``source_key``; no FKs (it outlives quests / mobs)."""
    __tablename__ = 'world_events'
    __table_args__ = (
        UniqueConstraint('source_key', name='uq_world_events_source'),
        Index('ix_we_created', 'created_at'),
        Index('ix_we_type_created', 'event_type', 'created_at'),
        Index('ix_we_quest', 'quest_id'),
        Index('ix_we_mob', 'mob_template_id'),
        Index('ix_we_staff_notified', 'staff_notified_at'),  # FEAT-231
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    event_type = Column(String(30), nullable=False)
    source_key = Column(String(128), nullable=False)
    quest_id = Column(BigInteger, nullable=True)
    quest_title = Column(String(255), nullable=True)
    mob_template_id = Column(Integer, nullable=True)
    mob_name = Column(String(100), nullable=True)
    character_id = Column(Integer, nullable=True)
    character_name = Column(String(255), nullable=True)
    participant_ids = Column(JSON, nullable=True)
    party_run_id = Column(BigInteger, nullable=True)
    ending_stage_id = Column(BigInteger, nullable=True)
    ending_title = Column(String(100), nullable=True)
    location_id = Column(BigInteger, nullable=True)
    closed_by = Column(String(12), nullable=True)
    actor_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)
    # FEAT-231: when admins / moderators were alerted about this event (the claim of `world_alerts`; NULL = pending;
    # resets are never alerted). Rows older than the feature were stamped by migration 077.
    staff_notified_at = Column(DateTime, nullable=True)


class QuestAttentionAck(Base):
    """FEAT-231: the admin's mark on a «Требует внимания» item (``quest_attention.py``). ``item_key`` is the item's
    stable key, which embeds the fact (closure time, reason hash, …) — a changed fact is a new key, i.e. a new item.
    status accepted («Принято») | in_progress («В работе») | open (reopened, keeps the note). ``resolved_at`` = the
    whole-world computation no longer produced the key; if it comes back the item reads as new again. No FKs."""
    __tablename__ = 'quest_attention_acks'
    __table_args__ = (
        UniqueConstraint('item_key', name='uq_quest_attention_acks_key'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    item_key = Column(String(191), nullable=False)
    status = Column(String(12), nullable=False)
    note = Column(String(2000), nullable=True)
    region_id = Column(BigInteger, nullable=True)
    updated_by_user_id = Column(Integer, nullable=True)
    updated_at = Column(DateTime, nullable=False)
    resolved_at = Column(DateTime, nullable=True)


class QuestAdminNote(Base):
    """FEAT-231: a free-form admin note of a quest (region quest page). The PK doubles as the FK index."""
    __tablename__ = 'quest_admin_notes'

    quest_id = Column(BigInteger, ForeignKey('quests.id', ondelete='CASCADE', name='fk_qan_quest'),
                      primary_key=True, autoincrement=False)
    note = Column(Text, nullable=False)
    updated_by_user_id = Column(Integer, nullable=True)
    updated_at = Column(DateTime, nullable=False)


# --- FEAT-246: NPCs reply to posts themselves (AI replies) -------------------------------------------------
# No FKs on purpose (posts are hard-deleted; rows stay for audit) — same convention as ``post_skill_uses``.

class PostNpcPurpose(Base):
    """FEAT-246: the gate sub-choice «цель обращения» — what the author wants from an NPC addressed with the
    ``npc_dialogue`` gate. Immutable after publication; advisory only (never authorization)."""
    __tablename__ = "post_npc_purposes"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    post_id = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)
    npc_id = Column(Integer, nullable=False)
    purpose = Column(String(20), nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint('post_id', 'npc_id', name='uq_pnp_post_npc'),
    )


class PostQuestChoice(Base):
    """FEAT-257 (migration 091): the quest decision a post made («Решение: <житель>»), one row per post.

    Written inside the post's own commit. ``option_text`` is private (the author only); ``answer_*`` / ``action_*``
    are a snapshot of the answer node, so a later tree save cannot lose a gift.
    action_state: none | pending (a gift still owed, retried by the sweep) | manual (a button) | done | failed.
    reaction_state: pending | ai | ready | none — the once-only claim of the NPC's public answer
    (``reaction_post_id``). No FKs (posts are hard-deleted; the row outlives them)."""
    __tablename__ = "post_quest_choices"
    __table_args__ = (
        Index('ix_pqc_char_npc', 'character_id', 'npc_id', 'created_at'),
        Index('ix_pqc_reaction', 'reaction_state', 'created_at'),
        Index('ix_pqc_action', 'action_state', 'action_next_at'),
    )

    post_id = Column(Integer, primary_key=True, autoincrement=False)
    character_id = Column(Integer, nullable=False)
    npc_id = Column(Integer, nullable=False)
    quest_id = Column(BigInteger, nullable=False)
    character_quest_id = Column(BigInteger, nullable=False)
    effect = Column(String(20), nullable=False)          # quest_set_stage | quest_fail
    from_stage_id = Column(BigInteger, nullable=True)
    to_stage_id = Column(BigInteger, nullable=True)
    option_text = Column(String(500), nullable=False)
    answer_text = Column(Text, nullable=True)
    answer_claim_key = Column(CLAIM_KEY_TYPE, nullable=True)
    action_type = Column(String(30), nullable=True)
    action_data = Column(JSON(none_as_null=True), nullable=True)
    action_state = Column(String(10), nullable=False)
    action_attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    action_next_at = Column(DateTime, nullable=True)
    reaction_state = Column(String(10), nullable=False)
    reaction_post_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)


class NpcAiReply(Base):
    """FEAT-246: one row per (source post, NPC) — the claim of the background pipeline, its result
    (``reply_post_id``, buttons snapshot, offered quest), spend log and audit for complaints.
    status: 'pending' | 'done' | 'failed' | 'skipped'."""
    __tablename__ = "npc_ai_replies"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    source_post_id = Column(Integer, nullable=False)
    npc_id = Column(Integer, nullable=False)
    character_id = Column(Integer, nullable=False)          # the addressing character
    user_id = Column(Integer, nullable=True)
    location_id = Column(BigInteger, nullable=False)
    purpose = Column(String(20), nullable=False)
    status = Column(String(10), nullable=False)
    reason = Column(String(255), nullable=True)
    reply_post_id = Column(Integer, nullable=True)
    offered_quest_id = Column(Integer, nullable=True)
    actions = Column(JSON, nullable=True)                   # [{key, label}] snapshot, chosen purpose first
    dialogue_node_id = Column(Integer, nullable=True)       # stage-2 forks; always NULL in the pilot
    model = Column(String(40), nullable=True)
    input_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    output_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    cache_read_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    cache_write_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    cost_usd = Column(Numeric(10, 6), nullable=False, default=0, server_default="0")
    retried = Column(String(120), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    finished_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        UniqueConstraint('source_post_id', 'npc_id', name='uq_nair_src_npc'),
        Index('ix_nair_reply_post', 'reply_post_id'),
        Index('ix_nair_char_npc', 'character_id', 'npc_id', 'id'),  # FEAT-257: the pair's newest reply
        Index('ix_nair_npc_created', 'npc_id', 'created_at'),
        Index('ix_nair_created', 'created_at'),
    )


class NpcAiMemory(Base):
    """FEAT-246: the NPC's note about one character (first person of the NPC, tone only).
    ``updated_by_user_id`` NULL = written by the AI, otherwise edited by an admin."""
    __tablename__ = "npc_ai_memories"

    id = Column(Integer, primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    npc_id = Column(Integer, nullable=False)
    note = Column(Text, nullable=False)
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False)
    updated_by_user_id = Column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint('character_id', 'npc_id', name='uq_naim_char_npc'),
        Index('ix_naim_npc', 'npc_id'),
    )


class NpcAiSettings(Base):
    """FEAT-246: singleton (id 1) — master switch, monthly spend fuse and model of the AI replies."""
    __tablename__ = "npc_ai_settings"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=True, server_default=text('1'))
    monthly_limit_usd = Column(Numeric(8, 2), nullable=False, default=25, server_default="25.00")
    model = Column(String(40), nullable=False, default='claude-haiku-5-5', server_default='claude-haiku-5-5')
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=True)
    # FEAT-247 (migration 085): admin-edited style rules / reference replies; NULL = the default from code
    style_text = Column(Text, nullable=True)
    reply_examples = Column(Text, nullable=True)


class NpcAiSpend(Base):
    """FEAT-246: monthly spend counter (UTC ``YYYY-MM``), incremented atomically per API call."""
    __tablename__ = "npc_ai_spend"

    month = Column(CHAR(7), primary_key=True)
    usd = Column(Numeric(10, 6), nullable=False, default=0, server_default="0")
    calls = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=True)


class LocationMovement(Base):
    """FEAT-250 (migration 087): one line of the movement feed. A walk writes a ``leave`` row at the old location
    (``other_location_id`` = where to) and an ``arrive`` row at the new one (= where from); exotic kinds have no
    direction. Written only by ``movement_feed.record_batch`` (character-service reports moves after its commit);
    rows older than ``movement_feed.RETENTION_DAYS`` are deleted on write."""
    __tablename__ = "location_movements"

    id = Column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True)
    location_id = Column(BigInteger, ForeignKey("Locations.id", ondelete="CASCADE", name="fk_lm_location"),
                         nullable=False)
    character_id = Column(Integer, nullable=False)
    direction = Column(String(8), nullable=False)    # 'arrive' | 'leave'
    kind = Column(String(16), nullable=False)        # 'walk' | 'teleport' | 'jail' | 'flee' | 'eject' | 'ashore' | 'appear'
    other_location_id = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, nullable=False)

    __table_args__ = (
        Index('ix_lm_location_created', 'location_id', 'created_at'),
        Index('ix_lm_created', 'created_at'),
    )


class NpcFateEvent(Base):
    """FEAT-252 (migration 088): one fired «судьба жителя» — outbox, admin queue and audit in one row.

    Recorded in the turn-in transaction (``INSERT IGNORE`` on ``fate_key`` = ``q{quest_id}:n{npc_id}``: once per
    world, the first completion wins). status: pending (waits for the admin) -> queued -> applying -> applied |
    failed; pending / failed -> rejected. ``rule`` is the rule snapshot at turn-in, ``before_state`` the NPC state
    character-service returned before the change (manual undo). No FKs: the audit outlives quests and NPCs."""
    __tablename__ = "npc_fate_events"
    __table_args__ = (
        UniqueConstraint('fate_key', name='uq_npc_fate_events_key'),
        Index('ix_nfe_status', 'status', 'created_at'),
        Index('ix_nfe_npc', 'npc_id'),
        Index('ix_nfe_staff', 'staff_notified_at'),
    )

    id = Column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True)
    fate_key = Column(String(64), nullable=False)
    quest_id = Column(BigInteger, nullable=True)
    quest_title = Column(String(255), nullable=False)
    stage_id = Column(BigInteger, nullable=True)
    ending_title = Column(String(100), nullable=True)
    character_quest_id = Column(BigInteger, nullable=True)
    character_id = Column(Integer, nullable=True)
    character_name = Column(String(255), nullable=True)
    npc_id = Column(Integer, nullable=False)
    npc_name = Column(String(255), nullable=True)
    rule = Column(JSON, nullable=False)
    mode = Column(String(8), nullable=False)          # 'confirm' | 'auto'
    status = Column(String(12), nullable=False)       # pending | queued | applying | applied | rejected | failed
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    last_error = Column(String(255), nullable=True)
    before_state = Column(JSON, nullable=True)
    decided_by_user_id = Column(Integer, nullable=True)
    decision_note = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False)
    decided_at = Column(DateTime, nullable=True)
    applied_at = Column(DateTime, nullable=True)
    claimed_at = Column(DateTime, nullable=True)
    staff_notified_at = Column(DateTime, nullable=True)


class NpcAiPinnedFact(Base):
    """FEAT-252 (migration 088): a durable line of the NPC's memory about one character («Теперь он мой супруг»).
    The AI's note rewrite (``npc_ai_memories``) never touches it; it goes into the reply context as a fact about the
    player. Written by a quest fate (``source`` 'quest', every completion of that character — not once per world;
    the same line twice is one row via ``fact_hash``) or by an admin (``source`` 'admin'). No FKs."""
    __tablename__ = "npc_ai_pinned_facts"
    __table_args__ = (
        UniqueConstraint('character_id', 'npc_id', 'fact_hash', name='uq_naipf_char_npc_hash'),
        Index('ix_naipf_npc', 'npc_id'),
    )

    id = Column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True)
    character_id = Column(Integer, nullable=False)
    npc_id = Column(Integer, nullable=False)
    fact = Column(String(300), nullable=False)
    fact_hash = Column(CHAR(40), nullable=False)     # sha1 of the fact text (dedup)
    source = Column(String(8), nullable=False)       # 'quest' | 'admin' | 'choice' (FEAT-257)
    quest_id = Column(BigInteger, nullable=True)
    stage_id = Column(BigInteger, nullable=True)
    created_by_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)


class NpcKnowledgeTopic(Base):
    """FEAT-261 (migration 094): the directory of crafts (``kind`` 'craft') and lore organisations ('organization')
    an NPC can be tagged with. Not factions (a player mechanic)."""
    __tablename__ = "npc_knowledge_topics"
    __table_args__ = (UniqueConstraint('kind', 'name', name='uq_nkt_kind_name'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(12), nullable=False)
    name = Column(String(100), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at = Column(DateTime, nullable=False)


class NpcKnowledgeCard(Base):
    """FEAT-261 (migration 094): a short text an AI resident knows — layer world (target 0) / country / region /
    craft / organisation (``target_id`` = Countries.id / Regions.id / topic id; no polymorphic FK, a card of a gone
    target is ignored). Only approved cards reach the AI; ``title`` is an admin label (never sent)."""
    __tablename__ = "npc_knowledge_cards"
    __table_args__ = (
        UniqueConstraint('layer', 'target_id', 'title', name='uq_nkc_target_title'),
        Index('ix_nkc_pick', 'layer', 'target_id', 'approved'),
    )

    id = Column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True)
    layer = Column(String(12), nullable=False)
    target_id = Column(BigInteger, nullable=False, default=0, server_default=text("0"))
    title = Column(String(100), nullable=False)
    text = Column(String(800), nullable=False)  # shadows sqlalchemy.text below: string server defaults
    source_note = Column(Text, nullable=True)
    approved = Column(Boolean, nullable=False, default=False, server_default="0")
    approved_by_user_id = Column(Integer, nullable=True)
    approved_at = Column(DateTime, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    updated_by_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class NpcKnowledgeTag(Base):
    """FEAT-261 (migration 094): an NPC's craft (≤1) / organisation (≤3) — ``npc_id`` = characters.id (no FK)."""
    __tablename__ = "npc_knowledge_tags"
    __table_args__ = (Index('ix_nktag_topic', 'topic_id'),)

    npc_id = Column(Integer, primary_key=True, autoincrement=False)
    topic_id = Column(Integer, ForeignKey('npc_knowledge_topics.id', ondelete="CASCADE", name='fk_nktag_topic'),
                      primary_key=True, autoincrement=False)


class QuestEscort(Base):
    """FEAT-253 (migration 089): one attempt of an ``escort_npc`` objective («Сопроводить жителя»).

    ``leader_character_id`` leads (party: the party's leader at start), the NPC follows him through
    ``characters.npc_follow_character_id`` (character-service). status: starting -> active -> arrived | failed |
    released. ``active_slot`` (1 while starting / active) + the two unique keys = one leader per NPC and one attempt
    per (character quest, objective) at a time. ``stop_pending`` = the character-service stop call is still owed
    (the sweep retries it). Failures are soft (owner, 20.12): the attempt ends, the NPC goes home, the objective
    may be started again — only the NPC's death fails the quest. No FKs (history)."""
    __tablename__ = "quest_escorts"
    __table_args__ = (
        UniqueConstraint('npc_id', 'active_slot', name='uq_qe_npc_active'),
        UniqueConstraint('character_quest_id', 'objective_id', 'active_slot', name='uq_qe_cq_obj_active'),
        Index('ix_qe_status_deadline', 'status', 'deadline_at'),
        Index('ix_qe_leader', 'leader_character_id', 'status'),
        Index('ix_qe_stop_pending', 'stop_pending'),
        Index('ix_qe_cq', 'character_quest_id'),
    )

    id = Column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True)
    character_quest_id = Column(BigInteger, nullable=False)
    objective_id = Column(BigInteger, nullable=False)
    quest_id = Column(BigInteger, nullable=False)
    party_run_id = Column(BigInteger, nullable=True)
    npc_id = Column(Integer, nullable=False)
    leader_character_id = Column(Integer, nullable=False)
    home_location_id = Column(BigInteger, nullable=True)
    destination_location_id = Column(BigInteger, nullable=False)
    status = Column(String(12), nullable=False)       # starting | active | arrived | failed | released
    end_reason = Column(String(20), nullable=True)
    started_at = Column(DateTime, nullable=False)
    deadline_at = Column(DateTime, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    returned_home = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    stop_pending = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    active_slot = Column(
        SmallInteger().with_variant(TINYINT(), "mysql"),
        Computed("CASE WHEN status IN ('starting', 'active') THEN 1 ELSE NULL END", persisted=True),
        nullable=True,
    )


# --------------------------------------------------------------------------------------------------- FEAT-267

class ConsultantSettings(Base):
    """FEAT-267: singleton (id 1) — the consultant's own switch and the daily question limit per account.
    Model, key and the monthly spend fuse are shared with the AI residents (``npc_ai_settings`` / ``npc_ai_spend``)."""
    __tablename__ = "consultant_settings"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=True, server_default=text('1'))
    daily_limit = Column(Integer, nullable=False, default=3, server_default=text('3'))
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=True)


class ConsultantUsage(Base):
    """FEAT-267: questions used by an account on one Kyiv calendar day. A slot is reserved with a conditional
    ``UPDATE … SET used = used + 1 WHERE used < limit`` before the model call and given back if the call fails."""
    __tablename__ = "consultant_usage"

    user_id = Column(Integer, primary_key=True, autoincrement=False)
    day = Column(Date, primary_key=True)
    used = Column(Integer, nullable=False, default=0, server_default=text('0'))


class ConsultantQuestion(Base):
    """FEAT-267: one question of a player — the Q&A history (status 'done' / 'no_sources') and the spend log
    (tokens / cost of every model call, failed ones included). status: 'pending' | 'done' | 'no_sources' | 'failed'."""
    __tablename__ = "consultant_questions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    day = Column(Date, nullable=False)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=True)
    sources = Column(JSON, nullable=True)                   # [{title, url, kind}]
    status = Column(String(12), nullable=False)
    reason = Column(String(255), nullable=True)
    model = Column(String(40), nullable=True)
    input_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    output_tokens = Column(Integer, nullable=False, default=0, server_default="0")
    cost_usd = Column(Numeric(10, 6), nullable=False, default=0, server_default="0")
    created_at = Column(TIMESTAMP, server_default=func.now(), nullable=False)
    finished_at = Column(TIMESTAMP, nullable=True)

    __table_args__ = (
        Index('ix_consq_user_created', 'user_id', 'created_at'),
    )
