"""FEAT-258: «Показывать этапы заранее».

* ``quests.show_stages`` (BOOLEAN NOT NULL DEFAULT 1): the player sees the quest's stages up to the first fork
  (cards and journal); 0 = the future stages are not sent at all. World quests start switched off.

Idempotent (column checked first). The UPDATE runs even when the column is already there: MySQL commits DDL at
once, so a run that died between the two steps must not leave the world quests open. Alembic never reruns a
finished revision, so manual choices are safe. Downgrade drops the column (manual choices are lost).

Revision ID: 092_quest_show_stages
Revises: 091_post_quest_choices
Create Date: 2026-12-21

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = '092_quest_show_stages'
down_revision = '091_post_quest_choices'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if 'quests' not in set(inspect(bind).get_table_names()):
        return
    columns = {c['name'] for c in inspect(bind).get_columns('quests')}
    if 'show_stages' not in columns:
        op.add_column('quests', sa.Column('show_stages', sa.Boolean(), nullable=False,
                                          server_default=sa.text('1')))
    op.execute("UPDATE quests SET show_stages = 0 WHERE is_world = 1")


def downgrade() -> None:
    bind = op.get_bind()
    if 'quests' not in set(inspect(bind).get_table_names()):
        return
    columns = {c['name'] for c in inspect(bind).get_columns('quests')}
    if 'show_stages' in columns:
        op.drop_column('quests', 'show_stages')
