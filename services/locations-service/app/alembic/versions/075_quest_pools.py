"""Quest pools (FEAT-230): a board / an NPC shows N of its M daily (weekly) quests, rotating every quest day (week).

* new table ``quest_source_pools`` — ``(source_kind 'board'|'npc', source_id)`` unique, ``daily_size`` /
  ``weekly_size`` INT NULL (NULL / 0 = no pool), ``updated_at``. Polymorphic source: no FK (a board delete removes
  its row in crud; a row of a deleted NPC is inert);
* ``quests.pool_pinned`` TINYINT(1) NOT NULL DEFAULT 0 — «всегда на доске»: shown outside the rotating subset.

No FKs, no ENUM changes. Every step checks the schema first, so a half-applied run (MySQL DDL is not
transactional) can be repeated. Downgrade drops the column and the table.

Revision ID: 075_quest_pools
Revises: 074_courier_quests
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '075_quest_pools'
down_revision = '074_courier_quests'
branch_labels = None
depends_on = None

POOLS = 'quest_source_pools'
QUESTS = 'quests'
UNIQUE = 'uq_quest_source_pools_source'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if POOLS not in _tables(bind):
        op.create_table(
            POOLS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('source_kind', sa.String(10), nullable=False),
            sa.Column('source_id', sa.Integer(), nullable=False),
            sa.Column('daily_size', sa.Integer(), nullable=True),
            sa.Column('weekly_size', sa.Integer(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=True),
            sa.UniqueConstraint('source_kind', 'source_id', name=UNIQUE),
        )
    if 'pool_pinned' not in _columns(bind, QUESTS):
        op.add_column(QUESTS, sa.Column('pool_pinned', sa.Boolean(), nullable=False, server_default=sa.text('0')))


def downgrade() -> None:
    bind = op.get_bind()
    if 'pool_pinned' in _columns(bind, QUESTS):
        op.drop_column(QUESTS, 'pool_pinned')
    if POOLS in _tables(bind):
        op.drop_table(POOLS)
