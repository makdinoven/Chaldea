"""FEAT-257: a quest decision made by a post («Решение: <житель>»).

* ``post_quest_choices`` — one row per decision post: the public mark, the author's own text, the snapshot of the
  answer node, the gift outbox (``action_state``) and the once-only claim of the NPC's reaction
  (``reaction_state``). No foreign keys, like the other per-post side tables (posts are hard-deleted).
  ``answer_claim_key`` has the type of ``dialogue_nodes.claim_key`` (ascii_bin on MySQL), so they can be joined.
* ``ix_nair_char_npc`` on ``npc_ai_replies (character_id, npc_id, id)`` — the newest reply of a (character, NPC) pair.

Checks first, so a half-applied run can be repeated. Downgrade drops the index and the table: gifts still
``action_state = 'pending'`` must be delivered before it.

Revision ID: 091_post_quest_choices
Revises: 090_quest_lead_letters
Create Date: 2026-12-21

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = '091_post_quest_choices'
down_revision = '090_quest_lead_letters'
branch_labels = None
depends_on = None

CHOICES = 'post_quest_choices'
REPLIES = 'npc_ai_replies'
REPLIES_INDEX = 'ix_nair_char_npc'
CHOICE_INDEXES = (
    ('ix_pqc_char_npc', ['character_id', 'npc_id', 'created_at']),
    ('ix_pqc_reaction', ['reaction_state', 'created_at']),
    ('ix_pqc_action', ['action_state', 'action_next_at']),
)
CLAIM_KEY_TYPE = sa.CHAR(36).with_variant(mysql.CHAR(36, charset='ascii', collation='ascii_bin'), 'mysql')


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if CHOICES not in _tables(bind):
        op.create_table(
            CHOICES,
            sa.Column('post_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=False),
            sa.Column('character_quest_id', sa.BigInteger(), nullable=False),
            sa.Column('effect', sa.String(20), nullable=False),
            sa.Column('from_stage_id', sa.BigInteger(), nullable=True),
            sa.Column('to_stage_id', sa.BigInteger(), nullable=True),
            sa.Column('option_text', sa.String(500), nullable=False),
            sa.Column('answer_text', sa.Text(), nullable=True),
            sa.Column('answer_claim_key', CLAIM_KEY_TYPE, nullable=True),
            sa.Column('action_type', sa.String(30), nullable=True),
            sa.Column('action_data', sa.JSON(), nullable=True),
            sa.Column('action_state', sa.String(10), nullable=False),
            sa.Column('action_attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('action_next_at', sa.DateTime(), nullable=True),
            sa.Column('reaction_state', sa.String(10), nullable=False),
            sa.Column('reaction_post_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
    existing = _index_names(bind, CHOICES)
    for name, columns in CHOICE_INDEXES:
        if name not in existing:
            op.create_index(name, CHOICES, columns)
    if REPLIES_INDEX not in _index_names(bind, REPLIES):
        op.create_index(REPLIES_INDEX, REPLIES, ['character_id', 'npc_id', 'id'])


def downgrade() -> None:
    bind = op.get_bind()
    if REPLIES_INDEX in _index_names(bind, REPLIES):
        op.drop_index(REPLIES_INDEX, table_name=REPLIES)
    if CHOICES in _tables(bind):
        op.drop_table(CHOICES)
