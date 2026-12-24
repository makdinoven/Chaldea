"""Donate coins: users.donate_coins + donate_coin_ledger (FEAT-265)

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-24

- users.donate_coins INT NOT NULL DEFAULT 0 — the future premium-shop currency (account level,
  out-of-world; label in the frontend is a placeholder «Донат-монеты»).
- donate_coin_ledger — one row per credit; UNIQUE(idempotency_key) makes a repeated credit a no-op.

Rollback: downgrade drops the table and the column (balances are lost; pre-beta).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0043'
down_revision = '0042'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c['name'] for c in inspector.get_columns('users')}
    if 'donate_coins' not in columns:
        op.add_column('users', sa.Column('donate_coins', sa.Integer(), nullable=False, server_default='0'))
    if 'donate_coin_ledger' not in inspector.get_table_names():
        op.create_table(
            'donate_coin_ledger',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('amount', sa.Integer(), nullable=False),
            sa.Column('reason', sa.String(64), nullable=False),
            sa.Column('idempotency_key', sa.String(128), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.UniqueConstraint('idempotency_key', name='uq_donate_coin_ledger_key'),
        )
        op.create_index('ix_donate_coin_ledger_user_id', 'donate_coin_ledger', ['user_id'])


def downgrade() -> None:
    op.drop_table('donate_coin_ledger')
    op.drop_column('users', 'donate_coins')
