"""Quests through gates (FEAT-237 stage 1): which quest objectives a post was written for.

``post_quest_objectives`` — one row per (post, selected ``rp_post`` objective), written when the post is
published (selection is immutable afterwards):

* audit — what a post claimed;
* the feed's ``quest_marks`` on post cards;
* ``UNIQUE(post_id, objective_id)`` — the per-post-per-objective anchor next to the quest event receipt
  ``rpq:{post_id}:{objective_id}``; its ``post_id`` prefix serves the feed lookups.

No FKs on purpose (posts may be hard-deleted; the MySQL FK-index gotcha), no ENUM changes. Column types match
the referenced keys: ``posts.id`` INT, ``character_quests.id`` / ``quest_objectives.id`` BIGINT. The step checks
the schema first, so a half-applied run can be repeated. Downgrade drops the table.

Revision ID: 079_post_quest_objectives
Revises: 078_quest_title_reward
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '079_post_quest_objectives'
down_revision = '078_quest_title_reward'
branch_labels = None
depends_on = None

TABLE = 'post_quest_objectives'


def _has_table(bind) -> bool:
    return TABLE in inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind):
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('post_id', sa.Integer(), nullable=False),
        sa.Column('character_id', sa.Integer(), nullable=False),
        sa.Column('character_quest_id', sa.BigInteger(), nullable=False),
        sa.Column('objective_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('post_id', 'objective_id', name='uq_pqo_post_objective'),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind):
        op.drop_table(TABLE)
