"""Add staff profile fields to users (FEAT-264, «Администрация» page)

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-24

Adds to `users`:
- staff_duties  VARCHAR(200) NULL           «За что отвечает», shown on the public page
- staff_order   INT NOT NULL DEFAULT 0      manual order inside a role group (lower first)
- staff_hidden  TINYINT(1) NOT NULL DEFAULT 0  hide this staff member from the public page

Columns on `users` rather than a separate table: the data is strictly 1:1 with an
account, tiny, and read together with role/avatar/username in one query; no FK or
extra index is needed. Existing accounts get defaults, nothing to backfill.
No new permission: editing is admin-only via `require_admin`, like role management.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('staff_duties', sa.String(200), nullable=True))
    op.add_column('users', sa.Column('staff_order', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('staff_hidden', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column('users', 'staff_hidden')
    op.drop_column('users', 'staff_order')
    op.drop_column('users', 'staff_duties')
