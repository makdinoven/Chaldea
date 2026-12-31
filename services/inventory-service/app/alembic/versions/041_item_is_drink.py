"""Add items.is_drink (FEAT-272): drinks get their own satiety slot

- items.is_drink BOOLEAN NOT NULL DEFAULT 0 — a drink is food (`is_food`) that
  fills the 'drink' satiety slot in character-attributes-service, so a
  character can have one food and one drink effect at once.

Existing rows stay 0: every item keeps working as before (drinks on prod are
plain food until re-tagged in the item editor or by a data script).
A plain BOOLEAN column only — no ENUM change on the big `items` table.
Idempotent (column check).

Revision ID: 041_item_is_drink
Revises: 040_item_read_pages
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa

revision = '041_item_is_drink'
down_revision = '040_item_read_pages'
branch_labels = None
depends_on = None

TABLE = 'items'
COLUMN = 'is_drink'


def _has_column() -> bool:
    return COLUMN in {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if not _has_column():
        op.add_column(
            TABLE,
            sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text('0')),
        )


def downgrade() -> None:
    if _has_column():
        op.drop_column(TABLE, COLUMN)
