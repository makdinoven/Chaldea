"""FEAT-261: what AI residents know — knowledge cards by layer and the craft / organisation directory.

* ``npc_knowledge_topics`` — the directory: crafts (``kind`` 'craft') and lore organisations ('organization').
* ``npc_knowledge_cards`` — short approved texts per layer: world (target 0), country, region, craft, organisation
  (``target_id`` = Countries.id / Regions.id / npc_knowledge_topics.id; no polymorphic FK — a card whose target is
  gone is ignored at read time). Only ``approved = 1`` cards reach the AI.
* ``npc_knowledge_tags`` — the craft (≤1) and organisations (≤3) of an NPC (``npc_id`` = characters.id, no FK:
  cross-service table); FK to the topic with ON DELETE CASCADE (its own index, MySQL needs one for the FK).

Acquaintances need no table: they are ``npc_ai_pinned_facts`` rows with an NPC as ``character_id``.

Every step checks first, so a half-applied run can be repeated. Nothing reads the tables until a card is approved
→ no behaviour change on deploy. Downgrade drops the three tables.

Revision ID: 094_npc_knowledge
Revises: 093_quest_npc_secrets
Create Date: 2026-12-22

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = '094_npc_knowledge'
down_revision = '093_quest_npc_secrets'
branch_labels = None
depends_on = None

TOPICS = 'npc_knowledge_topics'
CARDS = 'npc_knowledge_cards'
TAGS = 'npc_knowledge_tags'
INDEXES = (
    (CARDS, 'ix_nkc_pick', ['layer', 'target_id', 'approved']),
    (TAGS, 'ix_nktag_topic', ['topic_id']),
)


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if TOPICS not in _tables(bind):
        op.create_table(
            TOPICS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('kind', sa.String(12), nullable=False),
            sa.Column('name', sa.String(100), nullable=False),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('kind', 'name', name='uq_nkt_kind_name'),
        )
    if CARDS not in _tables(bind):
        op.create_table(
            CARDS,
            sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True,
                      autoincrement=True),
            sa.Column('layer', sa.String(12), nullable=False),
            sa.Column('target_id', sa.BigInteger(), nullable=False, server_default=sa.text('0')),
            sa.Column('title', sa.String(100), nullable=False),
            sa.Column('text', sa.String(800), nullable=False),
            sa.Column('source_note', sa.Text(), nullable=True),
            sa.Column('approved', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('approved_by_user_id', sa.Integer(), nullable=True),
            sa.Column('approved_at', sa.DateTime(), nullable=True),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('updated_by_user_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('layer', 'target_id', 'title', name='uq_nkc_target_title'),
        )
    if TAGS not in _tables(bind):
        op.create_table(
            TAGS,
            sa.Column('npc_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('topic_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.ForeignKeyConstraint(['topic_id'], [f'{TOPICS}.id'], name='fk_nktag_topic', ondelete='CASCADE'),
            sa.Index('ix_nktag_topic', 'topic_id'),
        )
    for table, name, cols in INDEXES:
        if name not in _index_names(bind, table):
            op.create_index(name, table, cols)


def downgrade() -> None:
    bind = op.get_bind()
    for table in (TAGS, CARDS, TOPICS):  # tags first: their FK points at the topics
        if table in _tables(bind):
            op.drop_table(table)
