"""Item read text (FEAT-223): `items.read_text`.

    read_text  TEXT NULL — what the player reads from the item («Прочитать»),
               e.g. a note that opens a quest. Never exposed in public item
               bodies (those carry only the computed `has_read_text` flag).

Plain nullable TEXT column, no `item_type` / other ENUM change (an ENUM change
locks the big `items` table). Idempotent: added only if missing.

Upgrade: add the column. Downgrade: drop it (stored texts are lost).

Revision ID: 039_item_read_text
Revises: 038_item_op_receipts
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa

revision = '039_item_read_text'
down_revision = '038_item_op_receipts'
branch_labels = None
depends_on = None

TABLE = 'items'
COLUMN = 'read_text'


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in {c['name'] for c in inspector.get_columns(table)}


def upgrade():
    if not _has_column(TABLE, COLUMN):
        op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade():
    if _has_column(TABLE, COLUMN):
        op.drop_column(TABLE, COLUMN)
