"""FEAT-260: what a quest keeps secret from its NPCs.

* ``quests.npc_secrets`` (JSON NULL): ``[{npc_id, mode: 'quest', learns_at_stage_ids} | {npc_id, mode: 'stages',
  hidden_stage_ids}]`` — read by the AI answers and the rumours only; NULL = everybody involved knows the quest.

Idempotent (column checked first). Downgrade drops the column (the marks are lost).

Revision ID: 093_quest_npc_secrets
Revises: 092_quest_show_stages
Create Date: 2026-12-21

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = '093_quest_npc_secrets'
down_revision = '092_quest_show_stages'
branch_labels = None
depends_on = None


def _columns(bind):
    """The columns of `quests`, None without the table."""
    if 'quests' not in set(inspect(bind).get_table_names()):
        return None
    return {c['name'] for c in inspect(bind).get_columns('quests')}


def upgrade() -> None:
    columns = _columns(op.get_bind())
    if columns is not None and 'npc_secrets' not in columns:
        op.add_column('quests', sa.Column('npc_secrets', sa.JSON(), nullable=True))


def downgrade() -> None:
    columns = _columns(op.get_bind())
    if columns is not None and 'npc_secrets' in columns:
        op.drop_column('quests', 'npc_secrets')
