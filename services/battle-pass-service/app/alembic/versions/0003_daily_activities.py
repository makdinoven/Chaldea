"""Daily activities: roulette pool and spins, login calendar slots and claims (FEAT-265)

Revision ID: 0003_daily_activities
Revises: 0002_cosmetic_slug
Create Date: 2026-12-24

Adds four tables owned by battle-pass-service:
- act_roulette_prizes  — the roulette pool (kind item / marks, weight)
- act_roulette_spins   — one spin per account per Kyiv day (uq_roulette_user_day)
- act_calendar_slots   — the 20 rewards of a month (uq_calendar_month_slot)
- act_calendar_claims  — one claim per account per Kyiv day (uq_calendar_user_day)
                         and per (account, month, slot) (uq_calendar_user_month_slot)

Rollback: downgrade drops the four tables (claims/spins history is lost).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0003_daily_activities'
down_revision = '0002_cosmetic_slug'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if 'act_roulette_prizes' not in existing:
        op.create_table(
            'act_roulette_prizes',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('kind', sa.String(20), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('marks_min', sa.Integer(), nullable=True),
            sa.Column('marks_max', sa.Integer(), nullable=True),
            sa.Column('weight', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('1')),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id'),
        )

    if 'act_roulette_spins' not in existing:
        op.create_table(
            'act_roulette_spins',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('day_key', sa.Date(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('prize_id', sa.Integer(), nullable=True),
            sa.Column('kind', sa.String(20), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('marks', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('granted_at', sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_id', 'day_key', name='uq_roulette_user_day'),
        )
        op.create_index('idx_roulette_user_status', 'act_roulette_spins', ['user_id', 'status'])

    if 'act_calendar_slots' not in existing:
        op.create_table(
            'act_calendar_slots',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('month_key', sa.String(7), nullable=False),
            sa.Column('slot', sa.Integer(), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('marks', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('month_key', 'slot', name='uq_calendar_month_slot'),
        )

    if 'act_calendar_claims' not in existing:
        op.create_table(
            'act_calendar_claims',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('month_key', sa.String(7), nullable=False),
            sa.Column('slot', sa.Integer(), nullable=False),
            sa.Column('day_key', sa.Date(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('marks', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('granted_at', sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_id', 'month_key', 'slot', name='uq_calendar_user_month_slot'),
            sa.UniqueConstraint('user_id', 'day_key', name='uq_calendar_user_day'),
        )
        op.create_index('idx_calendar_user_status', 'act_calendar_claims', ['user_id', 'status'])


def downgrade() -> None:
    op.drop_table('act_calendar_claims')
    op.drop_table('act_calendar_slots')
    op.drop_table('act_roulette_spins')
    op.drop_table('act_roulette_prizes')
