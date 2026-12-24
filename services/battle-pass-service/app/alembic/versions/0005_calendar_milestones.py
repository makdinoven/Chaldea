"""Login calendar: milestone flag per slot + per-month theme (FEAT-265)

Revision ID: 0005_calendar_milestones
Revises: 0004_tarot_cards
Create Date: 2026-12-24

- act_calendar_slots.is_milestone BOOL NOT NULL DEFAULT 0; existing slots 5/10/15/20 are set to 1 (the default
  milestones);
- act_calendar_themes(month_key PK, title, flavor, image_url, updated_at) — all optional.

Rollback: downgrade drops the table and the column.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0005_calendar_milestones'
down_revision = '0004_tarot_cards'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c['name'] for c in inspector.get_columns('act_calendar_slots')}
    if 'is_milestone' not in columns:
        op.add_column('act_calendar_slots', sa.Column('is_milestone', sa.Boolean(), nullable=False,
                                                      server_default=sa.text('0')))
        op.execute("UPDATE act_calendar_slots SET is_milestone = 1 WHERE slot IN (5, 10, 15, 20)")
    if 'act_calendar_themes' not in inspector.get_table_names():
        op.create_table(
            'act_calendar_themes',
            sa.Column('month_key', sa.String(7), nullable=False),
            sa.Column('title', sa.String(64), nullable=True),
            sa.Column('flavor', sa.String(200), nullable=True),
            sa.Column('image_url', sa.String(512), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('month_key'),
        )


def downgrade() -> None:
    op.drop_table('act_calendar_themes')
    op.drop_column('act_calendar_slots', 'is_milestone')
