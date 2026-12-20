"""Add post editor colours to users (FEAT-254)

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-20

Adds to `users`:
- editor_saved_colors TEXT NULL        JSON array of "#rrggbb" (max 24, validated in the API)
- editor_last_color   VARCHAR(7) NULL  last colour the player painted text with

Both nullable with no default: existing accounts simply start with an empty set.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0039'
down_revision = '0038'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('editor_saved_colors', sa.Text(), nullable=True))
    op.add_column('users', sa.Column('editor_last_color', sa.String(7), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'editor_last_color')
    op.drop_column('users', 'editor_saved_colors')
