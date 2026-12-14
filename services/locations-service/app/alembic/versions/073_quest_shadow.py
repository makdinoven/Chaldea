"""Quest shadow reward (FEAT-228): quests and quest endings can grant «тень» (character-service
``character_renown.infamy``, the FEAT-199 hidden notoriety scale).

* ``quests.shadow_reward`` INT NULL — shadow for completing the quest (NULL / 0 = none, 0..1000 validated by the app);
* ``quest_stages.reward_shadow`` INT NULL — ending only, REPLACES the
  quest's value (NULL = the quest value; 0 = no shadow for this ending).

No FKs, no indexes, no ENUM changes. Every step checks the schema first, so a half-applied run (MySQL DDL is not
transactional) can be repeated. Downgrade drops both columns.

Revision ID: 073_quest_shadow
Revises: 072_world_quests
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '073_quest_shadow'
down_revision = '072_world_quests'
branch_labels = None
depends_on = None

QUESTS = 'quests'
STAGES = 'quest_stages'


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if 'shadow_reward' not in _columns(bind, QUESTS):
        op.add_column(QUESTS, sa.Column('shadow_reward', sa.Integer(), nullable=True))
    if 'reward_shadow' not in _columns(bind, STAGES):
        op.add_column(STAGES, sa.Column('reward_shadow', sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if 'reward_shadow' in _columns(bind, STAGES):
        op.drop_column(STAGES, 'reward_shadow')
    if 'shadow_reward' in _columns(bind, QUESTS):
        op.drop_column(QUESTS, 'shadow_reward')
