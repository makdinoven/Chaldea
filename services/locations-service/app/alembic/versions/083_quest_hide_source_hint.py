"""FEAT-245: «Скрыть, где берут это задание».

* ``quests.hide_source_hint`` (BOOLEAN NOT NULL DEFAULT 0): when another quest lists this one as a prerequisite,
  the player's requirement line does not show where this quest is given.

Idempotent (column checked first). Downgrade drops the column.

Revision ID: 083_quest_hide_source_hint
Revises: 082_repeat_quest_deadlines
Create Date: 2026-12-16

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = '083_quest_hide_source_hint'
down_revision = '082_repeat_quest_deadlines'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if 'quests' not in set(inspect(bind).get_table_names()):
        return
    columns = {c['name'] for c in inspect(bind).get_columns('quests')}
    if 'hide_source_hint' not in columns:
        op.add_column('quests', sa.Column('hide_source_hint', sa.Boolean(), nullable=False,
                                          server_default=sa.text('0')))


def downgrade() -> None:
    bind = op.get_bind()
    if 'quests' not in set(inspect(bind).get_table_names()):
        return
    columns = {c['name'] for c in inspect(bind).get_columns('quests')}
    if 'hide_source_hint' in columns:
        op.drop_column('quests', 'hide_source_hint')
