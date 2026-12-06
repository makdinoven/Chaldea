"""Pirate havens (FEAT-217): `Locations.is_pirate_haven` (+ index).

The admin marks a port as a pirate haven («Пиратская гавань»): a ship whose
captain is wanted in the port's country is not refused there, and the haven
never has customs (the flag is refused together with `is_customs`, see
`crud.validate_pirate_haven_flag`). character-service reads the flag by raw SQL
with a "column missing -> no havens" fallback.

Every step checks the schema first, so a half-applied run can be repeated.
Downgrade drops the index and the column (no data is kept).

Revision ID: 062_pirate_havens
Revises: 061_customs_posts
Create Date: 2026-12-06

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '062_pirate_havens'
down_revision = '061_customs_posts'
branch_labels = None
depends_on = None

LOCATIONS = 'Locations'
COLUMN = 'is_pirate_haven'
HAVEN_INDEX = 'ix_locations_is_pirate_haven'


def _columns(bind) -> set:
    return {c['name'] for c in inspect(bind).get_columns(LOCATIONS)}


def _index_names(bind) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(LOCATIONS)}


def upgrade() -> None:
    bind = op.get_bind()
    if COLUMN not in _columns(bind):
        op.add_column(LOCATIONS, sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default='0'))
    if HAVEN_INDEX not in _index_names(bind):
        op.create_index(HAVEN_INDEX, LOCATIONS, [COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    if HAVEN_INDEX in _index_names(bind):
        op.drop_index(HAVEN_INDEX, table_name=LOCATIONS)
    if COLUMN in _columns(bind):
        op.drop_column(LOCATIONS, COLUMN)
