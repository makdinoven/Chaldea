"""FEAT-249: quest leads («Зацепки») — what a character knows about a quest.

* ``quest_leads`` — one row per (character, quest): knowledge ``heard`` | ``knows``, the memory (giver NPC,
  location, source, stage 2/3 ``source_npc_id`` / ``source_quest_id``) and the player's flags (``pinned``,
  ``hidden_at``). Taken / missed / early / archived are derived at read time, never stored. The unread state:
  ``changed_at`` + ``change_kind`` (new / knows / where / ready / missed) of the last change worth telling.
* ``quest_lead_reads`` — one row per character: ``seen_at`` = when the notebook was last read (unread =
  ``changed_at > seen_at``).

No FK to ``characters`` (owned by character-service, like ``character_quest_discoveries``); ``quest_id`` cascades
from ``quests``. The FK's backing index (``quest_id`` first) is created together with the table, before the FK
constraint is checked. Every step checks the schema first, so a half-applied run can be repeated.
Downgrade drops both tables.

Revision ID: 086_quest_leads
Revises: 085_npc_ai_custom_style
Create Date: 2026-12-19

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '086_quest_leads'
down_revision = '085_npc_ai_custom_style'
branch_labels = None
depends_on = None

LEADS = 'quest_leads'
QUEST_INDEX = 'ix_quest_leads_quest'
QUEST_FK = 'fk_quest_leads_quest'
READS = 'quest_lead_reads'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def _fk_names(bind, table) -> set:
    return {fk.get('name') for fk in inspect(bind).get_foreign_keys(table)}


def _column_names(bind, table) -> set:
    return {c.get('name') for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if LEADS not in _tables(bind):
        op.create_table(
            LEADS,
            sa.Column('character_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('quest_id', sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column('npc_id', sa.Integer(), nullable=True),
            sa.Column('location_id', sa.BigInteger(), nullable=True),
            sa.Column('source', sa.String(16), nullable=False),
            sa.Column('knowledge', sa.String(8), nullable=False),
            sa.Column('source_npc_id', sa.Integer(), nullable=True),
            sa.Column('source_quest_id', sa.BigInteger(), nullable=True),
            sa.Column('pinned', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('hidden_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.Column('changed_at', sa.DateTime(), nullable=True),
            sa.Column('change_kind', sa.String(16), nullable=True),
            sa.Index(QUEST_INDEX, 'quest_id'),
        )
    # a half-applied run: the table exists, the index / FK may not
    if QUEST_INDEX not in _index_names(bind, LEADS):
        op.create_index(QUEST_INDEX, LEADS, ['quest_id'])
    if QUEST_FK not in _fk_names(bind, LEADS):
        op.create_foreign_key(QUEST_FK, LEADS, 'quests', ['quest_id'], ['id'], ondelete='CASCADE')
    # the unread state (added to the same unreleased revision; a database with the first cut gets the columns)
    columns = _column_names(bind, LEADS)
    if 'changed_at' not in columns:
        op.add_column(LEADS, sa.Column('changed_at', sa.DateTime(), nullable=True))
    if 'change_kind' not in columns:
        op.add_column(LEADS, sa.Column('change_kind', sa.String(16), nullable=True))
    if READS not in _tables(bind):
        op.create_table(
            READS,
            sa.Column('character_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('seen_at', sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if READS in _tables(bind):
        op.drop_table(READS)
    if LEADS in _tables(bind):
        op.drop_table(LEADS)
