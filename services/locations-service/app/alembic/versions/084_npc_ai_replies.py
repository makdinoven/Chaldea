"""FEAT-246: NPCs reply to posts themselves (AI replies).

* ``post_npc_purposes`` — the gate sub-choice «цель обращения» per (post, NPC), immutable after publication.
* ``npc_ai_replies`` — one row per (source post, NPC): pipeline claim + result + spend log + audit.
* ``npc_ai_memories`` — the NPC's note about a character (UNIQUE character+NPC).
* ``npc_ai_settings`` — singleton id=1 (seeded: enabled, $25.00/month, ``claude-haiku-5-5``).
* ``npc_ai_spend`` — monthly spend counter (``YYYY-MM`` UTC), incremented atomically.

No FKs on purpose (posts are hard-deleted; rows stay for audit — as ``post_skill_uses``), no ENUMs, no ALTER of
existing tables. Every step checks the schema first, so a half-applied run can be repeated.
Downgrade drops the 5 tables.

Revision ID: 084_npc_ai_replies
Revises: 083_quest_hide_source_hint
Create Date: 2026-12-17

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '084_npc_ai_replies'
down_revision = '083_quest_hide_source_hint'
branch_labels = None
depends_on = None

PURPOSES = 'post_npc_purposes'
REPLIES = 'npc_ai_replies'
MEMORIES = 'npc_ai_memories'
SETTINGS = 'npc_ai_settings'
SPEND = 'npc_ai_spend'

DEFAULT_MODEL = 'claude-haiku-5-5'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    now = sa.text('CURRENT_TIMESTAMP')

    if PURPOSES not in tables:
        op.create_table(
            PURPOSES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('post_id', sa.Integer(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('purpose', sa.String(20), nullable=False),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=now),
            sa.UniqueConstraint('post_id', 'npc_id', name='uq_pnp_post_npc'),
        )

    if REPLIES not in tables:
        op.create_table(
            REPLIES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('source_post_id', sa.Integer(), nullable=False),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=True),
            sa.Column('location_id', sa.BigInteger(), nullable=False),
            sa.Column('purpose', sa.String(20), nullable=False),
            sa.Column('status', sa.String(10), nullable=False),
            sa.Column('reason', sa.String(255), nullable=True),
            sa.Column('reply_post_id', sa.Integer(), nullable=True),
            sa.Column('offered_quest_id', sa.Integer(), nullable=True),
            sa.Column('actions', sa.JSON(), nullable=True),
            sa.Column('dialogue_node_id', sa.Integer(), nullable=True),
            sa.Column('model', sa.String(40), nullable=True),
            sa.Column('input_tokens', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('output_tokens', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('cache_read_tokens', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('cache_write_tokens', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('cost_usd', sa.Numeric(10, 6), nullable=False, server_default='0'),
            sa.Column('retried', sa.String(120), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=now),
            sa.Column('finished_at', sa.TIMESTAMP(), nullable=True),
            sa.UniqueConstraint('source_post_id', 'npc_id', name='uq_nair_src_npc'),
            sa.Index('ix_nair_reply_post', 'reply_post_id'),
            sa.Index('ix_nair_npc_created', 'npc_id', 'created_at'),
            sa.Index('ix_nair_created', 'created_at'),
        )

    if MEMORIES not in tables:
        op.create_table(
            MEMORIES,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('npc_id', sa.Integer(), nullable=False),
            sa.Column('note', sa.Text(), nullable=False),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=False,
                      server_default=sa.text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')),
            sa.Column('updated_by_user_id', sa.Integer(), nullable=True),
            sa.UniqueConstraint('character_id', 'npc_id', name='uq_naim_char_npc'),
            sa.Index('ix_naim_npc', 'npc_id'),
        )

    if SETTINGS not in tables:
        op.create_table(
            SETTINGS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('1')),
            sa.Column('monthly_limit_usd', sa.Numeric(8, 2), nullable=False, server_default='25.00'),
            sa.Column('model', sa.String(40), nullable=False, server_default=DEFAULT_MODEL),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=True,
                      server_default=sa.text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')),
        )
    has_row = bind.execute(sa.text(f"SELECT COUNT(*) FROM {SETTINGS} WHERE id = 1")).scalar()
    if not has_row:
        bind.execute(
            sa.text(f"INSERT INTO {SETTINGS} (id, enabled, monthly_limit_usd, model) "
                    f"VALUES (1, 1, 25.00, :model)"),
            {"model": DEFAULT_MODEL},
        )

    if SPEND not in tables:
        op.create_table(
            SPEND,
            sa.Column('month', sa.CHAR(7), primary_key=True),
            sa.Column('usd', sa.Numeric(10, 6), nullable=False, server_default='0'),
            sa.Column('calls', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=True,
                      server_default=sa.text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP')),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for name in (SPEND, SETTINGS, MEMORIES, REPLIES, PURPOSES):
        if name in tables:
            op.drop_table(name)
