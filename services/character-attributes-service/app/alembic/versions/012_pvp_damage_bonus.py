"""Add character_attributes.pvp_damage_bonus (FEAT-277)

«Урон по игрокам», % — a flat bonus field like `damage`: worn items add it through
apply_modifiers (inventory-service `build_modifiers_dict` key `pvp_damage_bonus`)
and take it away on unequip. battle-service multiplies the damage dealt to a
PLAYER character by (1 + pvp_damage_bonus / 100).

FLOAT NOT NULL DEFAULT 0 — existing rows get 0 (nobody wears such an item yet).
Idempotent. Downgrade drops the column.

Revision ID: 012_pvp_damage_bonus
Revises: 011_satiety_drink_slot
Create Date: 2027-01-01

"""
from alembic import op
import sqlalchemy as sa

revision = '012_pvp_damage_bonus'
down_revision = '011_satiety_drink_slot'
branch_labels = None
depends_on = None

TABLE = 'character_attributes'
COLUMN = 'pvp_damage_bonus'


def _has_column() -> bool:
    return COLUMN in {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade():
    if not _has_column():
        op.add_column(TABLE, sa.Column(COLUMN, sa.Float(), nullable=False, server_default=sa.text('0')))


def downgrade():
    if _has_column():
        op.drop_column(TABLE, COLUMN)
