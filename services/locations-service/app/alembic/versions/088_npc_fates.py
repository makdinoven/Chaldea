"""FEAT-252: «судьба жителя» on quest endings.

* ``quests.npc_fates`` / ``quest_stages.npc_fates`` — JSON rule lists (NULL = none): what happens to an NPC when
  the quest (any completion) / this ending is turned in.
* ``npc_fate_events`` — one fired fate per ``fate_key`` (``q{quest_id}:n{npc_id}``, once per world): the outbox
  the sweep applies, the admin confirmation queue and the audit (``before_state`` for a manual undo). No FKs.
* ``npc_ai_pinned_facts`` — durable lines of an NPC's AI memory about a character (the AI note rewrite never
  touches them); written by a fate (per player, every completion) or by an admin. Unique per
  (character, NPC, sha1 of the line). No FKs.

Every step checks first, so a half-applied run can be repeated. Downgrade drops the table and the columns.

Revision ID: 088_npc_fates
Revises: 087_location_movements
Create Date: 2026-12-20

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '088_npc_fates'
down_revision = '087_location_movements'
branch_labels = None
depends_on = None

EVENTS = 'npc_fate_events'
COLUMN = 'npc_fates'
PINNED = 'npc_ai_pinned_facts'
INDEXES = (
    ('ix_nfe_status', ['status', 'created_at']),
    ('ix_nfe_npc', ['npc_id']),
    ('ix_nfe_staff', ['staff_notified_at']),
)


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _column_names(bind, table) -> set:
    return {c.get('name') for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    for table in ('quests', 'quest_stages'):
        if COLUMN not in _column_names(bind, table):
            op.add_column(table, sa.Column(COLUMN, sa.JSON(), nullable=True))
    if EVENTS not in _tables(bind):
        op.create_table(
            EVENTS,
            sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True,
                      autoincrement=True),
            sa.Column('fate_key', sa.String(64), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=True),
            sa.Column('quest_title', sa.String(255), nullable=False),
            sa.Column('stage_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_title', sa.String(100), nullable=True),
            sa.Column('character_quest_id', sa.BigInteger(), nullable=True),
            sa.Column('character_id', sa.Integer(), nullable=True),
            sa.Column('character_name', sa.String(255), nullable=True),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('npc_name', sa.String(255), nullable=True),
            sa.Column('rule', sa.JSON(), nullable=False),
            sa.Column('mode', sa.String(8), nullable=False),
            sa.Column('status', sa.String(12), nullable=False),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('before_state', sa.JSON(), nullable=True),
            sa.Column('decided_by_user_id', sa.Integer(), nullable=True),
            sa.Column('decision_note', sa.String(500), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('decided_at', sa.DateTime(), nullable=True),
            sa.Column('applied_at', sa.DateTime(), nullable=True),
            sa.Column('claimed_at', sa.DateTime(), nullable=True),
            sa.Column('staff_notified_at', sa.DateTime(), nullable=True),
            sa.UniqueConstraint('fate_key', name='uq_npc_fate_events_key'),
        )
    existing = _index_names(bind, EVENTS)
    for name, cols in INDEXES:
        if name not in existing:
            op.create_index(name, EVENTS, cols)
    if PINNED not in _tables(bind):
        op.create_table(
            PINNED,
            sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True,
                      autoincrement=True),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('fact', sa.String(300), nullable=False),
            sa.Column('fact_hash', sa.CHAR(40), nullable=False),
            sa.Column('source', sa.String(8), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=True),
            sa.Column('stage_id', sa.BigInteger(), nullable=True),
            sa.Column('created_by_user_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('character_id', 'npc_id', 'fact_hash', name='uq_naipf_char_npc_hash'),
        )
    if 'ix_naipf_npc' not in _index_names(bind, PINNED):
        op.create_index('ix_naipf_npc', PINNED, ['npc_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if PINNED in _tables(bind):
        op.drop_table(PINNED)
    if EVENTS in _tables(bind):
        op.drop_table(EVENTS)
    for table in ('quest_stages', 'quests'):
        if COLUMN in _column_names(bind, table):
            op.drop_column(table, COLUMN)
