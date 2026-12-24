"""«Карты Таро» daily draw replaces the daily roulette (FEAT-265)

Revision ID: 0004_tarot_cards
Revises: 0003_daily_activities
Create Date: 2026-12-24

- drops act_roulette_spins and act_roulette_prizes (pre-beta, the roulette data is discarded);
- act_tarot_cards (id 0..21, seeded with the classic Russian names of the major arcana, weight 1);
- act_tarot_rewards (reward set lines: item / active_xp / marks / donate_coins);
- act_tarot_settings (single row id=1: card back image);
- act_tarot_draws (six cards per account per Kyiv day, UNIQUE(user_id, day_key)).

Rollback: downgrade drops the tarot tables and recreates the empty roulette tables of 0003.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0004_tarot_cards'
down_revision = '0003_daily_activities'
branch_labels = None
depends_on = None

MAJOR_ARCANA = [
    "Шут", "Маг", "Верховная Жрица", "Императрица", "Император", "Иерофант", "Влюблённые",
    "Колесница", "Сила", "Отшельник", "Колесо Фортуны", "Справедливость", "Повешенный", "Смерть",
    "Умеренность", "Дьявол", "Башня", "Звезда", "Луна", "Солнце", "Суд", "Мир",
]


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if 'act_roulette_spins' in existing:
        op.drop_table('act_roulette_spins')
    if 'act_roulette_prizes' in existing:
        op.drop_table('act_roulette_prizes')

    if 'act_tarot_cards' not in existing:
        cards = op.create_table(
            'act_tarot_cards',
            sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
            sa.Column('name', sa.String(64), nullable=False),
            sa.Column('weight', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('image_url', sa.String(512), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
        op.bulk_insert(cards, [{"id": i, "name": n, "weight": 1} for i, n in enumerate(MAJOR_ARCANA)])

    if 'act_tarot_rewards' not in existing:
        op.create_table(
            'act_tarot_rewards',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('card_id', sa.Integer(), nullable=False),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('kind', sa.String(20), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=True),
            sa.Column('amount', sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['card_id'], ['act_tarot_cards.id'], ondelete='CASCADE'),
        )

    if 'act_tarot_settings' not in existing:
        settings = op.create_table(
            'act_tarot_settings',
            sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
            sa.Column('back_image_url', sa.String(512), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
        op.bulk_insert(settings, [{"id": 1, "back_image_url": None}])

    if 'act_tarot_draws' not in existing:
        op.create_table(
            'act_tarot_draws',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('day_key', sa.Date(), nullable=False),
            sa.Column('card_ids', sa.String(64), nullable=False),
            sa.Column('status', sa.String(10), nullable=False, server_default='drawn'),
            sa.Column('picked_position', sa.Integer(), nullable=True),
            sa.Column('picked_card_id', sa.Integer(), nullable=True),
            sa.Column('character_id', sa.Integer(), nullable=True),
            sa.Column('rewards_json', sa.Text(), nullable=True),
            sa.Column('xp_done', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('picked_at', sa.DateTime(), nullable=True),
            sa.Column('granted_at', sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_id', 'day_key', name='uq_tarot_user_day'),
        )
        op.create_index('idx_tarot_user_status', 'act_tarot_draws', ['user_id', 'status'])


def downgrade() -> None:
    op.drop_table('act_tarot_draws')
    op.drop_table('act_tarot_settings')
    op.drop_table('act_tarot_rewards')
    op.drop_table('act_tarot_cards')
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
