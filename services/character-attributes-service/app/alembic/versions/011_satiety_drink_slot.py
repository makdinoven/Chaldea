"""Drinks get their own satiety slot (FEAT-272)

character_satiety held ONE active effect per character (unique character_id).
Now a character may hold one food effect and one drink effect at once:

- character_satiety.kind VARCHAR(10) NOT NULL DEFAULT 'food' — 'food' | 'drink'
  (VARCHAR, not ENUM: a new kind needs no ALTER). Every existing row is food.
- unique (character_id) -> unique (character_id, kind).

Downgrade: drink rows are removed first (their stat modifiers are NOT reverted
by the migration — expire them through the API before a downgrade, see the
note in 008), then the old unique key is restored and `kind` dropped.

Every step is idempotent (index / column checks), so a run interrupted by
MySQL's non-transactional DDL can be repeated.

Revision ID: 011_satiety_drink_slot
Revises: 010_active_xp_backfill
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa

revision = '011_satiety_drink_slot'
down_revision = '010_active_xp_backfill'
branch_labels = None
depends_on = None

TABLE = 'character_satiety'
OLD_UNIQUE = 'uq_character_satiety_character'
NEW_UNIQUE = 'uq_character_satiety_char_kind'


def _inspector():
    return sa.inspect(op.get_bind())


def _has_column(column: str) -> bool:
    return column in {c['name'] for c in _inspector().get_columns(TABLE)}


def _has_index(name: str) -> bool:
    insp = _inspector()
    names = {i['name'] for i in insp.get_indexes(TABLE)}
    names |= {u['name'] for u in insp.get_unique_constraints(TABLE)}
    return name in names


def upgrade() -> None:
    if not _has_column('kind'):
        op.add_column(
            TABLE,
            sa.Column('kind', sa.String(10), nullable=False, server_default='food'),
        )
    if not _has_index(NEW_UNIQUE):
        op.create_unique_constraint(NEW_UNIQUE, TABLE, ['character_id', 'kind'])
    if _has_index(OLD_UNIQUE):
        op.drop_constraint(OLD_UNIQUE, TABLE, type_='unique')


def downgrade() -> None:
    if _has_column('kind'):
        op.execute("DELETE FROM character_satiety WHERE kind <> 'food'")
    if not _has_index(OLD_UNIQUE):
        op.create_unique_constraint(OLD_UNIQUE, TABLE, ['character_id'])
    if _has_index(NEW_UNIQUE):
        op.drop_constraint(NEW_UNIQUE, TABLE, type_='unique')
    if _has_column('kind'):
        op.drop_column(TABLE, 'kind')
