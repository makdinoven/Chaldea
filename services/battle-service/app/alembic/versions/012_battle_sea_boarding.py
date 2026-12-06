"""Add battles.sea_boarding_id (FEAT-217)

Boarding battles (a player pirate ship boards another ship) are created by
character-service (POST /battles/internal/sea-boarding), one battle per boarding
group. The tag (= character-service `sea_boarding_groups.id`) lets battle-service
report the outcome back (POST /characters/internal/sea/boarding-result) and is
returned by GET /battles/internal/{id}/result for the polling fallback.
NULL for every other battle (and for all historical rows). No FK: the group row
belongs to character-service.

Revision ID: 012_battle_sea_boarding
Revises: 011_battle_sea_raid
Create Date: 2026-12-06

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '012_battle_sea_boarding'
down_revision = '011_battle_sea_raid'
branch_labels = None
depends_on = None

COLUMN = 'sea_boarding_id'
INDEX = 'ix_battles_sea_boarding_id'


def _battle_columns() -> list:
    inspector = sa.inspect(op.get_bind())
    return [c['name'] for c in inspector.get_columns('battles')]


def _battle_indexes() -> list:
    inspector = sa.inspect(op.get_bind())
    return [i['name'] for i in inspector.get_indexes('battles')]


def upgrade() -> None:
    if COLUMN not in _battle_columns():
        op.add_column('battles', sa.Column(COLUMN, sa.Integer(), nullable=True))
    if INDEX not in _battle_indexes():
        op.create_index(INDEX, 'battles', [COLUMN])


def downgrade() -> None:
    if INDEX in _battle_indexes():
        # Not FK-backing, safe to drop before the column.
        op.drop_index(INDEX, table_name='battles')
    if COLUMN in _battle_columns():
        op.drop_column('battles', COLUMN)
