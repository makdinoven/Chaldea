"""FEAT-277: limited copies + «Урон по игрокам».

* `items.max_copies INT NULL` — NULL = unlimited; otherwise the ceiling of copies in the world.
* `items.copies_alive INT NOT NULL DEFAULT 0` — cached live count (the gate counts live, see copies.py).
* `items.pvp_damage_bonus FLOAT NULL DEFAULT 0` — % bonus to damage dealt to player characters.
* table `item_copy_holds` — short holds claimed by dungeon-service for group loot (index on item_id, no FK:
  a hold of a deleted item simply expires).

No `item_type` ENUM change (no table rebuild of `items`). Idempotent.
Downgrade drops the table and the three columns.

Revision ID: 044_item_copies_pvp_bonus
Revises: 043_gather_rank_thresholds
Create Date: 2027-01-01

"""
from alembic import op
import sqlalchemy as sa

revision = '044_item_copies_pvp_bonus'
down_revision = '043_gather_rank_thresholds'
branch_labels = None
depends_on = None


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in {c['name'] for c in inspector.get_columns(table)}


def _has_table(table):
    return table in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_column('items', 'max_copies'):
        op.add_column('items', sa.Column('max_copies', sa.Integer(), nullable=True))
    if not _has_column('items', 'copies_alive'):
        op.add_column('items', sa.Column('copies_alive', sa.Integer(), nullable=False, server_default=sa.text('0')))
    if not _has_column('items', 'pvp_damage_bonus'):
        op.add_column('items', sa.Column('pvp_damage_bonus', sa.Float(), nullable=True, server_default=sa.text('0')))
    if not _has_table('item_copy_holds'):
        op.create_table(
            'item_copy_holds',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('item_id', sa.Integer(), nullable=False),
            sa.Column('quantity', sa.Integer(), nullable=False),
            sa.Column('expires_at', sa.DateTime(), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_item_copy_holds_item', 'item_copy_holds', ['item_id'])


def downgrade():
    if _has_table('item_copy_holds'):
        op.drop_table('item_copy_holds')
    for column in ('pvp_damage_bonus', 'copies_alive', 'max_copies'):
        if _has_column('items', column):
            op.drop_column('items', column)
