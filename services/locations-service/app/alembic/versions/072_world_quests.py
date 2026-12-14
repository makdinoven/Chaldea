"""World quests (FEAT-227): the race for a quest that exists once in the world, the world chronicle,
take conditions, per-ending reputation / fame.

* ``quests.is_world`` TINYINT(1) NOT NULL DEFAULT 0 — «единственный в мире» (only ``quest_type = 'standard'``,
  validated by the app);
* ``quests.world_closed_at`` DATETIME NULL — denormalised «closed for the world» marker every listing filters on;
* ``quests.take_conditions`` JSON NULL — all-of condition records gating the take (dialogue-condition kinds);
* ``quest_stages.reward_reputation`` INT NULL / ``reward_fame`` INT NULL — ending-only overrides of the quest's
  reputation / fame reward (NULL = the quest value);
* ``world_quest_states`` — one row per world quest: open -> reserved (a turn-in is in flight, 120 s TTL) ->
  closed (turn_in | target_gone | admin) + winner / ending snapshot. PK ``quest_id`` doubles as the index of
  ``fk_wqs_quest`` (ON DELETE CASCADE);
* ``world_events`` — the append-only world chronicle (world_quest_closed | world_quest_reset | unique_mob_killed |
  unique_mob_reset), idempotent by ``uq_world_events_source``; no FKs (the chronicle outlives quests / mobs).
* ``weekly`` quests need no DDL (``quest_type`` is a VARCHAR).

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.

Downgrade: weekly quests become daily (the old code knows no weekly reset), then the two tables and the five
columns are dropped.

Revision ID: 072_world_quests
Revises: 071_riddle_attempts
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '072_world_quests'
down_revision = '071_riddle_attempts'
branch_labels = None
depends_on = None

QUESTS = 'quests'
STAGES = 'quest_stages'
STATES = 'world_quest_states'
EVENTS = 'world_events'


def _columns(bind, table) -> dict:
    return {c['name']: c for c in inspect(bind).get_columns(table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()

    quest_columns = _columns(bind, QUESTS)
    if 'is_world' not in quest_columns:
        op.add_column(QUESTS, sa.Column('is_world', sa.Boolean(), nullable=False, server_default=sa.text('0')))
    if 'world_closed_at' not in quest_columns:
        op.add_column(QUESTS, sa.Column('world_closed_at', sa.DateTime(), nullable=True))
    if 'take_conditions' not in quest_columns:
        op.add_column(QUESTS, sa.Column('take_conditions', sa.JSON(), nullable=True))

    stage_columns = _columns(bind, STAGES)
    if 'reward_reputation' not in stage_columns:
        op.add_column(STAGES, sa.Column('reward_reputation', sa.Integer(), nullable=True))
    if 'reward_fame' not in stage_columns:
        op.add_column(STAGES, sa.Column('reward_fame', sa.Integer(), nullable=True))

    tables = _tables(bind)
    if STATES not in tables:
        op.create_table(
            STATES,
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_wqs_quest'), primary_key=True,
                      autoincrement=False),
            sa.Column('status', sa.String(10), nullable=False, server_default=sa.text("'open'")),
            sa.Column('reserved_cq_id', sa.BigInteger(), nullable=True),
            sa.Column('reserved_at', sa.DateTime(), nullable=True),
            sa.Column('closed_at', sa.DateTime(), nullable=True),
            sa.Column('closed_by', sa.String(12), nullable=True),
            sa.Column('winner_character_id', sa.Integer(), nullable=True),
            sa.Column('winner_character_quest_id', sa.BigInteger(), nullable=True),
            sa.Column('winner_party_run_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_stage_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_title', sa.String(100), nullable=True),
            sa.Index('ix_wqs_status', 'status'),
        )
    if EVENTS not in tables:
        op.create_table(
            EVENTS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('event_type', sa.String(30), nullable=False),
            sa.Column('source_key', sa.String(128), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=True),
            sa.Column('quest_title', sa.String(255), nullable=True),
            sa.Column('mob_template_id', sa.Integer(), nullable=True),
            sa.Column('mob_name', sa.String(100), nullable=True),
            sa.Column('character_id', sa.Integer(), nullable=True),
            sa.Column('character_name', sa.String(255), nullable=True),
            sa.Column('participant_ids', sa.JSON(), nullable=True),
            sa.Column('party_run_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_stage_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_title', sa.String(100), nullable=True),
            sa.Column('location_id', sa.BigInteger(), nullable=True),
            sa.Column('closed_by', sa.String(12), nullable=True),
            sa.Column('actor_user_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('source_key', name='uq_world_events_source'),
            sa.Index('ix_we_created', 'created_at'),
            sa.Index('ix_we_type_created', 'event_type', 'created_at'),
            sa.Index('ix_we_quest', 'quest_id'),
            sa.Index('ix_we_mob', 'mob_template_id'),
        )


def downgrade() -> None:
    bind = op.get_bind()
    # the old code knows no weekly reset — the nearest it does know
    op.execute(sa.text("UPDATE quests SET quest_type = 'daily' WHERE quest_type = 'weekly'"))

    tables = _tables(bind)
    if EVENTS in tables:
        op.drop_table(EVENTS)
    if STATES in tables:
        op.drop_table(STATES)

    stage_columns = _columns(bind, STAGES)
    for column in ('reward_fame', 'reward_reputation'):
        if column in stage_columns:
            op.drop_column(STAGES, column)
    quest_columns = _columns(bind, QUESTS)
    for column in ('take_conditions', 'world_closed_at', 'is_world'):
        if column in quest_columns:
            op.drop_column(QUESTS, column)
