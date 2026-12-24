"""FEAT-267: the consultant — an AI helper answering players from Archive / Guide articles.

* ``consultant_settings`` — singleton (id 1): own switch + daily question limit per account (default 3). Seeded
  ON, so the page works right after deploy; model, key and the monthly spend fuse are the AI residents' ones.
* ``consultant_usage`` — (user_id, Kyiv day) → questions used; the slot is reserved atomically before the model
  call and given back when the call fails.
* ``consultant_questions`` — Q&A history of a player + the spend log (tokens / cost per question).

Reads only ``archive_articles`` and ``game_rules`` (never writes them). Every step checks first, so a half-applied
run can be repeated. Downgrade drops the three tables.

Revision ID: 095_consultant
Revises: 094_npc_knowledge
Create Date: 2026-12-24

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = '095_consultant'
down_revision = '094_npc_knowledge'
branch_labels = None
depends_on = None

SETTINGS = 'consultant_settings'
USAGE = 'consultant_usage'
QUESTIONS = 'consultant_questions'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if SETTINGS not in tables:
        op.create_table(
            SETTINGS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('1')),
            sa.Column('daily_limit', sa.Integer(), nullable=False, server_default=sa.text('3')),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=True, server_default=sa.func.now()),
        )
    if not bind.execute(sa.text(f"SELECT COUNT(*) FROM {SETTINGS} WHERE id = 1")).scalar():
        bind.execute(sa.text(f"INSERT INTO {SETTINGS} (id, enabled, daily_limit) VALUES (1, 1, 3)"))
    if USAGE not in tables:
        op.create_table(
            USAGE,
            sa.Column('user_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('day', sa.Date(), primary_key=True),
            sa.Column('used', sa.Integer(), nullable=False, server_default=sa.text('0')),
        )
    if QUESTIONS not in tables:
        op.create_table(
            QUESTIONS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('day', sa.Date(), nullable=False),
            sa.Column('question', sa.Text(), nullable=False),
            sa.Column('answer', sa.Text(), nullable=True),
            sa.Column('sources', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(12), nullable=False),
            sa.Column('reason', sa.String(255), nullable=True),
            sa.Column('model', sa.String(40), nullable=True),
            sa.Column('input_tokens', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('output_tokens', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('cost_usd', sa.Numeric(10, 6), nullable=False, server_default=sa.text('0')),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.Column('finished_at', sa.TIMESTAMP(), nullable=True),
        )
        op.create_index('ix_consq_user_created', QUESTIONS, ['user_id', 'created_at'])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for table in (QUESTIONS, USAGE, SETTINGS):
        if table in tables:
            op.drop_table(table)
