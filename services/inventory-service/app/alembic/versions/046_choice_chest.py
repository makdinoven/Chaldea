"""FEAT-278: «Сундук с выбором».

* `items.is_choice_chest BOOL NOT NULL DEFAULT 0` — a misc item the player opens («Открыть») and trades for ONE of
  its variants. An unopened chest is an ordinary item (sold, traded, stored, dropped, stacked).
* table `item_choice_options` — the variants of a chest: `chest_item_id` → `items.id`, `option_item_id` →
  `items.id` (both ON DELETE CASCADE: deleting a chest drops its list, deleting a variant drops it from every
  chest), `quantity`, `sort_order`; one row per (chest, variant).

Plain nullable-safe ADD COLUMN + CREATE TABLE — no `item_type` ENUM change, no `items` rebuild. Idempotent.
Downgrade drops the table (its FK indexes go with it) and the column.

Revision ID: 046_choice_chest
Revises: 045_item_origin_region
Create Date: 2027-01-01

"""
from alembic import op
import sqlalchemy as sa

revision = '046_choice_chest'
down_revision = '045_item_origin_region'
branch_labels = None
depends_on = None


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in {c['name'] for c in inspector.get_columns(table)}


def _has_table(table):
    return table in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_column('items', 'is_choice_chest'):
        op.add_column('items', sa.Column('is_choice_chest', sa.Boolean(), nullable=False,
                                         server_default=sa.text('0')))
    if not _has_table('item_choice_options'):
        op.create_table(
            'item_choice_options',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('chest_item_id', sa.Integer(),
                      sa.ForeignKey('items.id', ondelete='CASCADE'), nullable=False),
            sa.Column('option_item_id', sa.Integer(),
                      sa.ForeignKey('items.id', ondelete='CASCADE'), nullable=False),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.UniqueConstraint('chest_item_id', 'option_item_id', name='uq_item_choice_option'),
        )
        op.create_index('ix_item_choice_options_option', 'item_choice_options', ['option_item_id'])


def downgrade():
    # Drop the table as a whole: dropping an FK-backing index first fails on MySQL (errno 1553).
    if _has_table('item_choice_options'):
        op.drop_table('item_choice_options')
    if _has_column('items', 'is_choice_chest'):
        op.drop_column('items', 'is_choice_chest')
