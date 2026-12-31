"""Gathering nodes gated by the gathering-skill rank (FEAT-276).

* ``gathering_nodes.required_skill_rank`` INT NULL — the minimum rank of the
  character's gathering skill for the node category (mining / herbalism /
  woodcutting / foraging, owned by inventory-service). NULL = no gate,
  so every existing node keeps working as before.

Checked by ``crud.start_gathering``. No FK, no index, no ENUM change.
Idempotent (column check). Downgrade drops the column.

Revision ID: 097_gather_node_skill_rank
Revises: 096_quest_ending_wanted
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '097_gather_node_skill_rank'
down_revision = '096_quest_ending_wanted'
branch_labels = None
depends_on = None

TABLE = 'gathering_nodes'
COLUMN = 'required_skill_rank'


def _has_column() -> bool:
    return COLUMN in {c['name'] for c in inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if not _has_column():
        op.add_column(TABLE, sa.Column(COLUMN, sa.Integer(), nullable=True))


def downgrade() -> None:
    if _has_column():
        op.drop_column(TABLE, COLUMN)
