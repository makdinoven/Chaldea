"""FEAT-279: «Край происхождения» of an item.

* `items.origin_region_id INT NULL` — the region (`Regions.id`, owned by locations-service) a regional dish,
  drink or resource comes from. NULL = not regional (or country-wide). The recipe menu groups the cook's dishes
  country → region by it; the country is derived from the region.

No foreign key: `Regions` belongs to locations-service (and is missing from the inventory test schema);
a deleted region leaves a dangling id, which the menu shows as «Без края». Plain nullable ADD COLUMN —
no `items` table rebuild. Idempotent. Downgrade drops the column.

Revision ID: 045_item_origin_region
Revises: 044_item_copies_pvp_bonus
Create Date: 2027-01-01

"""
from alembic import op
import sqlalchemy as sa

revision = '045_item_origin_region'
down_revision = '044_item_copies_pvp_bonus'
branch_labels = None
depends_on = None


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in {c['name'] for c in inspector.get_columns(table)}


def upgrade():
    if not _has_column('items', 'origin_region_id'):
        op.add_column('items', sa.Column('origin_region_id', sa.Integer(), nullable=True))


def downgrade():
    if _has_column('items', 'origin_region_id'):
        op.drop_column('items', 'origin_region_id')
