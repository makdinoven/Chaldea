"""Quest title reward (FEAT-233): quests and quest endings can grant a title (character-service ``titles``).

* ``quests.reward_title_id`` INT NULL — a title for completing the quest (NULL = none);
* ``quest_stages.reward_title_id`` INT NULL — ending only, a title for reaching THIS ending, granted IN ADDITION
  to the quest's title (titles are distinct rewards — nothing to «replace»; the same id twice is granted once).

No FK (``titles`` belongs to character-service; a deleted title is reported by the «Требует внимания» list and
skipped on delivery), no index, no ENUM changes. Every step checks the schema first, so a half-applied run (MySQL
DDL is not transactional) can be repeated. Downgrade drops both columns.

Revision ID: 078_quest_title_reward
Revises: 077_region_quest_admin
Create Date: 2026-12-15

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '078_quest_title_reward'
down_revision = '077_region_quest_admin'
branch_labels = None
depends_on = None

QUESTS = 'quests'
STAGES = 'quest_stages'
COLUMN = 'reward_title_id'


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    for table in (QUESTS, STAGES):
        if COLUMN not in _columns(bind, table):
            op.add_column(table, sa.Column(COLUMN, sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    for table in (STAGES, QUESTS):
        if COLUMN in _columns(bind, table):
            op.drop_column(table, COLUMN)
