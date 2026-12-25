"""Seasonal site themes + the theme gift claims (FEAT-263)

Revision ID: 0006_site_themes
Revises: 0005_calendar_milestones
Create Date: 2026-12-24

- site_themes(id, slug, name, enabled, starts_at, ends_at [naive UTC], gift_title_id, gift_item_id,
  gift_item_quantity, gift_marks, updated_at);
- site_theme_gift_claims(id, theme_id FK, character_id, user_id, title_id, item_id, quantity, marks, status,
  attempts, last_error, created_at, granted_at), UNIQUE(theme_id, character_id) — one gift per character;
- seed: the winter theme «Новый год», DISABLED, 2026-12-24 00:00 → 2027-01-14 23:59 Kyiv (UTC+2), no gift
  contents — the owner switches it on in the admin.

Rollback: downgrade drops both tables (claims are lost; pre-beta).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0006_site_themes'
down_revision = '0005_calendar_milestones'
branch_labels = None
depends_on = None

# Kyiv is UTC+2 in winter: 2026-12-24 00:00 Kyiv = 2026-12-23 22:00 UTC; 2027-01-14 23:59 Kyiv = 21:59 UTC.
WINTER_SEED = {
    "slug": "winter",
    "name": "Новый год",
    "starts_at": "2026-12-23 22:00:00",
    "ends_at": "2027-01-14 21:59:00",
}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if 'site_themes' not in tables:
        op.create_table(
            'site_themes',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('slug', sa.String(32), nullable=False),
            sa.Column('name', sa.String(64), nullable=False),
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('starts_at', sa.DateTime(), nullable=False),
            sa.Column('ends_at', sa.DateTime(), nullable=False),
            sa.Column('gift_title_id', sa.Integer(), nullable=True),
            sa.Column('gift_item_id', sa.Integer(), nullable=True),
            sa.Column('gift_item_quantity', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('gift_marks', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('idx_site_theme_window', 'site_themes', ['enabled', 'starts_at'])
        op.execute(sa.text(
            "INSERT INTO site_themes (slug, name, enabled, starts_at, ends_at, gift_item_quantity, gift_marks) "
            "VALUES (:slug, :name, 0, :starts_at, :ends_at, 0, 0)"
        ).bindparams(**WINTER_SEED))
    if 'site_theme_gift_claims' not in tables:
        op.create_table(
            'site_theme_gift_claims',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('theme_id', sa.Integer(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('title_id', sa.Integer(), nullable=True),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('marks', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('granted_at', sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['theme_id'], ['site_themes.id'], ondelete='CASCADE'),
            # theme_id leads the unique key, so it also serves as the FK index
            sa.UniqueConstraint('theme_id', 'character_id', name='uq_theme_gift_character'),
        )
        op.create_index('idx_theme_gift_user_status', 'site_theme_gift_claims', ['user_id', 'status'])


def downgrade() -> None:
    op.drop_table('site_theme_gift_claims')
    op.drop_table('site_themes')
