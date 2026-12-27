"""«Розыск за концовку» (FEAT-271): a quest ending can put the completing character under the law.

* ``quest_stages.wanted_region_id`` INT NULL — the region of the wanted (``Regions.id``, no FK);
* ``quest_stages.wanted_country_id`` INT NULL — or every region of a country (``Countries.id``, no FK);
* ``quest_stages.wanted_points`` INT NULL — wanted points added per region (same scale as a kill; NULL = none).

Ending only, exactly one scope — validated by the app. Applied by character-service
(``POST /characters/internal/law/quest-crime``) after the completion commit. No FKs, no indexes, no ENUM changes.
Every step checks the schema first, so a half-applied run can be repeated. Downgrade drops the three columns.

Revision ID: 096_quest_ending_wanted
Revises: 095_consultant
Create Date: 2026-12-27

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '096_quest_ending_wanted'
down_revision = '095_consultant'
branch_labels = None
depends_on = None

STAGES = 'quest_stages'
COLUMNS = ('wanted_region_id', 'wanted_country_id', 'wanted_points')


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _columns(bind, STAGES)
    for name in COLUMNS:
        if name not in existing:
            op.add_column(STAGES, sa.Column(name, sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    existing = _columns(bind, STAGES)
    for name in reversed(COLUMNS):
        if name in existing:
            op.drop_column(STAGES, name)
